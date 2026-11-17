# -*- coding: utf-8 -*-
"""采购合同守卫服务 —— C-PC-* / G-PC-* 纯校验逻辑（Wave A）。

依据: docs/specs/spec-purchase-contract-object-model-2026-11-16.md
      §7.1 C-PC-1~16（合同自身不变量）
      §7.2 G-PC-1~14（跨对象引用，订单侧）
      §3.3 额度四件套 / §5.1 状态机 / §5.2 审批 / §6.4 余量

分工:
  · 本模块只做「读 + 判」，不写库（释放边在服务内 attach / reverse，属例外）；
  · 拦截器负责调用时机、参数回填、异常转 ValidationFailedError；
  · 金额计算复用 `compute_line_amounts`（唯一内核，禁止第二套公式）。

已知边界:
  · 拦截器链只覆盖 bo_api 写路径；manage_api / Excel 导入绕过（与销售合同一致）。
  · 已释放量 / 金额的唯一事实源是 v_doc_flow_consumed_qty / _amount（pool=purchase_contract）；
    视图缺失时 fail-open（返回 None → 跳过校验），避免老库无法启动。
"""

import logging
import uuid
from decimal import Decimal
from typing import Any, Dict, Optional

from meta.core.doc_flow_schema import POOL_PURCHASE_CONTRACT
from meta.services.purchase_pricing_service import tier_unit_price

logger = logging.getLogger(__name__)

CONTRACT_OBJECT = 'purchase_contract'
CONTRACT_LINE_OBJECT = 'purchase_contract_line'
SCHEDULE_OBJECT = 'purchase_contract_schedule'
ORDER_OBJECT = 'purchase_order'
ORDER_LINE_OBJECT = 'purchase_order_line'

CONTRACT_TABLE = 'purchase_contracts'
CONTRACT_LINE_TABLE = 'purchase_contract_lines'
SCHEDULE_TABLE = 'purchase_contract_schedules'
ORDER_TABLE = 'purchase_orders'
ORDER_LINE_TABLE = 'purchase_order_lines'

RULE_ID = 'purchase_contract_line_release'

#: 状态
STATUS_DRAFT = 'draft'
STATUS_ACTIVE = 'active'
STATUS_CLOSED = 'closed'
STATUS_TERMINATED = 'terminated'

#: 行状态
LINE_STATUS_OPEN = 'open'
LINE_STATUS_CLOSED = 'closed'
LINE_STATUS_CANCELLED = 'cancelled'

#: 审批状态
APPROVAL_NOT_REQUIRED = 'not_required'
APPROVAL_PENDING = 'pending'
APPROVAL_APPROVED = 'approved'
APPROVAL_REJECTED = 'rejected'
APPROVAL_ACTIVE_ALLOWED = (APPROVAL_NOT_REQUIRED, APPROVAL_APPROVED)

#: 额度口径
MEASURE_QUANTITY = 'quantity'
MEASURE_VALUE = 'value'
MEASURES = (MEASURE_QUANTITY, MEASURE_VALUE)

#: 超量释放处置
OVER_RELEASE_WARN = 'warn'
OVER_RELEASE_BLOCK = 'block'
OVER_RELEASE_MODES = (OVER_RELEASE_WARN, OVER_RELEASE_BLOCK)

#: 服务计费方式
BILLING_METHODS = ('fixed_price', 'time_and_material', 'milestone')
BILLING_WAVE_A = ('fixed_price', 'time_and_material')

#: 合同行类 → 允许的订单行类（G-PC-9 粗→细映射）
LINE_CATEGORY_MAP = {
    'material': ('material', 'asset', 'expense', 'subcontract'),
    'service': ('service',),
}

#: 期次状态与里程碑类型
SCHEDULE_PLANNED = 'planned'
SCHEDULE_INVOICED = 'invoiced'
SCHEDULE_CANCELLED = 'cancelled'
SCHEDULE_STATUSES = (SCHEDULE_PLANNED, SCHEDULE_INVOICED, SCHEDULE_CANCELLED)
MILESTONE_TYPES = ('advance', 'milestone', 'final')

#: 控制参数
PARAM_OVER_RELEASE_MODE = 'pc_over_release_mode'
PARAM_APPROVAL_THRESHOLD = 'pc_approval_threshold'

_QTY_EPSILON = 1e-9
_CHAIN_MAX_DEPTH = 50

#: 冻结状态下允许修改的字段（其余一律拒绝，C-PC-15）
_FROZEN_ALLOWED_FIELDS = {
    'id', 'updated_at', 'updated_by', 'is_frozen', 'remark',
}


# --------------------------------------------------------------------- utils

def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _num(value: Any) -> Optional[float]:
    if _is_blank(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_float(value: Any, default: float = 0.0) -> float:
    number = _num(value)
    return default if number is None else number


def _status(value: Any) -> str:
    return str(value or '').strip().lower()


def _changed(data: Dict[str, Any], old: Dict[str, Any], field: str) -> bool:
    return data.get(field) != old.get(field)


def _key_equal(left: Any, right: Any) -> bool:
    return left is not None and right is not None and str(left) == str(right)


class PurchaseContractGuardError(ValueError):
    """采购合同守卫业务异常；field_name / rule 供 ValidationFailedError 映射。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


# -------------------------------------------------------------------- service

class PurchaseContractGuardService:
    """采购合同头 / 行不变量 + 订单侧合同引用校验。"""

    def __init__(self, data_source, platform_ds=None):
        self.ds = data_source
        # 单库部署回落应用库；单测可显式注入（生产保持 None → 平台库）
        self.platform_ds = platform_ds

    # ==================================================================
    # 合同头（C-PC-1~6 / 9 / 12 / 14 / 15 / 16）
    # ==================================================================
    def validate_contract_write(self, data: Dict[str, Any],
                                old_data: Optional[Dict[str, Any]] = None,
                                is_create: bool = False) -> None:
        old = old_data or {}

        # C-PC-15 冻结：非备注字段一律拒绝
        if not is_create and str(old.get('is_frozen')) in ('1', 'True', 'true'):
            changed = [field for field in data
                       if field not in _FROZEN_ALLOWED_FIELDS
                       and _changed(data, old, field)]
            if changed:
                raise PurchaseContractGuardError(
                    '合同已冻结，禁止修改（可修改字段仅备注）: %s'
                    % ', '.join(sorted(changed)[:8]),
                    field_name=changed[0], rule='C-PC-15')

        # C-PC-1 / C-PC-3 编号与关键字段不可改
        if not is_create and _changed(data, old, 'contract_no') \
                and old.get('contract_no'):
            raise PurchaseContractGuardError(
                '合同编号生成后不可修改', field_name='contract_no', rule='C-PC-1')
        if not is_create and _status(old.get('status')) not in ('', STATUS_DRAFT):
            for field in ('supplier_party_id', 'currency_id'):
                if _changed(data, old, field) and not _is_blank(old.get(field)):
                    raise PurchaseContractGuardError(
                        '合同生效后不可修改%s' % field,
                        field_name=field, rule='C-PC-3')

        # C-PC-2 有效期
        effective_from = data.get('effective_from', old.get('effective_from'))
        effective_to = data.get('effective_to', old.get('effective_to'))
        if not _is_blank(effective_from) and not _is_blank(effective_to) \
                and str(effective_to) < str(effective_from):
            raise PurchaseContractGuardError(
                '失效日期不能早于生效日期',
                field_name='effective_to', rule='C-PC-2')

        # C-PC-9 续签链自指 / 成环
        previous_id = data.get('previous_contract_id',
                               old.get('previous_contract_id'))
        if not is_create or previous_id is not None:
            self._ensure_previous_chain(previous_id, data.get('id') or old.get('id'))

        # C-PC-16 额度上限
        self._validate_amount_limit(data, old, is_create)

        # 以下仅「推进到 active」时校验
        new_status = _status(data.get('status'))
        old_status = _status(old.get('status'))
        if new_status == STATUS_ACTIVE and (is_create or old_status != STATUS_ACTIVE):
            self._validate_activation(data, old, is_create)

        # C-PC-6 终止原因必填
        if new_status == STATUS_TERMINATED and old_status != STATUS_TERMINATED:
            if _is_blank(data.get('terminated_reason',
                                  old.get('terminated_reason'))):
                raise PurchaseContractGuardError(
                    '终止合同必须填写终止原因',
                    field_name='terminated_reason', rule='C-PC-6')

        # C-PC-12 重开：closed → active
        if old_status == STATUS_CLOSED and new_status == STATUS_ACTIVE:
            self._validate_reopen(data, old)

    def _validate_activation(self, data: Dict[str, Any], old: Dict[str, Any],
                             is_create: bool) -> None:
        contract_id = data.get('id') or old.get('id')

        # C-PC-5 审批门禁
        approval = _status(data.get('approval_status',
                                    old.get('approval_status')))
        if approval in (APPROVAL_PENDING, APPROVAL_REJECTED):
            raise PurchaseContractGuardError(
                '审批%s的合同不能生效' % ('中' if approval == APPROVAL_PENDING else '被驳回'),
                field_name='approval_status', rule='C-PC-5')
        if approval == APPROVAL_APPROVED:
            approved_by = data.get('approved_by', old.get('approved_by'))
            approved_at = data.get('approved_at', old.get('approved_at'))
            if _is_blank(approved_by) or _is_blank(approved_at):
                raise PurchaseContractGuardError(
                    '审批通过必须同时写入审批人与审批时间',
                    field_name='approved_by', rule='C-PC-5')
        elif approval not in APPROVAL_ACTIVE_ALLOWED:
            # 存量写路径无 approval_status（manage_api / Excel 导入）：
            # 沿用金额阈值口径，未税金额低于 pc_approval_threshold 时免审
            threshold = self._approval_threshold(
                data.get('purchase_org_id') or old.get('purchase_org_id'))
            amount = self._contract_amount(data, old)
            if threshold <= 0 or amount + _QTY_EPSILON >= threshold:
                approved_by = data.get('approved_by', old.get('approved_by'))
                approved_at = data.get('approved_at', old.get('approved_at'))
                if _is_blank(approved_by) or _is_blank(approved_at):
                    raise PurchaseContractGuardError(
                        '合同尚未审批通过（approval_status=%s），不能生效'
                        % (approval or '空'),
                        field_name='approval_status', rule='C-PC-5')

        # C-PC-14 至少一行
        if not is_create and contract_id not in (None, ''):
            if self._line_count(contract_id) <= 0:
                raise PurchaseContractGuardError(
                    '合同没有明细行，不能生效',
                    field_name='status', rule='C-PC-14')

        # 快照 over_release_mode（G-PC-1/11 读快照）
        if _is_blank(data.get('over_release_mode')) and _is_blank(old.get('over_release_mode')):
            data['over_release_mode'] = self._resolve_over_release_mode(
                data.get('purchase_org_id') or old.get('purchase_org_id'))

    def _validate_amount_limit(self, data: Dict[str, Any], old: Dict[str, Any],
                               is_create: bool) -> None:
        amount_limit = data.get('amount_limit')
        if _is_blank(amount_limit):
            return
        limit = _to_float(amount_limit)
        min_release = _to_float(data.get(
            'min_release_amount', old.get('min_release_amount')), 0.0)
        if limit < min_release:
            raise PurchaseContractGuardError(
                '合同金额上限 %g 不能低于单次最小释放金额 %g' % (limit, min_release),
                field_name='amount_limit', rule='C-PC-16')

        contract_id = data.get('id') or old.get('id')
        if is_create or contract_id in (None, ''):
            return
        released = self._consumed_amount_for_contract(contract_id)
        if released is not None and limit + _QTY_EPSILON < released:
            raise PurchaseContractGuardError(
                '合同金额上限 %g 不能低于已释放金额 %g' % (limit, released),
                field_name='amount_limit', rule='C-PC-16')

        value_lines_total = self._value_lines_amount_total(contract_id)
        if value_lines_total is not None and value_lines_total > limit + _QTY_EPSILON:
            raise PurchaseContractGuardError(
                '价值型行金额合计 %g 超过合同金额上限 %g'
                % (value_lines_total, limit),
                field_name='amount_limit', rule='C-PC-16')

    def _validate_reopen(self, data: Dict[str, Any], old: Dict[str, Any]) -> None:
        contract_id = data.get('id') or old.get('id')
        if _is_blank(data.get('reopen_reason', old.get('reopen_reason'))):
            raise PurchaseContractGuardError(
                '重开合同必须填写重开原因',
                field_name='reopen_reason', rule='C-PC-12')
        remaining = self._remaining_total(contract_id)
        if remaining is not None and remaining <= _QTY_EPSILON:
            raise PurchaseContractGuardError(
                '合同已无剩余可释放量，不能重开',
                field_name='status', rule='C-PC-12')
        # 重走审批：本次推进 active 前清空旧的审批缓存，由拦截器重新解析策略
        data['approval_status'] = APPROVAL_NOT_REQUIRED
        data.pop('approved_by', None)
        data.pop('approved_at', None)

    def _ensure_previous_chain(self, previous_id: Any, current_id: Any) -> None:
        """C-PC-9：续签链不得自指 / 成环（最大回溯深度 50）。"""
        if _is_blank(previous_id):
            return
        if not _is_blank(current_id) and str(previous_id) == str(current_id):
            raise PurchaseContractGuardError(
                '前序合同不能指向自身',
                field_name='previous_contract_id', rule='C-PC-9')
        seen = set()
        cursor = previous_id
        depth = 0
        while not _is_blank(cursor) and depth < _CHAIN_MAX_DEPTH:
            key = str(cursor)
            if key in seen:
                raise PurchaseContractGuardError(
                    '续签链存在循环引用', field_name='previous_contract_id',
                    rule='C-PC-9')
            seen.add(key)
            if not _is_blank(current_id) and key == str(current_id):
                raise PurchaseContractGuardError(
                    '续签链不能回指本合同', field_name='previous_contract_id',
                    rule='C-PC-9')
            cursor = self._load_previous_id(cursor)
            depth += 1
        if depth >= _CHAIN_MAX_DEPTH:
            raise PurchaseContractGuardError(
                '续签链层级超过 %d，疑似脏数据' % _CHAIN_MAX_DEPTH,
                field_name='previous_contract_id', rule='C-PC-9')

    # ==================================================================
    # 合同行（C-PC-7~11 / 13）
    # ==================================================================
    def validate_contract_line_write(self, data: Dict[str, Any],
                                     old_data: Optional[Dict[str, Any]] = None,
                                     is_create: bool = True) -> None:
        old = old_data or {}
        contract_id = data.get('contract_id', old.get('contract_id'))
        contract = self._load_contract(contract_id)

        # C-PC-7 非 draft 头禁增删改行
        if contract and _status(contract.get('status')) != STATUS_DRAFT:
            raise PurchaseContractGuardError(
                '合同 %s 非草稿状态，禁止增删改行'
                % (contract.get('contract_no') or contract_id),
                field_name='contract_id', rule='C-PC-7')
        if contract and str(contract.get('is_frozen')).lower() in ('1', 'true'):
            raise PurchaseContractGuardError(
                '合同已冻结，禁止修改明细行',
                field_name='contract_id', rule='C-PC-15')

        # 必填：物料空则描述必填
        if _is_blank(data.get('item_id', old.get('item_id'))) \
                and _is_blank(data.get('description', old.get('description'))):
            raise PurchaseContractGuardError(
                '物料为空时行描述必填',
                field_name='description', rule='C-PC-7')

        # C-PC-7 行有效期落在头有效期内
        if contract:
            head_from = contract.get('effective_from')
            head_to = contract.get('effective_to')
            line_from = data.get('line_from', old.get('line_from'))
            line_to = data.get('line_to', old.get('line_to'))
            if not _is_blank(line_from) and not _is_blank(head_from) \
                    and str(line_from) < str(head_from):
                raise PurchaseContractGuardError(
                    '行生效日期不能早于合同生效日期',
                    field_name='line_from', rule='C-PC-7')
            if not _is_blank(line_to) and not _is_blank(head_to) \
                    and str(line_to) > str(head_to):
                raise PurchaseContractGuardError(
                    '行失效日期不能晚于合同失效日期',
                    field_name='line_to', rule='C-PC-7')

        # C-PC-10 额度口径二选一
        measure = _status(data.get('measure', old.get('measure'))) or MEASURE_QUANTITY
        if measure not in MEASURES:
            raise PurchaseContractGuardError(
                '额度口径只能是 quantity 或 value',
                field_name='measure', rule='C-PC-10')
        contract_qty = _to_float(data.get('contract_qty', old.get('contract_qty')))
        if contract_qty <= 0:
            raise PurchaseContractGuardError(
                '承诺数量必须大于 0', field_name='contract_qty', rule='C-PC-10')
        contract_amount = _to_float(
            data.get('contract_amount', old.get('contract_amount')), 0.0)
        if measure == MEASURE_VALUE and contract_amount <= 0:
            raise PurchaseContractGuardError(
                '金额型合同行的合同金额必须大于 0',
                field_name='contract_amount', rule='C-PC-10')

        # C-PC-11 金额型必须有单价
        unit_price = _to_float(data.get('unit_price', old.get('unit_price')))
        if measure == MEASURE_VALUE and unit_price <= 0:
            raise PurchaseContractGuardError(
                '金额型合同行的合同单价必须大于 0',
                field_name='unit_price', rule='C-PC-11')

        # C-PC-18 价格阶梯（仅数量型行；档位必须连续、不重叠、非负）
        rate_table_id = data.get('rate_table_id', old.get('rate_table_id'))
        if not _is_blank(rate_table_id):
            if measure != MEASURE_QUANTITY:
                raise PurchaseContractGuardError(
                    '金额型合同行不允许挂价格阶梯（rate_table_id）',
                    field_name='rate_table_id', rule='C-PC-18')
            self._validate_rate_table(rate_table_id, contract)

        # C-PC-8 服务字段
        start = data.get('service_start_date', old.get('service_start_date'))
        end = data.get('service_end_date', old.get('service_end_date'))
        if not _is_blank(start) and not _is_blank(end) and str(end) < str(start):
            raise PurchaseContractGuardError(
                '服务结束日期不能早于服务开始日期',
                field_name='service_end_date', rule='C-PC-8')
        billing = _status(data.get('billing_method', old.get('billing_method')))
        if billing and billing not in BILLING_METHODS:
            raise PurchaseContractGuardError(
                '计费方式不在枚举内: %s' % billing,
                field_name='billing_method', rule='C-PC-8')

        # C-PC-13 服务计费分支（Wave A 只放开 fixed_price / time_and_material）
        if billing:
            if billing == 'milestone':
                raise PurchaseContractGuardError(
                    '里程碑计费依赖期次计划，Wave A 暂不支持',
                    field_name='billing_method', rule='C-PC-13')
            if billing == 'fixed_price' and unit_price <= 0:
                raise PurchaseContractGuardError(
                    '固定价服务行必须填写合同单价',
                    field_name='unit_price', rule='C-PC-13')
            if billing == 'time_and_material' and contract_amount <= 0:
                raise PurchaseContractGuardError(
                    '工时材料服务行必须填写合同金额',
                    field_name='contract_amount', rule='C-PC-13')

    # ==================================================================
    # 期次计划（G-PC-10）
    # ==================================================================
    def validate_schedule_write(self, data: Dict[str, Any],
                                old_data: Optional[Dict[str, Any]] = None,
                                is_create: bool = False) -> None:
        """期次写入门禁：行状态 / 量或比例二选一 / 合计不超 / 日期与状态一致。"""
        old = old_data or {}
        merged = dict(old)
        merged.update({k: v for k, v in data.items() if v is not None})
        line_id = merged.get('contract_line_id')
        if _is_blank(line_id):
            raise PurchaseContractGuardError(
                '期次必须指定合同行', field_name='contract_line_id', rule='G-PC-10')
        line = self._load_contract_line(line_id)
        if not line:
            raise PurchaseContractGuardError(
                '合同行不存在: %s' % line_id,
                field_name='contract_line_id', rule='G-PC-10')
        if _status(line.get('status')) in (LINE_STATUS_CANCELLED, LINE_STATUS_CLOSED):
            raise PurchaseContractGuardError(
                '合同行已%s，不可排期'
                % ('取消' if _status(line.get('status')) == LINE_STATUS_CANCELLED
                   else '关闭'),
                field_name='contract_line_id', rule='G-PC-10')

        planned = _num(merged.get('planned_qty'))
        ratio = _num(merged.get('ratio_percent'))
        if (planned is None) == (ratio is None):
            raise PurchaseContractGuardError(
                '期次计划量与期次比例必须且只能填一个',
                field_name='planned_qty', rule='G-PC-10')

        measure = _status(line.get('measure')) or MEASURE_QUANTITY
        if measure == MEASURE_VALUE and planned is not None:
            raise PurchaseContractGuardError(
                '金额型合同行只能按期次比例排期，不可填计划量',
                field_name='planned_qty', rule='G-PC-10')
        if measure == MEASURE_QUANTITY and planned is not None and planned <= 0:
            raise PurchaseContractGuardError(
                '期次计划量必须大于 0', field_name='planned_qty', rule='G-PC-10')
        if ratio is not None and not (0 < ratio <= 100):
            raise PurchaseContractGuardError(
                '期次比例必须在 (0, 100] 区间', field_name='ratio_percent',
                rule='G-PC-10')

        status = _status(merged.get('status')) or SCHEDULE_PLANNED
        if status not in SCHEDULE_STATUSES:
            raise PurchaseContractGuardError(
                '期次状态非法: %s' % merged.get('status'),
                field_name='status', rule='G-PC-10')
        if status == SCHEDULE_INVOICED and _is_blank(merged.get('invoice_id')):
            raise PurchaseContractGuardError(
                '期次置为已开票必须回写发票（invoice_id）',
                field_name='status', rule='G-PC-10')
        milestone = _status(merged.get('milestone_type'))
        if milestone and milestone not in MILESTONE_TYPES:
            raise PurchaseContractGuardError(
                '里程碑类型非法: %s' % merged.get('milestone_type'),
                field_name='milestone_type', rule='G-PC-10')

        # 日期：期次不早于行生效、不晚于行失效、结束不早于开始
        period_from = str(merged.get('period_from') or '')[:10] or None
        period_to = str(merged.get('period_to') or '')[:10] or None
        if not period_from:
            raise PurchaseContractGuardError(
                '期次开始日必填', field_name='period_from', rule='G-PC-10')
        if period_to and period_to < period_from:
            raise PurchaseContractGuardError(
                '期次结束日不能早于开始日', field_name='period_to', rule='G-PC-10')
        line_from = str(line.get('line_from') or '')[:10] or None
        line_to = str(line.get('line_to') or '')[:10] or None
        if line_from and period_from < line_from:
            raise PurchaseContractGuardError(
                '期次开始日早于合同行生效日 %s' % line_from,
                field_name='period_from', rule='G-PC-10')
        if line_to and (period_to or period_from) > line_to:
            raise PurchaseContractGuardError(
                '期次超出合同行有效期（失效日 %s）' % line_to,
                field_name='period_to', rule='G-PC-10')

        self._validate_schedule_totals(line_id, line, merged, status,
                                       planned, ratio)

    def _validate_schedule_totals(self, line_id: Any, line: Dict[str, Any],
                                  merged: Dict[str, Any], status: str,
                                  planned: Optional[float],
                                  ratio: Optional[float]) -> None:
        exclude_id = merged.get('id')
        try:
            rows = self.ds.query(
                'SELECT id, planned_qty, ratio_percent FROM %s '
                'WHERE contract_line_id = ? AND status != ?' % SCHEDULE_TABLE,
                [line_id, SCHEDULE_CANCELLED])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → 跳过合计校验
            logger.debug('[purchase_contract_guard] 读取期次合计失败: %s', exc)
            return
        total_qty = 0.0
        total_ratio = 0.0
        for row in rows:
            if exclude_id not in (None, '') and _key_equal(row.get('id'), exclude_id):
                continue
            total_qty += _to_float(row.get('planned_qty'))
            total_ratio += _to_float(row.get('ratio_percent'))
        if status != SCHEDULE_CANCELLED:
            total_qty += planned or 0.0
            total_ratio += ratio or 0.0
        limit_qty = _to_float(line.get('contract_qty'))
        if limit_qty > 0 and total_qty > limit_qty + _QTY_EPSILON:
            raise PurchaseContractGuardError(
                '期次计划量合计 %g 超过合同行数量 %g' % (total_qty, limit_qty),
                field_name='planned_qty', rule='G-PC-10')
        if total_ratio > 100 + _QTY_EPSILON:
            raise PurchaseContractGuardError(
                '期次比例合计 %g 超过 100' % total_ratio,
                field_name='ratio_percent', rule='G-PC-10')

    def _validate_rate_table(self, rate_table_id: Any,
                             contract: Optional[Dict[str, Any]]) -> None:
        """C-PC-18：阶梯表 active / 币种一致 / 档位升序连续不重叠 / 费率非负。"""
        try:
            tables = self.ds.query(
                'SELECT id, code, status, currency FROM rate_tables WHERE id = ?',
                [rate_table_id])
        except Exception as exc:  # noqa: BLE001 - 老库无阶梯表 → 不阻断
            logger.warning('[purchase_contract_guard] 读取价格阶梯 %s 失败: %s',
                           rate_table_id, exc)
            return
        table = tables[0] if tables else None
        if not table or _status(table.get('status')) != 'active':
            raise PurchaseContractGuardError(
                '价格阶梯表不存在或非 active: %s' % rate_table_id,
                field_name='rate_table_id', rule='C-PC-18')

        table_currency = str(table.get('currency') or '').strip().upper()
        contract_currency = self._currency_code((contract or {}).get('currency_id'))
        if table_currency and contract_currency \
                and table_currency != contract_currency:
            raise PurchaseContractGuardError(
                '价格阶梯币种 %s 与合同币种 %s 不一致'
                % (table_currency, contract_currency),
                field_name='rate_table_id', rule='C-PC-18')

        try:
            records = self.ds.query(
                "SELECT id, qty_from, qty_to, rate FROM rate_records "
                " WHERE rate_table_id = ? AND status = 'active' "
                " ORDER BY COALESCE(qty_from, -1) ASC, id ASC", [rate_table_id])
        except Exception as exc:  # noqa: BLE001 - 档位表缺失 → 不阻断
            logger.warning('[purchase_contract_guard] 读取价格阶梯 %s 档位失败: %s',
                           rate_table_id, exc)
            return

        previous_to = None
        band_index = 0
        for rec in records:
            lower = _num(rec.get('qty_from'))
            if lower is None:
                continue  # 平铺价记录不参与档位连续性校验
            upper = _num(rec.get('qty_to'))
            rate = _num(rec.get('rate'))
            if lower < 0:
                raise PurchaseContractGuardError(
                    '价格阶梯档位下限不能为负（%g）' % lower,
                    field_name='rate_table_id', rule='C-PC-18')
            if rate is None or rate < 0:
                raise PurchaseContractGuardError(
                    '价格阶梯档位费率不能为负', field_name='rate_table_id',
                    rule='C-PC-18')
            if upper is not None and upper <= lower:
                raise PurchaseContractGuardError(
                    '价格阶梯档位上限 %g 必须大于下限 %g' % (upper, lower),
                    field_name='rate_table_id', rule='C-PC-18')
            if band_index > 0 and previous_to is None:
                raise PurchaseContractGuardError(
                    '价格阶梯档位不连续：前档无上限却存在后续档位',
                    field_name='rate_table_id', rule='C-PC-18')
            if band_index > 0 and abs(previous_to - lower) > _QTY_EPSILON:
                raise PurchaseContractGuardError(
                    '价格阶梯档位不连续：上一档上限 %g 与当前档下限 %g 不衔接'
                    % (previous_to, lower),
                    field_name='rate_table_id', rule='C-PC-18')
            previous_to = upper
            band_index += 1

    def validate_contract_delete(self, contract_id: Any) -> None:
        """G-PC-8：非 draft 一律拒绝删除。"""
        contract = self._load_contract(contract_id)
        if contract and _status(contract.get('status')) != STATUS_DRAFT:
            raise PurchaseContractGuardError(
                '仅草稿合同可删除（当前 %s）' % contract.get('status'),
                field_name='id', rule='G-PC-8')

    # ==================================================================
    # 订单头（G-PC-2/3/4/6/13 + 默认值）
    # ==================================================================
    def validate_order_write(self, data: Dict[str, Any],
                             old_data: Optional[Dict[str, Any]] = None,
                             is_create: bool = False) -> None:
        old = old_data or {}
        contract_id = data.get('contract_id', old.get('contract_id'))
        if _is_blank(contract_id):
            return
        link_changed = is_create or str(contract_id) != str(old.get('contract_id'))
        contract = self._load_contract(contract_id)
        if not contract:
            raise PurchaseContractGuardError(
                '采购合同不存在: %s' % contract_id,
                field_name='contract_id', rule='G-PC-6')

        # G-PC-6 仅 active 可引用（仅建立 / 更换关联时判定，避免合同关闭后卡死存量订单流转）
        if link_changed and _status(contract.get('status')) != STATUS_ACTIVE:
            raise PurchaseContractGuardError(
                '合同 %s 状态为 %s，不能被采购订单引用'
                % (contract.get('contract_no') or contract_id,
                   contract.get('status')),
                field_name='contract_id', rule='G-PC-6')

        # G-PC-3 供应商一致
        supplier = data.get('supplier_party_id', old.get('supplier_party_id'))
        if not _is_blank(supplier) and not _is_blank(contract.get('supplier_party_id')) \
                and str(supplier) != str(contract.get('supplier_party_id')):
            raise PurchaseContractGuardError(
                '订单供应商与合同供应商不一致',
                field_name='supplier_party_id', rule='G-PC-3')

        # G-PC-4 组织 / 法人一致
        purchase_org = data.get('purchase_org_id', old.get('purchase_org_id'))
        if not _is_blank(purchase_org) and not _is_blank(contract.get('purchase_org_id')) \
                and str(purchase_org) != str(contract.get('purchase_org_id')):
            raise PurchaseContractGuardError(
                '订单采购组织与合同采购组织不一致',
                field_name='purchase_org_id', rule='G-PC-4')
        po_legal = data.get('purchase_legal_entity_id',
                            old.get('purchase_legal_entity_id'))
        ct_legal = contract.get('purchase_legal_entity_id')
        if not _is_blank(po_legal) and not _is_blank(ct_legal) \
                and str(po_legal) != str(ct_legal):
            raise PurchaseContractGuardError(
                '订单采购法人与合同采购法人不一致',
                field_name='purchase_legal_entity_id', rule='G-PC-4')

        # G-PC-4 业务实体一致（契约双方非空才判，避免存量单被卡）
        po_org = data.get('org_id', old.get('org_id'))
        ct_org = contract.get('org_id')
        if not _is_blank(po_org) and not _is_blank(ct_org) \
                and str(po_org) != str(ct_org):
            raise PurchaseContractGuardError(
                '订单业务实体与合同业务实体不一致',
                field_name='org_id', rule='G-PC-4')

        # G-PC-13 币种一致（任一侧空 fail-open）
        currency = data.get('currency_id', old.get('currency_id'))
        if not _is_blank(currency) and not _is_blank(contract.get('currency_id')) \
                and str(currency) != str(contract.get('currency_id')):
            raise PurchaseContractGuardError(
                '订单币种与合同币种不一致',
                field_name='currency_id', rule='G-PC-13')

        # G-PC-2 订单日期落在合同有效期内
        order_date = data.get('requested_date', old.get('requested_date'))
        if _is_blank(order_date):
            order_date = data.get('order_date', old.get('order_date'))
        if not _is_blank(order_date):
            if not _is_blank(contract.get('effective_from')) \
                    and str(order_date) < str(contract.get('effective_from')):
                raise PurchaseContractGuardError(
                    '订单日期早于合同生效日期',
                    field_name='order_date', rule='G-PC-2')
            if not _is_blank(contract.get('effective_to')) \
                    and str(order_date) > str(contract.get('effective_to')):
                raise PurchaseContractGuardError(
                    '订单日期晚于合同失效日期',
                    field_name='order_date', rule='G-PC-2')

        # G-PC-6 已确认订单禁改挂
        if not is_create and _changed(data, old, 'contract_id') \
                and not _is_blank(old.get('contract_id')) \
                and self._order_status(old.get('id')) not in ('', STATUS_DRAFT):
            raise PurchaseContractGuardError(
                '订单已确认，不可改挂合同',
                field_name='contract_id', rule='G-PC-6')

    def order_defaults(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """合同头默认值：仅填空字段，不覆盖手工录入。"""
        contract_id = data.get('contract_id')
        if _is_blank(contract_id):
            return {}
        contract = self._load_contract(contract_id)
        if not contract:
            return {}
        defaults = {}
        for target, source in (
                ('payment_term_id', 'payment_term_id'),
                ('incoterm_code', 'incoterm_code'),
                ('currency_id', 'currency_id'),
                ('supplier_party_id', 'supplier_party_id'),
                ('purchase_org_id', 'purchase_org_id'),
                ('purchase_legal_entity_id', 'purchase_legal_entity_id'),
                ('org_id', 'org_id')):
            if _is_blank(data.get(target)) and not _is_blank(contract.get(source)):
                defaults[target] = contract.get(source)
        return defaults

    # ==================================================================
    # 订单行（G-PC-1/2/5/6/7/9/11/12/14 + 默认值）
    # ==================================================================
    def validate_line_write(self, data: Dict[str, Any],
                            old_data: Optional[Dict[str, Any]] = None,
                            is_create: bool = True) -> Optional[Dict[str, Any]]:
        """返回 {'detach': True, 'reason': ...} 表示 warn 模式脱钩，其余返回 None。"""
        old = old_data or {}
        contract_line_id = data.get('contract_line_id',
                                    old.get('contract_line_id'))
        if _is_blank(contract_line_id):
            return None
        link_changed = is_create or str(contract_line_id) != str(
            old.get('contract_line_id'))

        line = self._load_contract_line(contract_line_id)
        if not line:
            raise PurchaseContractGuardError(
                '采购合同行不存在: %s' % contract_line_id,
                field_name='contract_line_id', rule='G-PC-7')
        contract = self._load_contract(line.get('contract_id'))

        # G-PC-6 / G-PC-7 合同与行状态（仅建立 / 更换关联时判定）
        if link_changed and contract \
                and _status(contract.get('status')) != STATUS_ACTIVE:
            raise PurchaseContractGuardError(
                '合同 %s 非生效状态，不能释放'
                % (contract.get('contract_no') or line.get('contract_id')),
                field_name='contract_line_id', rule='G-PC-6')
        if link_changed and _status(line.get('status')) == LINE_STATUS_CLOSED:
            raise PurchaseContractGuardError(
                '合同行 %s 已关闭，不能释放' % line.get('line_no'),
                field_name='contract_line_id', rule='G-PC-7')

        order_id = data.get('order_id', old.get('order_id'))
        order = self._load_order(order_id)

        # G-PC-3 / G-PC-4 / G-PC-13（行级兜底：头未必在同一 payload）
        if order and contract:
            if not _is_blank(order.get('supplier_party_id')) \
                    and str(order.get('supplier_party_id')) \
                    != str(contract.get('supplier_party_id')):
                raise PurchaseContractGuardError(
                    '订单供应商与合同供应商不一致',
                    field_name='contract_line_id', rule='G-PC-3')
            if not _is_blank(order.get('purchase_org_id')) \
                    and str(order.get('purchase_org_id')) \
                    != str(contract.get('purchase_org_id')):
                raise PurchaseContractGuardError(
                    '订单采购组织与合同采购组织不一致',
                    field_name='contract_line_id', rule='G-PC-4')
            if not _is_blank(order.get('currency_id')) \
                    and str(order.get('currency_id')) != str(contract.get('currency_id')):
                raise PurchaseContractGuardError(
                    '订单币种与合同币种不一致',
                    field_name='contract_line_id', rule='G-PC-13')

        # G-PC-2 有效期
        line_from = line.get('line_from') or (contract or {}).get('effective_from')
        line_to = line.get('line_to') or (contract or {}).get('effective_to')
        requested = data.get('requested_date', old.get('requested_date'))
        if _is_blank(requested) and order:
            requested = order.get('requested_date') or order.get('order_date')
        if not _is_blank(requested):
            if not _is_blank(line_from) and str(requested) < str(line_from):
                raise PurchaseContractGuardError(
                    '订单需求日期早于合同行生效日期',
                    field_name='requested_date', rule='G-PC-2')
            if not _is_blank(line_to) and str(requested) > str(line_to):
                raise PurchaseContractGuardError(
                    '订单需求日期晚于合同行失效日期',
                    field_name='requested_date', rule='G-PC-2')

        qty = _to_float(data.get('qty', old.get('qty')))
        qty_changed = is_create or qty != _to_float(old.get('qty'))
        measure = _status(line.get('measure')) or MEASURE_QUANTITY
        mode = _status((contract or {}).get('over_release_mode')) \
            or self._resolve_over_release_mode((contract or {}).get('purchase_org_id'))

        # G-PC-9 行类匹配
        po_category = self._type_category(
            data.get('line_type_id', old.get('line_type_id')))
        ct_category = self._type_category(line.get('line_type_id'))
        if po_category and ct_category:
            allowed = LINE_CATEGORY_MAP.get(ct_category)
            if allowed and po_category not in allowed:
                raise PurchaseContractGuardError(
                    '合同行类型 %s 不能释放为订单行类型 %s'
                    % (ct_category, po_category),
                    field_name='line_type_id', rule='G-PC-9')

        # G-PC-15 / G-PC-16 单位与物料一致（建立关联或改数量时判定）
        if link_changed or qty_changed:
            po_uom = data.get('uom_id', old.get('uom_id'))
            ct_uom = line.get('uom_id')
            if not _is_blank(po_uom) and not _is_blank(ct_uom) \
                    and str(po_uom) != str(ct_uom):
                raise PurchaseContractGuardError(
                    '订单行单位与合同行单位不一致（合同 %s / 订单 %s）'
                    % (ct_uom, po_uom),
                    field_name='uom_id', rule='G-PC-15')
            po_item = data.get('item_id', old.get('item_id'))
            ct_item = line.get('item_id')
            if not _is_blank(po_item) and not _is_blank(ct_item) \
                    and str(po_item) != str(ct_item):
                raise PurchaseContractGuardError(
                    '订单行物料与合同行物料不一致',
                    field_name='item_id', rule='G-PC-16')

        # G-PC-14 金额型必须定价（硬拦）
        unit_price = _to_float(data.get('unit_price', old.get('unit_price')))
        if measure == MEASURE_VALUE and qty > 0 and unit_price <= 0:
            raise PurchaseContractGuardError(
                '金额型合同行释放必须填写订单单价',
                field_name='unit_price', rule='G-PC-14')

        # G-PC-12 金额型价格固定
        contract_price = _to_float(line.get('unit_price'))
        if measure == MEASURE_VALUE and contract_price > 0 and unit_price > 0 \
                and abs(unit_price - contract_price) > 1e-9:
            raise PurchaseContractGuardError(
                '金额型合同行释放不允许改价（合同价 %g，订单价 %g）'
                % (contract_price, unit_price),
                field_name='unit_price', rule='G-PC-12')

        # G-PC-5 最小释放量 / 最小释放金额
        min_qty = _to_float(line.get('min_release_qty'))
        if qty_changed and qty > 0 and min_qty > 0 and qty + _QTY_EPSILON < min_qty:
            raise PurchaseContractGuardError(
                '本次释放量 %g 低于合同行 %s 最小起订量 %g'
                % (qty, line.get('line_no'), min_qty),
                field_name='qty', rule='G-PC-5')
        min_amount = _to_float((contract or {}).get('min_release_amount'))
        net_amount = self._preview_net_amount(data, old)
        if min_amount > 0 and net_amount > 0 and net_amount + _QTY_EPSILON < min_amount:
            raise PurchaseContractGuardError(
                '本次释放金额 %g 低于合同最小释放金额 %g' % (net_amount, min_amount),
                field_name='qty', rule='G-PC-5')

        # G-PC-1 数量超量（数量型）
        if qty_changed and qty > 0 and measure == MEASURE_QUANTITY:
            contract_qty = _to_float(line.get('contract_qty'))
            consumed = self._consumed_qty(contract_line_id)
            if consumed is not None:
                current = self._edge_qty(
                    contract_line_id, data.get('id') or old.get('id'))
                available = contract_qty - (consumed - current)
                if qty > available + _QTY_EPSILON:
                    message = ('释放量超合同余量：合同行 %s 合同量 %g，已释放 %g，'
                               '本次 %g，可释放 %g'
                               % (line.get('line_no'), contract_qty, consumed, qty,
                                  max(available, 0.0)))
                    if mode != OVER_RELEASE_BLOCK:
                        return {'detach': True, 'reason': message}
                    raise PurchaseContractGuardError(
                        message, field_name='qty', rule='G-PC-1')

        # G-PC-11 金额超限（行 contract_amount 受 warn/block；头 amount_limit 恒拦）
        if measure == MEASURE_VALUE and net_amount > 0:
            old_net = self._preview_net_amount(old, None) if old else 0.0
            if is_create or abs(net_amount - old_net) > _QTY_EPSILON:
                contract_amount = _to_float(line.get('contract_amount'))
                consumed_amount = self._consumed_amount(contract_line_id)
                if consumed_amount is not None and contract_amount > 0:
                    current_amount = self._edge_amount(
                        contract_line_id, data.get('id') or old.get('id'))
                    available_amount = contract_amount \
                        - (consumed_amount - current_amount)
                    if net_amount > available_amount + _QTY_EPSILON:
                        message = ('释放金额超合同行上限：合同行 %s 上限 %g，'
                                   '已释放 %g，本次 %g'
                                   % (line.get('line_no'), contract_amount,
                                      consumed_amount, net_amount))
                        if mode != OVER_RELEASE_BLOCK:
                            return {'detach': True, 'reason': message}
                        raise PurchaseContractGuardError(
                            message, field_name='qty', rule='G-PC-11')

                amount_limit = _to_float((contract or {}).get('amount_limit'))
                if amount_limit > 0:
                    total_used = self._consumed_amount_for_contract(
                        line.get('contract_id'))
                    if total_used is not None:
                        current_total = self._edge_amount(
                            contract_line_id, data.get('id') or old.get('id'))
                        projected = total_used - current_total + net_amount
                        if projected > amount_limit + _QTY_EPSILON:
                            raise PurchaseContractGuardError(
                                '释放金额超合同金额上限 %g（已释放 %g，本次 %g）'
                                % (amount_limit, total_used, net_amount),
                                field_name='qty', rule='G-PC-11')
        return None

    def line_defaults(self, data: Dict[str, Any],
                      old_data: Optional[Dict[str, Any]] = None,
                      is_create: bool = True) -> Dict[str, Any]:
        """合同行默认值：单位 / 单价 / 税码 / 税率 / 服务验收与服务期，仅填空字段。"""
        contract_line_id = data.get('contract_line_id')
        if _is_blank(contract_line_id):
            return {}
        line = self._load_contract_line(contract_line_id)
        if not line:
            return {}
        defaults = {}
        # 价格阶梯：入参 qty 非空且行挂 rate_table_id 时按档取默认价（手工价不覆盖）
        tier_price = None
        order_qty = _num(data.get('qty'))
        rate_table_id = line.get('rate_table_id')
        if not _is_blank(rate_table_id) and order_qty is not None and order_qty > 0 \
                and _is_blank(data.get('unit_price')):
            consumed = self._consumed_qty(contract_line_id)
            cumulative = None if consumed is None else consumed + order_qty
            tier_price = tier_unit_price(self.ds, rate_table_id, order_qty,
                                         cumulative_qty=cumulative)
        for target in ('uom_id', 'unit_price', 'tax_code_id', 'tax_rate_percent',
                       'service_acceptance_required',
                       'service_start_date', 'service_end_date'):
            if target == 'unit_price' and tier_price is not None:
                defaults['unit_price'] = tier_price
                defaults['price_source'] = 'rate_table'
                continue
            if _is_blank(data.get(target)) and not _is_blank(line.get(target)):
                defaults[target] = line.get(target)
        # 手工改价 / 新录入单价视为 manual（供后续取价动作判断）
        if tier_price is None and _is_blank(data.get('price_source')) and is_create \
                and not _is_blank(data.get('unit_price')):
            defaults['price_source'] = 'manual'
        return defaults

    # ==================================================================
    # 释放边（attach / 反冲）
    # ==================================================================
    def sync_release_edge(self, action: str, line_id: Any,
                          old_data: Optional[Dict[str, Any]] = None) -> None:
        """按订单行写入结果维护 purchase_contract_line_release 边。"""
        if line_id in (None, ''):
            return
        if action == 'crud_delete':
            self._reverse(line_id)
            return
        line = self._load_order_line(line_id)
        if not line:
            return
        old = old_data or {}
        link_changed = str(line.get('contract_line_id') or '') \
            != str(old.get('contract_line_id') or '')
        qty_changed = _to_float(line.get('qty')) != _to_float(old.get('qty'))
        amount_changed = _to_float(line.get('net_amount')) \
            != _to_float(old.get('net_amount'))
        cancel_changed = (_status(line.get('status')) == LINE_STATUS_CANCELLED) \
            != (_status(old.get('status')) == LINE_STATUS_CANCELLED)
        if not (link_changed or qty_changed or amount_changed or cancel_changed):
            return
        self._reverse(line_id)
        self._attach(line, line_id)

    def _attach(self, line: Dict[str, Any], line_id: Any) -> None:
        from meta.core.doc_flow_attach import attach_edge

        contract_line_id = line.get('contract_line_id')
        if _is_blank(contract_line_id):
            return
        if _status(line.get('status')) == LINE_STATUS_CANCELLED:
            return
        qty = _to_float(line.get('qty'))
        if qty <= 0:
            return
        contract_line = self._load_contract_line(contract_line_id) or {}
        # 7 元组幂等键含 target_item：改量后「先反冲再 attach」若沿用裸行 id，
        # 会被判为重放而不写新边（原边只被补偿、仍是 active），余量永久归零。
        # 故按该目标行已有正常边数打版本号，每次重占用产生新边。
        target_item = '%s#%d' % (line_id, self._edge_version(line_id) + 1)
        try:
            attach_edge(
                self.ds, self.platform_ds, RULE_ID, contract_line_id, line_id, qty,
                target_item=target_item,
                unit=str(line.get('uom_id') or ''),
                amount=_to_float(line.get('net_amount')),
                currency=self._load_order_currency(line_id),
                derived_by='purchase_contract_guard_service')
        except Exception as exc:  # noqa: BLE001 - 释放边是附加能力，不阻断订单链路
            logger.warning('[purchase_contract_guard] 写释放边失败 target=%s: %s',
                           line_id, exc)

    def _load_order_currency(self, line_id: Any) -> str:
        """订单头币种（G-PC-13 要求与合同一致，首版取订单侧实际值）。"""
        try:
            rows = self.ds.query(
                'SELECT o.currency_id AS currency_id FROM %s o '
                'JOIN %s l ON l.order_id = o.id WHERE l.id = ?'
                % (ORDER_TABLE, ORDER_LINE_TABLE), [line_id])
        except Exception as exc:  # noqa: BLE001 - 头缺失 / 旧库无列 → 空币种
            logger.debug('[purchase_contract_guard] 读取订单币种 %s 失败: %s',
                         line_id, exc)
            return ''
        if not rows:
            return ''
        return str(rows[0].get('currency_id') or '')

    def _reverse(self, line_id: Any) -> None:
        from meta.core.doc_flow_attach import reverse_edges_by_target

        reverse_edges_by_target(
            self.ds, RULE_ID, ORDER_LINE_OBJECT, line_id,
            ref_id='release:%s:%s' % (line_id, uuid.uuid4().hex[:12]),
            derived_by='purchase_contract_guard_service')

    def _edge_version(self, line_id: Any) -> int:
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS c FROM doc_flow_edges WHERE rule_id = ? '
                "AND target_bo = ? AND target_id = ? AND quantity_sign = 'normal'",
                [RULE_ID, ORDER_LINE_OBJECT, str(line_id)])
        except Exception as exc:  # noqa: BLE001 - 边表缺失 → 从 0 起版
            logger.warning('[purchase_contract_guard] 读取边版本 %s 失败: %s',
                           line_id, exc)
            return 0
        return int(_to_float(rows[0].get('c'))) if rows else 0

    # ==================================================================
    # 行类型解析 / 查询（fail-open）
    # ==================================================================
    def default_line_type_id(self, contract_id: Any,
                             item_group_id: Any = None) -> Optional[int]:
        contract = self._load_contract(contract_id)
        if not contract:
            return None
        doc_type_id = contract.get('document_type_id')
        if _is_blank(doc_type_id):
            return None
        try:
            from meta.services.line_type_service import LineTypeResolver
            resolved = LineTypeResolver(
                self.ds, scope_bo=CONTRACT_OBJECT).resolve(doc_type_id, item_group_id)
        except Exception as exc:  # noqa: BLE001 - 配置表缺失 → 交由必填校验兜底
            logger.warning('[purchase_contract_guard] 解析合同行类型失败: %s', exc)
            return None
        return resolved.get('line_type_id') if resolved else None

    def _load_contract(self, contract_id: Any) -> Optional[Dict[str, Any]]:
        if _is_blank(contract_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, contract_no, status, supplier_party_id, '
                'purchase_org_id, purchase_legal_entity_id, org_id, currency_id, '
                'effective_from, effective_to, payment_term_id, incoterm_code, '
                'document_type_id, net_amount, gross_amount, approval_status, '
                'approved_by, approved_at, terminated_reason, reopen_reason, '
                'over_release_mode, amount_limit, min_release_amount, is_frozen '
                'FROM %s WHERE id = ?' % CONTRACT_TABLE, [contract_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → fail-open
            logger.warning('[purchase_contract_guard] 读取合同 %s 失败: %s',
                           contract_id, exc)
            return None
        return rows[0] if rows else None

    def _load_contract_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _is_blank(line_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, contract_id, line_no, line_type_id, status, '
                'contract_qty, contract_amount, min_release_qty, uom_id, item_id, '
                'unit_price, rate_table_id, tax_code_id, tax_rate_percent, '
                'line_from, line_to, '
                'measure, service_start_date, service_end_date, '
                'service_acceptance_required, billing_method, description '
                'FROM %s WHERE id = ?' % CONTRACT_LINE_TABLE, [line_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → fail-open
            logger.warning('[purchase_contract_guard] 读取合同行 %s 失败: %s',
                           line_id, exc)
            return None
        return rows[0] if rows else None

    def _load_previous_id(self, contract_id: Any) -> Optional[Any]:
        try:
            rows = self.ds.query(
                'SELECT previous_contract_id FROM %s WHERE id = ?'
                % CONTRACT_TABLE, [contract_id])
        except Exception as exc:  # noqa: BLE001 - 旧库无该列 → 跳过
            logger.debug('[purchase_contract_guard] 读取前序合同 %s 失败: %s',
                         contract_id, exc)
            return None
        return rows[0].get('previous_contract_id') if rows else None

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _is_blank(order_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, order_no, status, supplier_party_id, purchase_org_id, '
                'purchase_legal_entity_id, currency_id, order_date, requested_date '
                'FROM %s WHERE id = ?' % ORDER_TABLE, [order_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → fail-open
            logger.warning('[purchase_contract_guard] 读取订单 %s 失败: %s',
                           order_id, exc)
            return None
        return rows[0] if rows else None

    def _order_status(self, order_id: Any) -> str:
        order = self._load_order(order_id)
        return _status((order or {}).get('status'))

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT id, order_id, contract_line_id, qty, uom_id, status, '
                'net_amount FROM %s WHERE id = ?' % ORDER_LINE_TABLE, [line_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → 由调用方兜底
            logger.warning('[purchase_contract_guard] 读取订单行 %s 失败: %s',
                           line_id, exc)
            return None
        return rows[0] if rows else None

    def _line_count(self, contract_id: Any) -> int:
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS c FROM %s WHERE contract_id = ?'
                % CONTRACT_LINE_TABLE, [contract_id])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → 不阻断激活
            logger.warning('[purchase_contract_guard] 统计合同行失败: %s', exc)
            return 1
        return int(_to_float(rows[0].get('c'))) if rows else 0

    def _value_lines_amount_total(self, contract_id: Any) -> Optional[float]:
        try:
            rows = self.ds.query(
                'SELECT COALESCE(SUM(contract_amount), 0) AS total '
                'FROM %s WHERE contract_id = ? AND measure = ?'
                % CONTRACT_LINE_TABLE, [contract_id, MEASURE_VALUE])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → 跳过
            logger.warning('[purchase_contract_guard] 统计价值行金额失败: %s', exc)
            return None
        return _to_float(rows[0].get('total')) if rows else 0.0

    def _consumed_qty(self, contract_line_id: Any) -> Optional[float]:
        try:
            rows = self.ds.query(
                'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                [CONTRACT_LINE_OBJECT, str(contract_line_id),
                 POOL_PURCHASE_CONTRACT])
        except Exception as exc:  # noqa: BLE001 - 视图缺失 → fail-open
            logger.warning('[purchase_contract_guard] 读取已释放量 %s 失败: %s',
                           contract_line_id, exc)
            return None
        return sum(_to_float(row.get('consumed_qty')) for row in rows)

    def _consumed_amount(self, contract_line_id: Any) -> Optional[float]:
        try:
            rows = self.ds.query(
                'SELECT consumed_amount FROM v_doc_flow_consumed_amount '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                [CONTRACT_LINE_OBJECT, str(contract_line_id),
                 POOL_PURCHASE_CONTRACT])
        except Exception as exc:  # noqa: BLE001 - 视图缺失 → fail-open
            logger.warning('[purchase_contract_guard] 读取已释放金额 %s 失败: %s',
                           contract_line_id, exc)
            return None
        return sum(_to_float(row.get('consumed_amount')) for row in rows)

    def _consumed_amount_for_contract(self, contract_id: Any) -> Optional[float]:
        """合同维度 Σ 已释放金额（头 amount_limit 双控用）。"""
        try:
            rows = self.ds.query(
                'SELECT id FROM %s WHERE contract_id = ?' % CONTRACT_LINE_TABLE,
                [contract_id])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → fail-open
            logger.warning('[purchase_contract_guard] 读取合同行列表失败: %s', exc)
            return None
        total = 0.0
        for row in rows:
            value = self._consumed_amount(row.get('id'))
            if value is None:
                return None
            total += value
        return total

    def _remaining_total(self, contract_id: Any) -> Optional[float]:
        """合同剩余可释放量合计（数量型按合同量，金额型按合同金额折算为量）。"""
        if _is_blank(contract_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, measure, contract_qty, contract_amount, unit_price '
                'FROM %s WHERE contract_id = ?' % CONTRACT_LINE_TABLE,
                [contract_id])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → fail-open
            logger.warning('[purchase_contract_guard] 读取合同余量失败: %s', exc)
            return None
        total = 0.0
        for row in rows:
            measure = _status(row.get('measure')) or MEASURE_QUANTITY
            if measure == MEASURE_VALUE:
                consumed = self._consumed_amount(row.get('id'))
                if consumed is None:
                    return None
                amount = _to_float(row.get('contract_amount')) - consumed
                price = _to_float(row.get('unit_price'))
                total += (amount / price) if price > 0 else 0.0
            else:
                consumed = self._consumed_qty(row.get('id'))
                if consumed is None:
                    return None
                total += _to_float(row.get('contract_qty')) - consumed
        return total

    def _edge_qty(self, contract_line_id: Any, line_id: Any) -> float:
        if _is_blank(line_id):
            return 0.0
        try:
            rows = self.ds.query(
                "SELECT COALESCE(SUM(CASE WHEN quantity_sign = 'red' "
                'THEN -quantity ELSE quantity END), 0) AS qty '
                'FROM doc_flow_edges WHERE rule_id = ? AND source_bo = ? '
                "AND source_id = ? AND target_bo = ? AND target_id = ? "
                "AND status = 'active'",
                [RULE_ID, CONTRACT_LINE_OBJECT, str(contract_line_id),
                 ORDER_LINE_OBJECT, str(line_id)])
        except Exception as exc:  # noqa: BLE001 - 边表缺失 → 视为 0
            logger.warning('[purchase_contract_guard] 读取行边 %s 失败: %s',
                           line_id, exc)
            return 0.0
        return _to_float(rows[0].get('qty')) if rows else 0.0

    def _edge_amount(self, contract_line_id: Any, line_id: Any) -> float:
        if _is_blank(line_id):
            return 0.0
        try:
            rows = self.ds.query(
                "SELECT COALESCE(SUM(CASE WHEN quantity_sign = 'red' "
                'THEN -amount ELSE amount END), 0) AS amount '
                'FROM doc_flow_edges WHERE rule_id = ? AND source_bo = ? '
                "AND source_id = ? AND target_bo = ? AND target_id = ? "
                "AND status = 'active'",
                [RULE_ID, CONTRACT_LINE_OBJECT, str(contract_line_id),
                 ORDER_LINE_OBJECT, str(line_id)])
        except Exception as exc:  # noqa: BLE001 - 边表缺失 → 视为 0
            logger.warning('[purchase_contract_guard] 读取行边金额 %s 失败: %s',
                           line_id, exc)
            return 0.0
        return _to_float(rows[0].get('amount')) if rows else 0.0

    def _preview_net_amount(self, data: Dict[str, Any],
                            old_data: Optional[Dict[str, Any]] = None) -> float:
        """按金额内核预演订单行净额（唯一内核 compute_line_amounts）。"""
        line = dict(old_data or {})
        line.update(data or {})
        if _is_blank(line.get('unit_price')):
            return 0.0
        try:
            from meta.services.sales_order_amount_service import compute_line_amounts
            values = compute_line_amounts(
                qty=Decimal(str(line.get('qty') or 0)),
                unit_price=Decimal(str(line.get('unit_price') or 0)))
        except Exception as exc:  # noqa: BLE001 - 内核异常 → 跳过金额校验
            logger.warning('[purchase_contract_guard] 预演行金额失败: %s', exc)
            return 0.0
        return _to_float(values.get('net_amount'))

    def _currency_code(self, currency_id: Any) -> Optional[str]:
        """币种 id → code（C-PC-18 阶梯币种比对）；表缺失 → None 跳过比对。"""
        if _is_blank(currency_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT code FROM currencies WHERE id = ?', [currency_id])
        except Exception as exc:  # noqa: BLE001 - 老库无币种表 → 跳过
            logger.debug('[purchase_contract_guard] 读取币种 %s 失败: %s',
                         currency_id, exc)
            return None
        if not rows:
            return None
        return str(rows[0].get('code') or '').strip().upper() or None

    def _type_category(self, type_id: Any) -> Optional[str]:
        if _is_blank(type_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT line_category FROM type_definitions WHERE id = ?',
                [type_id])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → fail-open
            logger.warning('[purchase_contract_guard] 读取类型 %s 失败: %s',
                           type_id, exc)
            return None
        if not rows:
            return None
        return str(rows[0].get('line_category') or '') or None

    def _resolve_over_release_mode(self, org_id: Any = None) -> str:
        """读取控制参数（仅用于激活时快照；PO 侧读合同快照）。

        `org_id` 传单据业务组织（采购合同取 `purchase_org_id`）；空则不参与
        匹配，仅通配行可命中（与改造前行为一致）。
        """
        dims = {} if _is_blank(org_id) else {'org_id': org_id}
        value = None
        try:
            from meta.services.control_parameter_service import ControlParameterResolver
            value = ControlParameterResolver(self.ds).resolve(
                PARAM_OVER_RELEASE_MODE, dims)
        except Exception as exc:  # noqa: BLE001 - 参数表缺失 → 默认值
            logger.warning('[purchase_contract_guard] 读取 %s 失败: %s',
                           PARAM_OVER_RELEASE_MODE, exc)
        mode = _status(value)
        return mode if mode in OVER_RELEASE_MODES else OVER_RELEASE_WARN

    def _approval_threshold(self, org_id: Any = None) -> float:
        dims = {} if _is_blank(org_id) else {'org_id': org_id}
        try:
            from meta.services.control_parameter_service import ControlParameterResolver
            value = ControlParameterResolver(self.ds).resolve(
                PARAM_APPROVAL_THRESHOLD, dims)
        except Exception as exc:  # noqa: BLE001 - 参数表缺失 → 默认值
            logger.warning('[purchase_contract_guard] 读取 %s 失败: %s',
                           PARAM_APPROVAL_THRESHOLD, exc)
            value = None
        return _to_float(value, 0.0)

    @staticmethod
    def _contract_amount(data: Dict[str, Any],
                         old_data: Optional[Dict[str, Any]] = None) -> float:
        for source in (data, old_data or {}):
            for field in ('net_amount', 'gross_amount'):
                if not _is_blank(source.get(field)):
                    return _to_float(source.get(field))
        return 0.0
