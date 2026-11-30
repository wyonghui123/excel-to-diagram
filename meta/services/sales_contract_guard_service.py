# -*- coding: utf-8 -*-
"""销售合同守卫（Wave A：G-1 ~ G-8 / Wave B：G-9 + OQ-2/4）+ 释放边写边 / 反冲。

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md
      §3.1 服务层不变量 C-R* / §6.5 release = 订单行 / §7 守卫表 / §14.11 写边/反冲范式

守卫落点:
  G-1  超量：Σ 已释放 + 本次 qty > contract_qty        —— 订单行创建/改量
       · 行类匹配：服务合同行 ↔ 服务订单行；物料合同行 ↔ 物料 / 免费行
       · 超量处置按 sc_over_release_mode：block 抛错 / warn 脱钩放行（OQ-4）
  G-2  有效期：订单 requested_date 落在合同 [from, to] 外 —— 订单保存（日期变更或新挂合同）
  G-3  客户一致：订单客户 ≠ 合同客户                    —— 订单保存（新挂/换合同时）
  G-4  组织一致：订单 sales_org_id ≠ 合同 sales_org_id   —— 订单保存（新挂/换合同时）
  G-5  单张 release 最小量：qty < min_release_qty        —— 订单行保存
  G-6  合同状态：仅 active 可被引用                     —— 建立/更换关联时
  G-7  行关闭：status='closed' 的合同行不可再引用        —— 建立/更换关联时
  G-8  合同删除：非 draft 一律拒绝                      —— 合同删除
  G-9  行类限制：仅销售类订单行（material / service / free_of_charge）可引用合同行
  G-10 期次计划：区间倒置 / 期次量与比例未二选一 / Σ 超合同量或超 100%
  G-11 金额超限：Σ 已释放金额 + 本次净额 > contract_amount    —— 价值合同行（measure=value）
  G-12 价格固定：价值合同行要求订单行 unit_price 与合同价一致  —— 价值合同行（measure=value）
  G-13 跨币种：订单头币种 ≠ 合同头币种                          —— 订单保存（新挂合同 / 币种变化）
  G-14 定价完整性：价值合同行释放时订单行必须有有效单价          —— 订单行保存（防未定价静默记 0）

  「新挂/更换关联时」而非「每次保存」：合同全部释放后会自动 close，
  已关联订单的后续状态流转不能被 G-6/G-7 卡死（存量链路零影响）。

合同自身不变量（C-R*，Spec §3.1）:
  C-R2 effective_to >= effective_from
  C-R3 非 draft 禁止改 contract_no / customer_account_id / currency_id，禁删（C-R3/G-8）
  C-R5 active 前审批状态须为 not_required / approved（D5）：pending / rejected
       拒绝生效；approved 时 approved_by / approved_at 非空。无 approval_status
       的存量写路径（manage_api / Excel 导入）沿用 sc_approval_threshold 金额口径
  C-R6 terminated 必填 terminated_reason
  C-R7 行级 line_from/line_to 须落在合同头有效期内
  C-R8 服务字段：service_end_date >= service_start_date；billing_method 在枚举内
  C-R9 续签链：previous_contract_id 不得指向自身，且不得成环
  C-R10 额度口径：measure ∈ {quantity, value}，二者只能选其一（禁止双上限）
  C-R11 价值合同行必须有有效单价（unit_price > 0），否则金额上限无判据

客户 / 组织 / 币种 / 行类一致性全部 fail-open：合同、订单或类型读不到时跳过校验，
不阻断存量链路。
"""

import logging
import uuid
from typing import Any, Dict, Optional

from meta.core.doc_flow_schema import POOL_SALES_CONTRACT
from meta.core.field_freeze import assert_unlocked, policies_for
from meta.core.line_items import LineItems
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.default_resolvers import apply_grouped_defaults, diff_defaults

logger = logging.getLogger(__name__)

CONTRACT_OBJECT = 'sales_contract'
CONTRACT_LINE_OBJECT = 'sales_contract_line'
CONTRACT_SCHEDULE_OBJECT = 'sales_contract_schedule'
ORDER_OBJECT = 'sales_order'
ORDER_LINE_OBJECT = 'sales_order_line'

CONTRACT_TABLE = 'sales_contracts'
CONTRACT_SCHEDULE_TABLE = 'sales_contract_schedules'
ORDER_TABLE = 'sales_orders'
ORDER_LINE_TABLE = 'sales_order_lines'

RULE_ID = 'contract_line_release'

STATUS_ACTIVE = 'active'
STATUS_DRAFT = 'draft'
STATUS_TERMINATED = 'terminated'
LINE_STATUS_OPEN = 'open'
LINE_STATUS_CANCELLED = 'cancelled'

#: D5 审批状态（与 status 正交；事实源 tasks(type=approval)）
APPROVAL_NOT_REQUIRED = 'not_required'
APPROVAL_PENDING = 'pending'
APPROVAL_APPROVED = 'approved'
APPROVAL_REJECTED = 'rejected'
#: 允许合同生效的审批状态
APPROVAL_ACTIVE_ALLOWED = (APPROVAL_NOT_REQUIRED, APPROVAL_APPROVED)

#: 控制参数（v280 种子，domain=sales）：超量释放处置 / 激活免审金额阈值
PARAM_OVER_RELEASE_MODE = 'sc_over_release_mode'
PARAM_APPROVAL_THRESHOLD = 'sc_approval_threshold'
OVER_RELEASE_WARN = 'warn'
OVER_RELEASE_BLOCK = 'block'

#: G-9：可引用合同行的销售类订单行（return / text 拒绝）
SALES_LINE_CATEGORIES = ('material', 'service', 'free_of_charge')
#: G-1 行类匹配：服务合同行只能由服务行释放；其余按物料行口径放行免费行
SERVICE_LINE_CATEGORY = 'service'
MATERIAL_LINE_CATEGORIES = ('material', 'free_of_charge')

#: C-R8：合同行计费方式枚举（与订单行 W2-SVC-5 同口径）
BILLING_METHODS = ('fixed_price', 'time_and_material', 'milestone')
#: C-R10：合同行额度口径（二选一，禁止同一行双上限）
MEASURE_QUANTITY = 'quantity'
MEASURE_VALUE = 'value'
MEASURES = (MEASURE_QUANTITY, MEASURE_VALUE)
#: C-R9：续签链最大回溯深度（防御脏数据成环导致死循环）
PREVIOUS_CHAIN_LIMIT = 32

_QTY_EPSILON = 1e-6


def _is_blank(value: Any) -> bool:
    return value is None or value == ''


def _contract_field_same(field: str, old_value: Any, new_value: Any) -> bool:
    """C-R3 原口径：旧值为空即跳过；否则按文本比较（新值 None 视为空串）。"""
    if _is_blank(old_value):
        return True
    return str(old_value) == str(new_value or '')


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _date_str(value: Any) -> str:
    """日期统一成 YYYY-MM-DD 前缀，便于字符串比较（SQLite 存 TEXT/ISO）。"""
    return str(value)[:10] if value not in (None, '') else ''


class SalesContractGuardError(ValueError):
    """销售合同守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule


class SalesContractGuardService:
    """合同守卫 + 释放边（attach / 反冲）。"""

    def __init__(self, data_source, platform_ds=None):
        self.ds = data_source
        # 单库部署回落应用库；单测可显式注入（生产保持 None → 平台库）
        self.platform_ds = platform_ds

    # ---------------- 订单侧：抬头 ----------------

    def validate_order_write(self, data: Dict[str, Any],
                             old_data: Optional[Dict[str, Any]] = None,
                             is_create: bool = False) -> None:
        """G-2 / G-3 / G-4 / G-6 / G-13：订单抬头与合同的一致性。"""
        contract_id = data.get('contract_id')
        if _is_blank(contract_id):
            return
        old_contract_id = (old_data or {}).get('contract_id')
        contract_changed = is_create or str(contract_id) != str(old_contract_id)
        date_changed = (is_create
                        or _date_str(data.get('requested_date'))
                        != _date_str((old_data or {}).get('requested_date'))
                        or _date_str(data.get('order_date'))
                        != _date_str((old_data or {}).get('order_date')))
        party_changed = (is_create
                         or str(data.get('customer_account_id') or '')
                         != str((old_data or {}).get('customer_account_id') or '')
                         or str(data.get('sales_org_id') or '')
                         != str((old_data or {}).get('sales_org_id') or ''))
        currency_changed = (is_create
                            or str(data.get('currency_id') or '')
                            != str((old_data or {}).get('currency_id') or ''))
        if not (contract_changed or date_changed or party_changed
                or currency_changed):
            return

        contract = self._load_contract(contract_id)
        if contract is None:
            return  # fail-open

        if contract_changed:
            # G-6：仅 active 合同可被引用
            if str(contract.get('status') or '') != STATUS_ACTIVE:
                raise SalesContractGuardError(
                    f'合同 {contract.get("contract_no") or contract_id} 状态为 '
                    f'{contract.get("status")}，仅 active 合同可被订单引用',
                    field_name='contract_id', rule='G-6')
            # G-3：客户一致
            order_customer = str(data.get('customer_account_id') or '')
            contract_customer = str(contract.get('customer_account_id') or '')
            if order_customer and contract_customer \
                    and order_customer != contract_customer:
                raise SalesContractGuardError(
                    '订单客户与合同客户不一致（合同 %s）'
                    % (contract.get('contract_no') or contract_id),
                    field_name='customer_account_id', rule='G-3')
            # G-4：组织一致（Wave A 必须相等）
            order_org = str(data.get('sales_org_id') or '')
            contract_org = str(contract.get('sales_org_id') or '')
            if order_org and contract_org and order_org != contract_org:
                raise SalesContractGuardError(
                    '订单销售组织与合同销售组织不一致（合同 %s）'
                    % (contract.get('contract_no') or contract_id),
                    field_name='sales_org_id', rule='G-4')

        # G-13：跨币种不可比（金额边不按币种分组，必须同币种；任一侧空 fail-open）
        if contract_changed or currency_changed:
            order_currency = str(data.get('currency_id') or '')
            contract_currency = str(contract.get('currency_id') or '')
            if order_currency and contract_currency \
                    and order_currency != contract_currency:
                raise SalesContractGuardError(
                    '订单币种与合同币种不一致（合同 %s：%s ≠ %s）'
                    % (contract.get('contract_no') or contract_id,
                       contract_currency, order_currency),
                    field_name='currency_id', rule='G-13')

        # G-2：requested_date 落在合同有效期内（缺省回落订单日期）
        requested = _date_str(data.get('requested_date')
                              or data.get('order_date'))
        if requested:
            effective_from = _date_str(contract.get('effective_from'))
            effective_to = _date_str(contract.get('effective_to'))
            if effective_from and requested < effective_from:
                raise SalesContractGuardError(
                    f'订单需求日期 {requested} 早于合同生效日 {effective_from}',
                    field_name='requested_date', rule='G-2')
            if effective_to and requested > effective_to:
                raise SalesContractGuardError(
                    f'订单需求日期 {requested} 晚于合同失效日 {effective_to}',
                    field_name='requested_date', rule='G-2')

    def order_defaults(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """新建订单挂合同时带出合同级付款条件（声明见 sales_order.yaml[sales_contract]）。"""
        if _is_blank(data.get('contract_id')):
            return {}
        contract = self._load_contract(data.get('contract_id'))
        if not contract:
            return {}
        resolved = apply_grouped_defaults(
            'sales_order', data, self.ds, 'sales_contract',
            {'_contract': contract})
        return diff_defaults(data, resolved)

    # ---------------- 订单侧：行 ----------------

    def validate_line_write(self, data: Dict[str, Any],
                            old_data: Optional[Dict[str, Any]] = None,
                            is_create: bool = False) -> Optional[Dict[str, Any]]:
        """G-1 / G-5 / G-6 / G-7 / G-9：订单行引用合同行。

        OQ-4：G-1 超量且 sc_over_release_mode='warn' 时不抛错，返回
        ``{'detach': True, 'reason': ...}``；拦截器据此把该行与合同行脱钩
        （contract_line_id 置空），after_action 反冲已写入的释放边。
        """
        contract_line_id = data.get('contract_line_id')
        if _is_blank(contract_line_id):
            return None
        old_contract_line_id = (old_data or {}).get('contract_line_id')
        link_changed = is_create or str(contract_line_id) != str(old_contract_line_id)
        qty_changed = (is_create
                       or _to_float(data.get('qty'))
                       != _to_float((old_data or {}).get('qty')))

        # G-9：仅销售类订单行可引用合同行（退货 / 文本行不参与合同释放）
        order_category = self._order_line_category(data, old_data)
        if order_category and order_category not in SALES_LINE_CATEGORIES:
            raise SalesContractGuardError(
                f'订单行类型 {order_category} 不可引用合同行，'
                f'仅物料 / 服务 / 免费行可关联合同',
                field_name='contract_line_id', rule='G-9')

        line = self._load_contract_line(contract_line_id)
        if line is None:
            return None  # fail-open

        if link_changed:
            # G-7：合同行仅 open 可被引用
            if str(line.get('status') or '') != LINE_STATUS_OPEN:
                raise SalesContractGuardError(
                    f'合同行 {line.get("line_no")} 状态为 {line.get("status")}，'
                    f'不可再引用', field_name='contract_line_id', rule='G-7')
            # G-6（行侧兜底）：合同头须 active
            contract = self._load_contract(line.get('contract_id'))
            if contract is not None \
                    and str(contract.get('status') or '') != STATUS_ACTIVE:
                raise SalesContractGuardError(
                    f'合同 {contract.get("contract_no")} 状态为 '
                    f'{contract.get("status")}，仅 active 合同可被引用',
                    field_name='contract_line_id', rule='G-6')
            # G-1（行类匹配）：服务合同行 ↔ 服务行；物料合同行 ↔ 物料 / 免费行
            contract_category = self._type_category(line.get('line_type_id'))
            if contract_category and order_category:
                allowed = ((SERVICE_LINE_CATEGORY,)
                           if contract_category == SERVICE_LINE_CATEGORY
                           else MATERIAL_LINE_CATEGORIES)
                if order_category not in allowed:
                    raise SalesContractGuardError(
                        f'合同行 {line.get("line_no")} 行类为 {contract_category}，'
                        f'订单行类型 {order_category} 不可释放该合同行',
                        field_name='contract_line_id', rule='G-1')

        measure = str(line.get('measure') or MEASURE_QUANTITY)
        qty = _to_float(data.get('qty'))
        if qty <= 0:
            return None

        # G-12：价值合同行价格固定 —— 订单行改价即断链（spec §7 / §12 R6）
        if measure == MEASURE_VALUE:
            contract_price = line.get('unit_price')
            order_price = data.get('unit_price')
            if _is_blank(order_price):
                order_price = (old_data or {}).get('unit_price')
            if not _is_blank(contract_price) and not _is_blank(order_price) \
                    and abs(_to_float(order_price)
                            - _to_float(contract_price)) > _QTY_EPSILON:
                raise SalesContractGuardError(
                    f'价值合同行 {line.get("line_no")} 价格固定：'
                    f'合同价 {_to_float(contract_price):g}，'
                    f'订单行价格 {_to_float(order_price):g}；'
                    f'如需改价请先解除合同行关联',
                    field_name='unit_price', rule='G-12')

        # G-14：定价完整性 —— 价值合同释放必须可定价
        # 未定价行会让金额边静默记 0（不占额且无报错）；对标 SAP V1801「pricing incomplete」
        if measure == MEASURE_VALUE:
            order_price = data.get('unit_price')
            if _is_blank(order_price):
                order_price = (old_data or {}).get('unit_price')
            if _is_blank(order_price) or _to_float(order_price) <= 0:
                raise SalesContractGuardError(
                    f'价值合同行 {line.get("line_no")} 释放缺少有效单价：'
                    f'未定价行无法计入合同金额额度',
                    field_name='unit_price', rule='G-14')

        if qty_changed and measure == MEASURE_QUANTITY:
            # G-5：单张 release 最小量
            min_qty = _to_float(line.get('min_release_qty'))
            if min_qty > 0 and qty + _QTY_EPSILON < min_qty:
                raise SalesContractGuardError(
                    f'本次释放量 {qty:g} 低于合同行 {line.get("line_no")} '
                    f'最小起订量 {min_qty:g}', field_name='qty', rule='G-5')

            # G-1：Σ 已释放（v_doc_flow_consumed_qty，排除当前行已有边）+ 本次 ≤ 合同量
            contract_qty = _to_float(line.get('contract_qty'))
            consumed = self._consumed_qty(contract_line_id)
            if consumed is not None:
                current = self._edge_qty(contract_line_id,
                                         data.get('id') or (old_data or {}).get('id'))
                available = contract_qty - (consumed - current)
                if qty > available + _QTY_EPSILON:
                    message = (
                        f'释放量超合同余量：合同行 {line.get("line_no")} '
                        f'合同量 {contract_qty:g}，已释放 {consumed:g}，'
                        f'本次 {qty:g}，可释放 {max(available, 0):g}')
                    if self._over_release_mode() != OVER_RELEASE_BLOCK:
                        logger.warning('[sales_contract_guard] %s（warn 模式脱钩放行）',
                                       message)
                        return {'detach': True, 'reason': message}
                    raise SalesContractGuardError(
                        message, field_name='qty', rule='G-1')

        # G-11：价值合同金额上限（Σ 已释放金额，排除当前行已有边 + 本次净额）
        if measure == MEASURE_VALUE:
            net_amount = self._preview_net_amount(data, old_data)
            old_net = self._preview_net_amount(old_data or {}, None)
            if is_create or abs(net_amount - old_net) > _QTY_EPSILON:
                contract_amount = _to_float(line.get('contract_amount'))
                consumed_amount = self._consumed_amount(contract_line_id)
                if net_amount <= 0:
                    # spec §7 已知限制 1：未定价行不占额（仅 debug，不阻断）
                    logger.debug('[sales_contract_guard] 订单行 %s 未定价，跳过 G-11',
                                 data.get('id') or (old_data or {}).get('id'))
                elif consumed_amount is not None and contract_amount > 0:
                    current_amount = self._edge_amount(
                        contract_line_id,
                        data.get('id') or (old_data or {}).get('id'))
                    available_amount = contract_amount \
                        - (consumed_amount - current_amount)
                    if net_amount > available_amount + _QTY_EPSILON:
                        message = (
                            f'释放金额超合同余量：合同行 {line.get("line_no")} '
                            f'合同金额 {contract_amount:g}，'
                            f'已释放 {consumed_amount:g}，本次 {net_amount:g}，'
                            f'可释放 {max(available_amount, 0):g}')
                        if self._over_release_mode() != OVER_RELEASE_BLOCK:
                            logger.warning(
                                '[sales_contract_guard] %s（warn 模式脱钩放行）',
                                message)
                            return {'detach': True, 'reason': message}
                        raise SalesContractGuardError(
                            message, field_name='net_amount', rule='G-11')
        return None

    def line_defaults(self, data: Dict[str, Any],
                      old_data: Optional[Dict[str, Any]] = None,
                      is_create: bool = False) -> Dict[str, Any]:
        """合同行 → 订单行引用取值（声明见 sales_order_line.yaml[sales_contract_line]）。"""
        contract_line_id = data.get('contract_line_id')
        if _is_blank(contract_line_id):
            return {}
        old_contract_line_id = (old_data or {}).get('contract_line_id')
        if not is_create and str(contract_line_id) == str(old_contract_line_id):
            return {}
        line = self._load_contract_line(contract_line_id)
        if not line:
            return {}
        resolved = apply_grouped_defaults(
            'sales_order_line', data, self.ds, 'sales_contract_line',
            {'_contract_line': line})
        return diff_defaults(data, resolved)

    # ---------------- 合同自身 ----------------

    def validate_contract_write(self, data: Dict[str, Any],
                                old_data: Optional[Dict[str, Any]] = None,
                                is_create: bool = False) -> None:
        """C-R2 / C-R3 / C-R5 / C-R6：合同头不变量。"""
        effective_from = _date_str(data.get('effective_from'))
        effective_to = _date_str(data.get('effective_to'))
        if effective_from and effective_to and effective_to < effective_from:
            raise SalesContractGuardError(
                '合同失效日不得早于生效日', field_name='effective_to', rule='C-R2')

        status = str(data.get('status') or '')
        old_status = str((old_data or {}).get('status') or '')

        # C-R3 声明：meta/schemas/sales_contract.yaml › field_freezes（变更感知）
        assert_unlocked(
            data, old_data, is_create=is_create,
            policies=policies_for('sales_contract', rule='C-R3'),
            context={'state': old_status},
            comparator=_contract_field_same,
            error_factory=lambda field, rule: SalesContractGuardError(
                f'合同已离开草稿，{field} 不可修改',
                field_name=field, rule=rule or 'C-R3'))

        if status == STATUS_ACTIVE:
            # D5：approval_status 由拦截器解析审批策略后写入；pending / rejected 拒绝生效
            approval_status = str(
                data.get('approval_status') or '').strip().lower()
            if approval_status:
                if approval_status not in APPROVAL_ACTIVE_ALLOWED:
                    raise SalesContractGuardError(
                        f'合同审批状态为 {approval_status}，'
                        f'仅免审批 / 审批通过可生效',
                        field_name='approval_status', rule='C-R5')
                if approval_status == APPROVAL_APPROVED \
                        and (_is_blank(data.get('approved_by'))
                             or _is_blank(data.get('approved_at'))):
                    raise SalesContractGuardError(
                        '合同审批通过后必须记录审批人 / 审批时间',
                        field_name='approved_by', rule='C-R5')
            # 存量写路径无 approval_status（manage_api / Excel 导入）：
            # 沿用金额阈值口径，未税金额低于 sc_approval_threshold 时免审（OQ-2）
            elif self._contract_amount(data, old_data) \
                    + _QTY_EPSILON >= self._approval_threshold():
                if _is_blank(data.get('approved_by')) \
                        or _is_blank(data.get('approved_at')):
                    raise SalesContractGuardError(
                        '合同激活前必须填写审批人 / 审批时间',
                        field_name='approved_by', rule='C-R5')

        if status == STATUS_TERMINATED:
            if _is_blank(data.get('terminated_reason')):
                raise SalesContractGuardError(
                    '终止合同时必须填写终止原因',
                    field_name='terminated_reason', rule='C-R6')

        # C-R9：续签链不得自指 / 成环（OQ-5）
        previous_id = data.get('previous_contract_id')
        if not _is_blank(previous_id):
            current_id = data.get('id') or (old_data or {}).get('id')
            if not _is_blank(current_id) and str(previous_id) == str(current_id):
                raise SalesContractGuardError(
                    '前序合同不能是合同自身', field_name='previous_contract_id',
                    rule='C-R9')
            self._ensure_previous_chain(previous_id, current_id)

    def validate_contract_delete(self, contract_id: Any) -> None:
        """G-8：非 draft 合同一律拒绝删除。"""
        contract = self._load_contract(contract_id)
        if contract is None:
            return
        if str(contract.get('status') or '') != STATUS_DRAFT:
            raise SalesContractGuardError(
                f'合同 {contract.get("contract_no") or contract_id} 当前状态 '
                f'{contract.get("status")}，仅 draft 可删除',
                field_name='status', rule='G-8')

    def validate_contract_line_write(self, data: Dict[str, Any],
                                     old_data: Optional[Dict[str, Any]] = None,
                                     is_create: bool = False) -> None:
        """C-R7：行有效期不得越出合同头有效期；非 draft 头禁增删行。"""
        line_from = _date_str(data.get('line_from'))
        line_to = _date_str(data.get('line_to'))
        if line_from and line_to and line_to < line_from:
            raise SalesContractGuardError(
                '合同行失效日不得早于生效日', field_name='line_to', rule='C-R7')

        # C-R8：服务字段（§13.5）—— 结束日不得早于开始日；计费方式须在枚举内
        service_from = _date_str(data.get('service_start_date'))
        service_to = _date_str(data.get('service_end_date'))
        if service_from and service_to and service_to < service_from:
            raise SalesContractGuardError(
                '服务结束日不得早于服务开始日',
                field_name='service_end_date', rule='C-R8')
        billing_method = data.get('billing_method')
        if not _is_blank(billing_method) \
                and str(billing_method) not in BILLING_METHODS:
            raise SalesContractGuardError(
                f'计费方式 {billing_method} 不在允许枚举内'
                f'（{"/".join(BILLING_METHODS)}）',
                field_name='billing_method', rule='C-R8')

        # C-R10：额度口径二选一（quantity 校验承诺量 / value 校验合同金额）
        measure = str(data.get('measure') or MEASURE_QUANTITY)
        if measure not in MEASURES:
            raise SalesContractGuardError(
                f'额度口径 {measure} 不在允许枚举内（{"/".join(MEASURES)}）',
                field_name='measure', rule='C-R10')
        contract_amount = _to_float(data.get('contract_amount'))
        if measure == MEASURE_VALUE:
            if contract_amount <= 0:
                raise SalesContractGuardError(
                    '价值合同行（measure=value）必须填写大于 0 的合同金额',
                    field_name='contract_amount', rule='C-R10')
        elif contract_amount > 0:
            raise SalesContractGuardError(
                '数量合同行（measure=quantity）不得填写合同金额：'
                '一个合同行只能有一种上限口径',
                field_name='contract_amount', rule='C-R10')

        # C-R11：价值合同行必须有有效单价（否则 G-11/G-12 失去判据，金额边静默记 0）
        if measure == MEASURE_VALUE:
            unit_price = data.get('unit_price')
            if _is_blank(unit_price) or _to_float(unit_price) <= 0:
                raise SalesContractGuardError(
                    '价值合同行（measure=value）必须填写大于 0 的合同单价',
                    field_name='unit_price', rule='C-R11')

        contract_id = data.get('contract_id') \
            or (old_data or {}).get('contract_id')
        if _is_blank(contract_id):
            return
        contract = self._load_contract(contract_id)
        if contract is None:
            return
        if str(contract.get('status') or '') != STATUS_DRAFT:
            raise SalesContractGuardError(
                '合同已离开草稿，禁止新增 / 修改行',
                field_name='contract_id', rule='C-R7')
        effective_from = _date_str(contract.get('effective_from'))
        effective_to = _date_str(contract.get('effective_to'))
        if line_from and effective_from and line_from < effective_from:
            raise SalesContractGuardError(
                f'行生效日 {line_from} 早于合同生效日 {effective_from}',
                field_name='line_from', rule='C-R7')
        if line_to and effective_to and line_to > effective_to:
            raise SalesContractGuardError(
                f'行失效日 {line_to} 晚于合同失效日 {effective_to}',
                field_name='line_to', rule='C-R7')

    # ---------------- 期次计划 ----------------

    def validate_schedule_write(self, data: Dict[str, Any],
                                old_data: Optional[Dict[str, Any]] = None,
                                is_create: bool = False) -> None:
        """G-10：期次区间 / 二选一 / Σ 不超合同量与 100%。

        · planned_qty 与 ratio_percent 必须且只能填一个
        · Σ 期次量（同一合同行，排除自身）≤ contract_qty
        · Σ 期次比例（同一合同行，排除自身）≤ 100
        合同行读不到时跳过合计校验（fail-open）。
        """
        period_from = _date_str(data.get('period_from'))
        period_to = _date_str(data.get('period_to'))
        if period_from and period_to and period_to < period_from:
            raise SalesContractGuardError(
                '期次结束日不得早于期次开始日',
                field_name='period_to', rule='G-10')

        planned_qty = data.get('planned_qty')
        ratio_percent = data.get('ratio_percent')
        has_planned = not _is_blank(planned_qty)
        has_ratio = not _is_blank(ratio_percent)
        if has_planned == has_ratio:
            raise SalesContractGuardError(
                '期次计划量与期次比例必须且只能填写一项',
                field_name='planned_qty' if not has_planned else 'ratio_percent',
                rule='G-10')
        if has_planned and _to_float(planned_qty) <= 0:
            raise SalesContractGuardError(
                '期次计划量必须大于 0', field_name='planned_qty', rule='G-10')
        if has_ratio and not (_QTY_EPSILON < _to_float(ratio_percent) <= 100):
            raise SalesContractGuardError(
                '期次比例必须在 0 ~ 100 之间', field_name='ratio_percent',
                rule='G-10')

        line_id = data.get('contract_line_id') \
            or (old_data or {}).get('contract_line_id')
        if _is_blank(line_id):
            return
        line = self._load_contract_line(line_id)
        if line is None:
            return  # fail-open
        if str(line.get('status') or '') == LINE_STATUS_CANCELLED:
            raise SalesContractGuardError(
                '已取消的合同行不可计划期次',
                field_name='contract_line_id', rule='G-10')

        line_from = _date_str(line.get('line_from'))
        line_to = _date_str(line.get('line_to'))
        if period_from and line_from and period_from < line_from:
            raise SalesContractGuardError(
                f'期次开始日 {period_from} 早于合同行生效日 {line_from}',
                field_name='period_from', rule='G-10')
        if period_to and line_to and period_to > line_to:
            raise SalesContractGuardError(
                f'期次结束日 {period_to} 晚于合同行失效日 {line_to}',
                field_name='period_to', rule='G-10')

        current_id = data.get('id') or (old_data or {}).get('id')
        totals = self._schedule_totals(line_id, current_id)
        if totals is None:
            return  # 期次表缺失 / 查询失败 → fail-open
        if has_planned:
            contract_qty = _to_float(line.get('contract_qty'))
            total = totals['planned'] + _to_float(planned_qty)
            if total > contract_qty + _QTY_EPSILON:
                raise SalesContractGuardError(
                    f'期次计划量合计 {total:g} 超过合同行合同量 {contract_qty:g}',
                    field_name='planned_qty', rule='G-10')
        if has_ratio:
            total_ratio = totals['ratio'] + _to_float(ratio_percent)
            if total_ratio > 100 + _QTY_EPSILON:
                raise SalesContractGuardError(
                    f'期次比例合计 {total_ratio:g} 超过 100',
                    field_name='ratio_percent', rule='G-10')

    # ---------------- 释放边（attach / 反冲） ----------------

    def sync_release_edge(self, action: str, line_id: Any,
                          old_data: Optional[Dict[str, Any]] = None) -> None:
        """按订单行写入结果维护 contract_line_release 边（Spec §14.11）。

        · 删除 / 取消 / 换合同行 / 改量 → 先 ``reverse_edges_by_target``（ref_id 逐次不同）
        · 仍有效 → ``attach_edge`` 写新边（数量 = 行 qty）
        · 失败只告警（attach 降级口径），不阻断订单链路
        """
        if line_id in (None, ''):
            return
        if action == 'crud_delete':
            self._reverse(line_id)
            return

        line = self._load_order_line(line_id)
        if line is None:
            line = dict(old_data or {})

        if action == 'crud_create':
            self._attach(line, line_id)
            return

        old = dict(old_data or {})
        link_changed = str(line.get('contract_line_id') or '') \
            != str(old.get('contract_line_id') or '')
        qty_changed = _to_float(line.get('qty')) != _to_float(old.get('qty'))
        # 价值合同（Wave C 准入前置）：金额变化同样要反冲重写，
        # 否则改价后旧金额边残留 → 余额永久偏低且无报错（spec §7 / §12 R6）。
        amount_changed = _to_float(line.get('net_amount')) \
            != _to_float(old.get('net_amount'))
        cancel_changed = (str(line.get('status') or '') == LINE_STATUS_CANCELLED) \
            != (str(old.get('status') or '') == LINE_STATUS_CANCELLED)
        if not (link_changed or qty_changed or amount_changed or cancel_changed):
            return
        self._reverse(line_id)
        self._attach(line, line_id)

    def _attach(self, line: Dict[str, Any], line_id: Any) -> None:
        from meta.core.doc_flow_attach import attach_edge

        contract_line_id = line.get('contract_line_id')
        if _is_blank(contract_line_id):
            return
        if str(line.get('status') or '') == LINE_STATUS_CANCELLED:
            return
        qty = _to_float(line.get('qty'))
        if qty <= 0:
            return
        # 7 元组幂等键含 target_item：改量后「先反冲再 attach」若沿用裸行 id，
        # 会被判为重放而不写新边（原边只被补偿、仍是 active），余量永久归零。
        # 故按该目标行已有正常边数打版本号，每次重占用产生新边。
        target_item = '%s#%d' % (line_id, self._edge_version(line_id) + 1)
        attach_edge(
            self.ds, self.platform_ds, RULE_ID, contract_line_id, line_id, qty,
            target_item=target_item,
            unit=str(line.get('uom_id') or ''),
            # 价值合同（Wave C）：同一条边同时承载数量与金额，两个 consumed 视图各取所需
            amount=_to_float(line.get('net_amount')),
            currency=self._load_order_currency(line_id),
            derived_by='sales_contract_guard_service')

    def _load_order_currency(self, line_id: Any) -> str:
        """订单头币种（价值合同按合同币种累计；首版要求合同/订单币种一致）。"""
        try:
            rows = self.ds.query(
                'SELECT o.currency_id AS currency_id FROM %s o '
                'JOIN %s l ON l.order_id = o.id WHERE l.id = ?'
                % (ORDER_TABLE, ORDER_LINE_TABLE), [line_id])
        except Exception as exc:  # noqa: BLE001 - 头缺失 / 旧库无列 → 空币种
            logger.debug('[sales_contract_guard] 读取订单币种 %s 失败: %s',
                         line_id, exc)
            return ''
        if not rows:
            return ''
        return str(rows[0].get('currency_id') or '')

    def _edge_version(self, line_id: Any) -> int:
        """该订单行已有的正常边条数（target_item 版本号，防改量重放吞边）。"""
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS c FROM doc_flow_edges WHERE rule_id = ? '
                "AND target_bo = ? AND target_id = ? AND quantity_sign = 'normal'",
                [RULE_ID, ORDER_LINE_OBJECT, str(line_id)])
        except Exception as exc:  # noqa: BLE001 - 边表缺失 → 从 0 起版
            logger.warning('[sales_contract_guard] 读取边版本 %s 失败: %s',
                           line_id, exc)
            return 0
        return int(_to_float(rows[0].get('c'))) if rows else 0

    def _reverse(self, line_id: Any) -> None:
        from meta.core.doc_flow_attach import reverse_edges_by_target

        reverse_edges_by_target(
            self.ds, RULE_ID, ORDER_LINE_OBJECT, line_id,
            ref_id='release:%s:%s' % (line_id, uuid.uuid4().hex[:12]),
            derived_by='sales_contract_guard_service')

    # ---------------- 查询（fail-open） ----------------

    def default_line_type_id(self, contract_id: Any,
                             item_group_id: Any = None) -> Optional[int]:
        """按合同单据类型 × 物料组解析行类型（Wave D1 / §8.2）。

        `line_type_id` 在 schema 中必填但无默认值；调用方（拦截器）在创建
        合同行且未显式指定类型时用它兜底。返回 None = 无可用行类型。
        """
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
            logger.warning('[sales_contract_guard] 解析合同行类型失败: %s', exc)
            return None
        return resolved.get('line_type_id')

    def _load_contract(self, contract_id: Any) -> Optional[Dict[str, Any]]:
        if _is_blank(contract_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, contract_no, status, customer_account_id, '
                'sales_org_id, currency_id, effective_from, effective_to, '
                'payment_term_id, document_type_id FROM %s WHERE id = ?' % CONTRACT_TABLE,
                [contract_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → fail-open
            logger.warning('[sales_contract_guard] 读取合同 %s 失败: %s',
                           contract_id, exc)
            return None
        return rows[0] if rows else None

    def _load_contract_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _is_blank(line_id):
            return None
        try:
            return LineItems(self.ds, 'sales_contract').load_one(
                line_id,
                columns=('id, contract_id, line_no, line_type_id, status, '
                         'contract_qty, min_release_qty, uom_id, unit_price, '
                         'tax_code_id, tax_rate_percent, line_from, line_to, '
                         'measure, contract_amount'))
        except Exception as exc:  # noqa: BLE001 - 查询失败 → fail-open
            logger.warning('[sales_contract_guard] 读取合同行 %s 失败: %s',
                           line_id, exc)
            return None

    def _load_contract_previous(self, contract_id: Any) -> Optional[Any]:
        """读取合同的 previous_contract_id（列不存在 / 查询失败 → None）。"""
        try:
            rows = self.ds.query(
                'SELECT previous_contract_id FROM %s WHERE id = ?'
                % CONTRACT_TABLE, [contract_id])
        except Exception as exc:  # noqa: BLE001 - 旧库无该列 → 跳过校验
            logger.debug('[sales_contract_guard] 读取前序合同 %s 失败: %s',
                         contract_id, exc)
            return None
        if not rows:
            return None
        return rows[0].get('previous_contract_id')

    def _schedule_totals(self, contract_line_id: Any,
                         exclude_id: Any = None) -> Optional[Dict[str, float]]:
        """Σ 期次量 / Σ 期次比例（排除当前期次）；表缺失或查询失败 → None。"""
        try:
            rows = self.ds.query(
                'SELECT id, planned_qty, ratio_percent FROM %s '
                'WHERE contract_line_id = ?' % CONTRACT_SCHEDULE_TABLE,
                [contract_line_id])
        except Exception as exc:  # noqa: BLE001 - 表缺失 → fail-open
            logger.warning('[sales_contract_guard] 读取期次失败: %s', exc)
            return None
        planned = 0.0
        ratio = 0.0
        for row in rows:
            if exclude_id is not None and str(row.get('id')) == str(exclude_id):
                continue
            planned += _to_float(row.get('planned_qty'))
            ratio += _to_float(row.get('ratio_percent'))
        return {'planned': planned, 'ratio': ratio}

    def _ensure_previous_chain(self, previous_id: Any, current_id: Any) -> None:
        """C-R9：沿 previous_contract_id 回溯，命中 current_id 即成环。"""
        if _is_blank(previous_id) or _is_blank(current_id):
            return
        seen = set()
        cursor = previous_id
        for _ in range(PREVIOUS_CHAIN_LIMIT):
            key = str(cursor)
            if key == str(current_id):
                raise SalesContractGuardError(
                    '续签链成环：前序合同指向了当前合同自身或其后续合同',
                    field_name='previous_contract_id', rule='C-R9')
            if key in seen:
                return  # 存量脏数据已有环，不因本次写入阻断
            seen.add(key)
            cursor = self._load_contract_previous(cursor)
            if _is_blank(cursor):
                return

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _is_blank(line_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, order_id, contract_line_id, qty, uom_id, status, '
                'net_amount FROM %s WHERE id = ?' % ORDER_LINE_TABLE, [line_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → 由调用方兜底
            logger.warning('[sales_contract_guard] 读取订单行 %s 失败: %s',
                           line_id, exc)
            return None
        return rows[0] if rows else None

    def _consumed_qty(self, contract_line_id: Any) -> Optional[float]:
        """Σ 已释放量（平台唯一事实源：v_doc_flow_consumed_qty）。"""
        try:
            rows = self.ds.query(
                'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                [CONTRACT_LINE_OBJECT, str(contract_line_id),
                 POOL_SALES_CONTRACT])
        except Exception as exc:  # noqa: BLE001 - 视图缺失 → fail-open
            logger.warning('[sales_contract_guard] 读取已释放量 %s 失败: %s',
                           contract_line_id, exc)
            return None
        return sum(_to_float(row.get('consumed_qty')) for row in rows)

    def _edge_qty(self, contract_line_id: Any, line_id: Any) -> float:
        """当前订单行已写入的净边量（用于 G-1 排除自身）。"""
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
            logger.warning('[sales_contract_guard] 读取行边 %s 失败: %s',
                           line_id, exc)
            return 0.0
        return _to_float(rows[0].get('qty')) if rows else 0.0

    def _consumed_amount(self, contract_line_id: Any) -> Optional[float]:
        """Σ 已释放金额（v_doc_flow_consumed_amount）；视图缺失 → None。"""
        try:
            rows = self.ds.query(
                'SELECT consumed_amount FROM v_doc_flow_consumed_amount '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                [CONTRACT_LINE_OBJECT, str(contract_line_id),
                 POOL_SALES_CONTRACT])
        except Exception as exc:  # noqa: BLE001 - 视图缺失 → fail-open
            logger.warning('[sales_contract_guard] 读取已释放金额 %s 失败: %s',
                           contract_line_id, exc)
            return None
        return sum(_to_float(row.get('consumed_amount')) for row in rows)

    def _edge_amount(self, contract_line_id: Any, line_id: Any) -> float:
        """当前订单行已写入的净边金额（用于 G-11 排除自身）。"""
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
            logger.warning('[sales_contract_guard] 读取行边金额 %s 失败: %s',
                           line_id, exc)
            return 0.0
        return _to_float(rows[0].get('amount')) if rows else 0.0

    def _preview_net_amount(self, data: Dict[str, Any],
                            old_data: Optional[Dict[str, Any]] = None) -> float:
        """G-11 用：按金额内核预演订单行净额（Wave D2）。

        与落库同一纯函数（`SalesOrderAmountService.preview_line_values`），
        含币种精度舍入 / 含税价倒算 / 抬头分摊额；不再维护第二套估算公式。
        取不到行/抬头或税率缺失 → 0（视为未定价，不占额；G-14 已拦价值链路）。
        """
        line = dict(old_data or {})
        line.update(data or {})
        if _is_blank(line.get('unit_price')):
            return 0.0
        order_id = line.get('order_id')
        if _is_blank(order_id) and not _is_blank(line.get('id')):
            order_id = (self._load_order_line(line.get('id')) or {}).get('order_id')
        header = self._load_order_header(order_id)
        try:
            from decimal import Decimal
            from meta.services.sales_order_amount_service import (
                SalesOrderAmountService, compute_line_amounts,
            )
            if header:
                values = SalesOrderAmountService(self.ds).preview_line_values(
                    line, header)
            else:
                # 兜底（服务层单测 / 抬头尚未落库）：同一内核，默认 2 位精度
                adjustment = (_to_float(line.get('header_discount_amount'))
                              + _to_float(line.get('header_surcharge_amount')))
                values = compute_line_amounts(
                    qty=Decimal(str(line.get('qty') or 0)),
                    unit_price=Decimal(str(line.get('unit_price') or 0)),
                    net_adjustment=Decimal(str(adjustment)))
        except Exception as exc:  # noqa: BLE001 - 税率缺失等 → 跳过 G-11
            logger.warning('[sales_contract_guard] 预演行金额失败，跳过 G-11: %s', exc)
            return 0.0
        return _to_float(values.get('net_amount'))

    def _load_order_header(self, order_id: Any) -> Optional[Dict[str, Any]]:
        """G-11 预演所需的订单头最小字段集。"""
        if _is_blank(order_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, document_type_id, order_date, currency_id '
                'FROM %s WHERE id = ?' % ORDER_TABLE, [order_id])
        except Exception as exc:  # noqa: BLE001 - 查询失败 → fail-open
            logger.warning('[sales_contract_guard] 读取订单头 %s 失败: %s',
                           order_id, exc)
            return None
        return rows[0] if rows else None

    # ---------------- 行类 / 控制参数（fail-open） ----------------

    def _type_category(self, type_id: Any) -> Optional[str]:
        """type_definitions.line_category（类型缺失 → None，跳过行类校验）。"""
        if _is_blank(type_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT line_category FROM type_definitions WHERE id = ?',
                [type_id])
        except Exception as exc:  # noqa: BLE001 - 表缺失 / 查询失败 → fail-open
            logger.warning('[sales_contract_guard] 读取类型 %s 失败: %s',
                           type_id, exc)
            return None
        if not rows:
            return None
        return str(rows[0].get('line_category') or '') or None

    def _order_line_category(self, data: Dict[str, Any],
                             old_data: Optional[Dict[str, Any]] = None) -> Optional[str]:
        type_id = data.get('line_type_id')
        if _is_blank(type_id):
            type_id = (old_data or {}).get('line_type_id')
        return self._type_category(type_id)

    def _over_release_mode(self) -> str:
        """超量释放处置：block / warn（参数缺失 → warn，Spec OQ-4 默认放行）。"""
        value = None
        try:
            value = ControlParameterResolver(self.ds).resolve(
                PARAM_OVER_RELEASE_MODE, {})
        except Exception as exc:  # noqa: BLE001 - 参数表缺失 → 默认值
            logger.warning('[sales_contract_guard] 读取 %s 失败: %s',
                           PARAM_OVER_RELEASE_MODE, exc)
        mode = str(value or '').strip().lower()
        return mode if mode in (OVER_RELEASE_WARN, OVER_RELEASE_BLOCK) \
            else OVER_RELEASE_WARN

    def _approval_threshold(self) -> float:
        """激活免审金额阈值（参数缺失 → 0 = 全量必审）。"""
        try:
            value = ControlParameterResolver(self.ds).resolve(
                PARAM_APPROVAL_THRESHOLD, {})
        except Exception as exc:  # noqa: BLE001 - 参数表缺失 → 默认值
            logger.warning('[sales_contract_guard] 读取 %s 失败: %s',
                           PARAM_APPROVAL_THRESHOLD, exc)
            value = None
        return _to_float(value, 0.0)

    @staticmethod
    def _contract_amount(data: Dict[str, Any],
                         old_data: Optional[Dict[str, Any]] = None) -> float:
        """合同金额（未税优先，回落总额；两者皆空 → 0）。"""
        for source in (data, old_data or {}):
            for field in ('net_amount', 'gross_amount'):
                if not _is_blank(source.get(field)):
                    return _to_float(source.get(field))
        return 0.0