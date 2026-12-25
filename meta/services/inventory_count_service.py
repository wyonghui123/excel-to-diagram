# -*- coding: utf-8 -*-
"""库存盘点服务 —— INV-4 盘点单快照 / 实盘录入 / 差异过账。

依据:
  .trae/specs/excel-to-diagram/define-inventory-adjustment/spec.md
    FR-004 盘点单与账面快照 / FR-005 盘点差异计算与过账
    FR-006 容差与审批 / FR-007 盘点冻结（posting block）
    FR-008 单据生命周期 / §9.3.3 服务设计

口径:
  ① 快照只由 start 生成：按 org_id（+ 可选 location_id）抓取 qty_on_hand <> 0
     的余额行冻结 snapshot_qty；已生成的快照行不得删除（只能录入实盘数）。
  ② submit 固化 variance_qty = counted_qty - snapshot_qty，超容差判定由 BO
     inventory_count_line 的 constraint 规则（combine_mode=all：率键 + 绝对值键
     同时超限）执行；单据头容差作为实例值经 overrides 传入。超容差行
     variance_reason 必填，全部容差内且参数开启时直接 approved。
  ③ post 在单事务内生成一张 count_difference 调整单 → 调用
     InventoryPostingService 落账 → 回写盘点单 posted；差异为 0 禁止过账。
  ④ 盘点差异分录 source_doc_type='inventory_count'，source_line_id 指向盘点行，
     bypass_posting_block=True 豁免自身冻结；非可用桶与冻结批次显式放行。
  ⑤ cancel 仅解除冻结，不删除快照行；posted 盘点单不可取消。
"""

import json
import logging
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.core.line_items import LineItems
from meta.core import stocking_type_policy
from meta.core.rule_action_matrix import HOLD
from meta.core.rule_constraint_evaluator import evaluate_constraint_rule
from meta.core.rule_dispatcher import RELEASE, dispatch
from meta.core.rule_metrics import MetricSession
from meta.core.tenant_sql_guard import (
    tenant_condition,
    tenant_scoped_execute,
    tenant_scoped_query,
)
from meta.core.state_action import apply_state
from meta.services.audit_interceptor import AuditInterceptor
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.inventory_adjustment_service import (
    ADJ_LINE_TABLE, ADJ_TABLE, TYPE_COUNT_DIFFERENCE,
)
from meta.services.inventory_document_sequence import next_document_no
from meta.core.inventory_errors import InventoryError
from meta.services.inventory_guard_service import (
    INV_POSTING_DISABLED, InventoryGuardService,
)
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.rule_hold_service import RuleHoldService
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import now_str, today_str
from meta.core.tenant_context import current_tenant_id

logger = logging.getLogger(__name__)

CNT_TABLE = 'inventory_counts'
CNT_LINE_TABLE = 'inventory_count_lines'
BAL_TABLE = 'inventory_balances'
ITEM_TABLE = 'items'

COUNT_TYPE_PHYSICAL = 'physical'
COUNT_TYPE_CYCLE = 'cycle'
COUNT_TYPES = (COUNT_TYPE_PHYSICAL, COUNT_TYPE_CYCLE)

STATUS_DRAFT = 'draft'
STATUS_COUNTING = 'counting'
STATUS_SUBMITTED = 'submitted'
STATUS_APPROVED = 'approved'
STATUS_POSTED = 'posted'
STATUS_CANCELLED = 'cancelled'

PARAM_AUTO_APPROVE_IN_TOLERANCE = 'inventory_count_auto_approve_in_tolerance'
PARAM_DEFAULT_TOLERANCE_QTY_PCT = 'inventory_count_default_tolerance_qty_pct'
PARAM_TOLERANCE_QTY_ABS = 'inventory_count_tolerance_qty_abs'
PARAM_POSTING_BLOCK_DEFAULT = 'inventory_count_posting_block_default'

#: 容差判定的事实源（BO yaml）；服务只消费，不在代码里重写口径
CNT_LINE_OBJECT = 'inventory_count_line'
TOLERANCE_RULE_ID = 'inventory_count_line_tolerance'
METRIC_DEVIATION_RATE = 'deviation_rate'

#: 超容差行挂起代码（holds.code）；holds 是挂起状态的唯一事实源
HOLD_CODE_OVER_TOLERANCE = 'INV_COUNT_TOLERANCE_EXCEEDED'

INV_COUNT_NOT_FOUND = 'INV_COUNT_NOT_FOUND'
INV_COUNT_TYPE_INVALID = 'INV_COUNT_TYPE_INVALID'
INV_COUNT_STATE_INVALID = 'INV_COUNT_STATE_INVALID'
INV_COUNT_INCOMPLETE = 'INV_COUNT_INCOMPLETE'
INV_COUNT_REASON_REQUIRED = 'INV_COUNT_REASON_REQUIRED'
INV_COUNT_NO_DIFF = 'INV_COUNT_NO_DIFF'
INV_COUNT_LINE_INVALID = 'INV_COUNT_LINE_INVALID'
INV_COUNT_LINE_LOCKED = 'INV_COUNT_LINE_LOCKED'
INV_COUNT_HELD = 'INV_COUNT_HELD'
INV_DOC_POSTED_LOCKED = 'INV_DOC_POSTED_LOCKED'
INV_COUNT_NO_ADJUSTMENT = 'INV_COUNT_NO_ADJUSTMENT'
INV_COUNT_ALREADY_CORRECTED = 'INV_COUNT_ALREADY_CORRECTED'

_CNT_SEQ_PATTERN = 'CNT-{DATE:yyyymm}-{SEQ:6}'
_ADJ_SEQ_PATTERN = 'ADJ-{DATE:yyyymm}-{SEQ:6}'
_EPS = 1e-9


def _float(value: Any, default: float = 0.0) -> float:
    try:
        if _blank(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on', 'y')


def _user_name(user_info: Optional[Dict[str, Any]]) -> Optional[str]:
    if not user_info:
        return None
    return (user_info.get('display_name') or user_info.get('username')
            or user_info.get('name'))


def _tolerance_rule() -> Any:
    """取盘点行容差规则；BO yaml 是唯一事实源，缺失即配置错误（不代码兜底）。"""
    from meta.core.models import registry
    meta_object = registry.get(CNT_LINE_OBJECT)
    for rule in (getattr(meta_object, 'rules', None) or []):
        if getattr(rule, 'id', '') == TOLERANCE_RULE_ID:
            return rule
    raise RuntimeError(
        'BO %s 缺少规则 %s，容差判定无事实源' % (CNT_LINE_OBJECT, TOLERANCE_RULE_ID))


def _line_tolerance_rule(rule: Any, snapshot: float) -> Any:
    """快照为 0 的行裁掉 ``deviation_rate`` 键（公式除零）。

    此时 ``snapshot_qty × tolerance_qty_pct = 0``，原 max 口径只剩绝对值容差，
    只按 ``deviation_qty`` 判定与之等价。
    """
    if _float(snapshot) != 0:
        return rule
    keys = [key for key in (getattr(rule, 'keys', None) or [])
            if str(key.get('metric') or '') != METRIC_DEVIATION_RATE]
    return replace(rule, keys=keys)


class InventoryCountService:
    """盘点单动作服务：创建归一 / start / submit / approve / post / cancel + 行守卫。"""

    def __init__(self, data_source, guard: Optional[InventoryGuardService] = None,
                 posting: Optional[InventoryPostingService] = None):
        self.ds = data_source
        # [P4-R2] 行明细读写统一走 LineItems（表名/父键/序号来自 BO YAML）
        self.lines = LineItems(data_source, 'inventory_count')
        self.guard = guard or InventoryGuardService(data_source)
        self.posting = posting or InventoryPostingService(data_source,
                                                          guard=self.guard)
        self.params = ControlParameterResolver(data_source)
        self.holds = RuleHoldService(data_source)
        # 审计基建可选：测试替身无 audit_logs 表时跳过（不污染全局异步写入器）
        self._audit_ready = self._audit_available()
        self.audit = AuditInterceptor(data_source) if self._audit_ready else None

    def _audit_available(self) -> bool:
        try:
            return bool(self.ds.query(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='audit_logs' LIMIT 1"))
        except Exception:
            return False

    def _audit_hold(self, line_id: Any, old_data: Dict[str, Any],
                    new_data: Dict[str, Any],
                    user_info: Optional[Dict[str, Any]]) -> None:
        """挂起/释放留痕（FR-007）；审计失败不影响业务动作。"""
        if not self._audit_ready:
            return
        try:
            self.audit.log_update(CNT_LINE_OBJECT, int(line_id), old_data,
                                  new_data, user_name=_user_name(user_info))
        except Exception:
            logger.warning('[inventory-count] hold audit failed line=%s',
                           line_id, exc_info=True)

    # ------------------------------------------------------------------
    # 创建归一（守卫拦截器调用）
    # ------------------------------------------------------------------
    def prepare_create(self, payload: Dict[str, Any],
                       user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        count_type = data.get('count_type') or COUNT_TYPE_PHYSICAL
        if count_type not in COUNT_TYPES:
            raise InventoryError(INV_COUNT_TYPE_INVALID,
                                 '未知的盘点类型: %s' % count_type,
                                 {'count_type': count_type})
        data['count_type'] = count_type
        data['status'] = STATUS_DRAFT
        data['snapshot_at'] = None
        data['generated_adjustment_id'] = None

        if _blank(data.get('posting_block')):
            data['posting_block'] = (
                1 if self._param_bool(PARAM_POSTING_BLOCK_DEFAULT, False,
                                      data.get('org_id')) else 0)
        else:
            data['posting_block'] = 1 if _truthy(data.get('posting_block')) else 0

        tolerance = self.resolve_tolerance(
            data.get('org_id'), data.get('tolerance_qty_pct'),
            data.get('tolerance_qty_abs'))
        data['tolerance_qty_pct'] = tolerance['qty_pct']
        data['tolerance_qty_abs'] = tolerance['qty_abs']

        data['count_no'] = next_document_no(
            self.ds, 'CNT', today_str(), _CNT_SEQ_PATTERN)
        data['created_at'] = data.get('created_at') or now_str()
        data['updated_at'] = now_str()
        if _blank(data.get('created_by')):
            data['created_by'] = _user_name(user_info)
        return data

    def resolve_tolerance(self, org_id: Any, header_pct: Any = None,
                          header_abs: Any = None) -> Dict[str, Any]:
        """按「单据头 > 参数行 specificity_rank > def.default_value」解析容差（M6a-2）。

        单据头是实例层：创建时把解析结果写入抬头即成为快照，submit 只读抬头，
        不随参数配置后续变化。绝对值容差不在参数池（spec §11.2.1 M6a-2），
        抬头未填时取 0.0。``source`` 透出命中来源（header / value / default /
        missing），便于排查「这个容差值从哪来」。
        """
        if _blank(header_pct):
            info = self.params.explain(
                PARAM_DEFAULT_TOLERANCE_QTY_PCT, {'org_id': org_id})
            qty_pct = _float(info.get('value'), 0.0)
            pct_source = str((info.get('source') or {}).get('type') or 'missing')
        else:
            qty_pct = _float(header_pct)
            pct_source = 'header'
        if _blank(header_abs):
            qty_abs, abs_source = 0.0, 'instance_default'
        else:
            qty_abs, abs_source = _float(header_abs), 'header'
        return {
            'qty_pct': qty_pct,
            'qty_abs': qty_abs,
            'source': {'qty_pct': pct_source, 'qty_abs': abs_source},
        }

    # ------------------------------------------------------------------
    # 状态动作
    # ------------------------------------------------------------------
    def start(self, count_id: Any,
              user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        header = self._load_header(count_id)
        if header['status'] != STATUS_DRAFT:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅草稿盘点单可开始盘点，当前状态: %s' % header['status'],
                {'count_id': count_id, 'status': header['status']})

        sql = (
            'SELECT b.id, b.org_id, b.location_id, b.item_id, b.batch_id, '
            '       b.stock_status, b.qty_on_hand, i.base_uom '
            'FROM %s b LEFT JOIN %s i ON i.id = b.item_id '
            % (BAL_TABLE, ITEM_TABLE)
        )
        # P1-a ④：盘点范围按库位用途收窄；未指定用途时默认排除 transit。
        stocking_scope = stocking_type_policy.count_scope_clause(
            self.ds, header.get('stocking_type'), column='l.')
        if stocking_scope:
            sql += 'LEFT JOIN locations l ON l.id = b.location_id '
        sql += 'WHERE b.org_id = ? AND b.qty_on_hand <> 0 '
        params: List[Any] = [header['org_id']]
        if not _blank(header.get('location_id')):
            sql += 'AND b.location_id = ? '
            params.append(header['location_id'])
        if stocking_scope:
            sql += stocking_scope + ' '
        sql += ('ORDER BY b.location_id, b.item_id, b.batch_id, '
                'b.stock_status')
        balances = tenant_scoped_query(self.ds, sql, params)

        now = now_str()
        entries: List[Dict[str, Any]] = []
        for row in balances:
            uom_id = row.get('base_uom')
            if _blank(uom_id):
                raise InventoryError(
                    INV_COUNT_LINE_INVALID,
                    '物料 %s 未维护基本单位，无法生成盘点行'
                    % row.get('item_id'),
                    {'item_id': row.get('item_id')})
            batch_id = row.get('batch_id')
            if _blank(batch_id) or int(batch_id) == 0:
                batch_id = None
            entries.append({
                'item_id': row.get('item_id'),
                'location_id': row.get('location_id'),
                'batch_id': batch_id,
                'uom_id': uom_id,
                'stock_status': row.get('stock_status') or 'unrestricted',
                'snapshot_qty': _float(row.get('qty_on_hand')),
                'source_balance_id': row.get('id'),
                'created_at': now,
                'updated_at': now,
            })
        inserted = len(entries)
        with self.ds.transaction():
            # 快照行沿用既有口径：不写字段级审计（一次 start 可能生成上千行）
            self.lines.insert(header['id'], entries, audit=False)
            self._apply_transition('start', header, now=now,
                                   extra_sets={'snapshot_at': now})

        logger.info('[inventory-count] start id=%s no=%s lines=%s',
                    header['id'], header.get('count_no'), inserted)
        return {'count_id': header['id'], 'count_no': header.get('count_no'),
                'status': STATUS_COUNTING, 'lines': inserted}

    def submit(self, count_id: Any,
               user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        header = self._load_header(count_id)
        if header['status'] != STATUS_COUNTING:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅盘点中单据可提交，当前状态: %s' % header['status'],
                {'count_id': count_id, 'status': header['status']})
        lines = self.lines.load(count_id)
        if not lines:
            raise InventoryError(INV_COUNT_INCOMPLETE, '盘点单没有行，不能提交',
                                 {'count_id': count_id})

        missing = [int(line['line_no']) for line in lines
                   if line.get('counted_qty') is None]
        if missing:
            raise InventoryError(
                INV_COUNT_INCOMPLETE, '存在未录入实盘数量的盘点行',
                {'count_id': count_id, 'lines': missing})

        tol_pct = _float(header.get('tolerance_qty_pct'))
        tol_abs = _float(header.get('tolerance_qty_abs'))
        # 单据头容差是实例值：比例走参数 key（快照覆盖），绝对值不在参数池
        overrides = {PARAM_DEFAULT_TOLERANCE_QTY_PCT: tol_pct,
                     PARAM_TOLERANCE_QTY_ABS: tol_abs}
        dims = {'org_id': header.get('org_id')}
        rule = _tolerance_rule()
        over: List[int] = []
        no_reason: List[int] = []
        variances: Dict[Any, float] = {}
        decisions: Dict[Any, Any] = {}
        for line in lines:
            snapshot = _float(line.get('snapshot_qty'))
            counted = _float(line.get('counted_qty'))
            variance = counted - snapshot
            variances[line['id']] = variance
            metrics = MetricSession(
                CNT_LINE_OBJECT, line['id'],
                {'counted_qty': counted, 'snapshot_qty': snapshot})
            decision = evaluate_constraint_rule(
                _line_tolerance_rule(rule, snapshot), metrics=metrics,
                dims=dims, resolver=self.params, overrides=overrides)
            decisions[line['id']] = decision
            if decision.matched:
                over.append(int(line['line_no']))
                if _blank(line.get('variance_reason')):
                    no_reason.append(int(line['line_no']))

        if no_reason:
            raise InventoryError(
                INV_COUNT_REASON_REQUIRED, '超容差盘点行必须填写差异原因',
                {'count_id': count_id, 'lines': no_reason})

        auto_approve = self._param_bool(PARAM_AUTO_APPROVE_IN_TOLERANCE, True,
                                        header.get('org_id'))
        target = (STATUS_APPROVED if (auto_approve and not over)
                  else STATUS_SUBMITTED)
        now = now_str()
        operator = _user_name(user_info)
        approved_by = operator if target == STATUS_APPROVED else None
        approved_at = now if target == STATUS_APPROVED else None

        with self.ds.transaction():
            for line in lines:
                tenant_scoped_execute(
                    self.ds,
                    'UPDATE %s SET variance_qty = ?, updated_at = ? WHERE id = ?'
                    % CNT_LINE_TABLE,
                    [variances[line['id']], now, line['id']])
            # 可存不可过：处置动作统一交规则分发器（M7-3），本服务不再硬编码 hold
            applied: List[Any] = []
            released: List[Any] = []
            for line in lines:
                result = dispatch(decisions[line['id']], {
                    'data_source': self.ds, 'holds': self.holds,
                    'object_type': CNT_LINE_OBJECT, 'record_id': line['id'],
                    'rule_key': TOLERANCE_RULE_ID,
                    'code': HOLD_CODE_OVER_TOLERANCE,
                    'reason': str(line.get('variance_reason') or '').strip(),
                    'applied_by': operator,
                    'release_unmatched': True,
                })
                if any(item.get('action') == HOLD for item in result.applied):
                    applied.append(line['id'])
                elif any(item.get('action') == RELEASE for item in result.applied):
                    released.append(line['id'])
            # [P3-2b] 容差内直接转 approved，用独立动作 auto_approve 表达，
            # 避免与规则声明的 submit(counting→submitted) 静默分叉。
            action = 'submit' if target == STATUS_SUBMITTED else 'auto_approve'
            self._apply_transition(
                action, header, now=now,
                extra_sets={'approved_by': approved_by,
                            'approved_at': approved_at})

        reasons = {line['id']: str(line.get('variance_reason') or '').strip()
                   for line in lines}
        for line_id in applied:
            self._audit_hold(line_id, {'hold': False},
                             {'hold': True, 'rule_key': TOLERANCE_RULE_ID,
                              'code': HOLD_CODE_OVER_TOLERANCE,
                              'reason': reasons.get(line_id),
                              'applied_by': operator}, user_info)
        for line_id in released:
            self._audit_hold(line_id, {'hold': True, 'rule_key': TOLERANCE_RULE_ID},
                             {'hold': False, 'released_by': operator},
                             user_info)

        logger.info('[inventory-count] submit id=%s no=%s -> %s over=%s',
                    header['id'], header.get('count_no'), target, len(over))
        return {'count_id': header['id'], 'count_no': header.get('count_no'),
                'status': target, 'over_tolerance_lines': over,
                'in_tolerance': not over}

    def approve(self, count_id: Any,
                user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        header = self._load_header(count_id)
        if header['status'] != STATUS_SUBMITTED:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅已提交盘点单可审批，当前状态: %s' % header['status'],
                {'count_id': count_id, 'status': header['status']})
        now = now_str()
        operator = _user_name(user_info)
        released: List[Any] = []
        with self.ds.transaction():
            # 审批放行：释放本单全部 active holds（不限 rule_key），保证其他规则
            # 挂起不会在审批后永久悬挂；规则声明 release_action=inventory_count.approve，
            # 首版由本动作直接释放，通用 release_action 执行器仍延后
            for line in self.lines.load(count_id):
                if self.holds.release(CNT_LINE_OBJECT, line['id'],
                                      released_by=operator):
                    released.append(line['id'])
            self._apply_transition('approve', header, now=now,
                                   extra_sets={'approved_by': operator,
                                               'approved_at': now})
        for line_id in released:
            self._audit_hold(line_id, {'hold': True},
                             {'hold': False, 'released_by': operator,
                              'reason': 'inventory_count.approve'}, user_info)
        logger.info('[inventory-count] approve id=%s no=%s',
                    header['id'], header.get('count_no'))
        return {'count_id': header['id'], 'count_no': header.get('count_no'),
                'status': STATUS_APPROVED}

    def post(self, count_id: Any,
             user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        def load() -> Dict[str, Any]:
            return self._load_header(count_id)

        def precheck(header: Dict[str, Any]) -> Dict[str, Any]:
            if not self.guard.posting_enabled():
                raise InventoryError(INV_POSTING_DISABLED,
                                     '库存过账开关已关闭，禁止过账',
                                     {'count_id': count_id})

            lines = self.lines.load(count_id)
            missing = [int(line['line_no']) for line in lines
                       if line.get('counted_qty') is None]
            if missing:
                raise InventoryError(
                    INV_COUNT_INCOMPLETE, '存在未录入实盘数量的盘点行',
                    {'count_id': count_id, 'lines': missing})
            # 可存不可过：存在 active holds（任何规则）时禁止过账
            held = [int(line['line_no']) for line in lines
                    if self.holds.is_held(CNT_LINE_OBJECT, line['id'])]
            if held:
                raise InventoryError(
                    INV_COUNT_HELD, '存在挂起盘点行（超容差未放行），不能过账',
                    {'count_id': count_id, 'lines': held})

            diffs = []
            for line in lines:
                variance = (_float(line.get('counted_qty'))
                            - _float(line.get('snapshot_qty')))
                if abs(variance) <= _EPS:
                    continue
                diffs.append((line, variance))
            if not diffs:
                raise InventoryError(INV_COUNT_NO_DIFF, '盘点差异为 0，无需过账',
                                     {'count_id': count_id})

            serial_ready = self._serial_ready()
            if serial_ready:
                self._precheck_serials(header['id'])

            # [CAP-16 2026-11-29] 幂等键 = 盘点单 id（服务端派生、用户不可编辑）。
            # 串行重复过账仍由上方状态闸门拒绝（FR-007）；此处只兜住并发双过账：
            # 第二个请求命中已领取键 → 返回首次结果，不重复生成调整单。
            from meta.core.idempotency import build_key
            from meta.core.task_idempotency import (
                ensure_idempotency_table, idempotency_table_exists)
            idem_key = build_key('inventory_adjustment', header['id'])
            if not idempotency_table_exists(self.ds):
                ensure_idempotency_table(self.ds)

            return {
                'lines': lines, 'diffs': diffs,
                'count_no': header.get('count_no'),
                'serial_ready': serial_ready, 'idem_key': idem_key,
                'user_name': _user_name(user_info),
                'today': today_str(), 'now': now_str(),
            }

        def work(header: Dict[str, Any],
                 context: Dict[str, Any]) -> Dict[str, Any]:
            from meta.core.task_idempotency import run_idempotent

            lines = context['lines']
            diffs = context['diffs']
            count_no = context['count_no']
            serial_ready = context['serial_ready']
            idem_key = context['idem_key']
            user_name = context['user_name']
            today = context['today']
            now = context['now']

            def _post_once(_ds):
                with self.ds.transaction():
                    entries: List[Dict[str, Any]] = []
                    adjustment_no = next_document_no(self.ds, 'ADJ', today,
                                                     _ADJ_SEQ_PATTERN)
                    cursor = tenant_scoped_execute(
                        self.ds,
                        'INSERT INTO %s (adjustment_no, adjustment_type, status, '
                        'org_id, location_id, reason_code, reason_text, posting_date, '
                        'source_count_id, created_by, created_at, posted_by, posted_at, '
                        'updated_at) '
                        'VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)'
                        % ADJ_TABLE,
                        [adjustment_no, TYPE_COUNT_DIFFERENCE, STATUS_POSTED,
                         header['org_id'], header.get('location_id'),
                         '盘点单 %s 差异' % count_no, today, header['id'],
                         user_name, now, user_name, now, now])
                    adjustment_id = cursor.lastrowid

                    for line_no, (line, variance) in enumerate(diffs, start=1):
                        batch_id = line.get('batch_id')
                        if _blank(batch_id) or int(batch_id) == 0:
                            batch_id = None
                        stock_status = line.get('stock_status') or 'unrestricted'
                        qty = abs(variance)
                        if variance > 0:
                            from_status, to_status = None, stock_status
                            transaction_type, direction = 'COUNT_INCREASE', 'in'
                        else:
                            from_status, to_status = stock_status, None
                            transaction_type, direction = 'COUNT_DECREASE', 'out'
                        tenant_scoped_execute(
                            self.ds,
                            'INSERT INTO %s (adjustment_id, line_no, item_id, '
                            'location_id, batch_id, uom_id, qty, from_stock_status, '
                            'to_stock_status, source_count_line_id, remark, '
                            'created_at, updated_at) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)'
                            % ADJ_LINE_TABLE,
                            [adjustment_id, line_no, line['item_id'],
                             line.get('location_id'), batch_id, line['uom_id'], qty,
                             from_status, to_status, line['id'], now, now])
                        entries.append({
                            'transaction_date': today,
                            'org_id': header['org_id'],
                            'location_id': line.get('location_id'),
                            'item_id': line['item_id'],
                            'uom_id': line['uom_id'],
                            'qty': qty,
                            'batch_id': batch_id,
                            'stock_status': stock_status,
                            'direction': direction,
                            'transaction_type': transaction_type,
                            'source_line_id': str(line['id']),
                            'created_by': user_name,
                        })

                    result = self.posting.post_entries(
                        entries,
                        {
                            'source_doc_type': 'inventory_count',
                            'source_doc_id': header['id'],
                            'source_doc_no': count_no,
                            'source_event_key': 'count:%s' % count_no,
                            'transaction_date': today,
                            'created_by': user_name,
                        },
                        allow_non_unrestricted=True,
                        allow_blocked_batch=True,
                        bypass_posting_block=True)
                    if serial_ready:
                        self._register_serials(header['id'])
                    self._apply_transition(
                        'post', header, now=now,
                        extra_sets={'posted_at': now,
                                    'generated_adjustment_id': adjustment_id})
                    # R2 ③：差异过账后派生差异任务（origin_key 幂等，不回写盘点行）
                    variance_task_id = self._ensure_variance_task(
                        header, diffs, adjustment_no, user_name, now)
                return {'count_id': header['id'], 'count_no': count_no,
                        'status': STATUS_POSTED, 'adjustment_id': adjustment_id,
                        'adjustment_no': adjustment_no,
                        'variance_task_id': variance_task_id,
                        'created': result.get('created', 0)}

            return run_idempotent(self.ds, idem_key, _post_once)['result']

        def state_error(_message: str, current: str) -> InventoryError:
            return InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅已审批盘点单可过账，当前状态: %s' % current,
                {'count_id': count_id, 'status': current})

        outcome = DocumentLifecycleService(self.ds).run_confirmation(
            ConfirmationSpec(
                record_id=count_id,
                to_status=STATUS_POSTED,
                load=load,
                from_status=(STATUS_APPROVED,),
                precheck=precheck,
                work=work,
                action='post',
                error=state_error))
        payload = outcome.work
        logger.info(
            '[inventory-count] post id=%s no=%s adjustment=%s created=%s',
            outcome.row.get('id'), payload.get('count_no'),
            payload.get('adjustment_no'), payload.get('created'))
        return payload

    def _ensure_variance_task(self, header: Dict[str, Any],
                              diffs: List[Any], adjustment_no: str,
                              user_name: Any, now: str) -> str:
        """盘点差异任务（R2 ③）：按 ``origin_key`` 幂等，只做闭环不做账。

        差异凭证仍是差异调整单；任务承载原因复核 / 复盘 / 责任归属，
        不回写盘点行，也不得再生成调整单（spec-retail §12.7.6 A）。
        """
        from meta.core.child_task import ensure_task

        count_id = header['id']
        count_no = header.get('count_no')
        total_qty = round(sum(variance for _line, variance in diffs), 6)

        def factory() -> Dict[str, Any]:
            inputs = {
                'count_id': count_id,
                'count_no': count_no,
                'location_id': header.get('location_id'),
                'variance_line_count': len(diffs),
                'variance_qty': total_qty,
                'adjustment_no': adjustment_no,
            }
            return {
                'title': '盘点差异处理：盘点单 %s' % count_no,
                'description': (
                    '盘点差异 %d 行、合计数量 %s，差异已由调整单 %s 过账；'
                    '请复核差异原因 / 复盘 / 责任归属，不回写盘点行'
                    % (len(diffs), total_qty, adjustment_no)),
                'type': 'story',
                'status': 'pending',
                'priority': 'P1',
                'executor_type': 'human',
                'assign_policy': 'claim',
                'inputs': json.dumps(inputs, ensure_ascii=False),
                'doc_ref': str(count_id),
                'doc_ref_type': 'inventory_count',
                'doc_ref_id': str(count_id),
                'created_by': user_name,
                'created_at': now,
                'tenant_id': current_tenant_id(),
            }

        task_id, _created = ensure_task(
            self.ds, key={'origin_key': 'inventory_count:%s' % count_id},
            factory=factory)
        return task_id

    def correct(self, count_id: Any, reason: str,
                user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """R-VI-60：已过账盘点的定向更正（反向调整单 + 差异回写链）。

        口径（spec §25.11.3）：
          · `inventory_count` 保持 posted 且不可逆（不声明 reversal）；
          · 更正 = 对 post 时生成的「盘点差异调整单」发起红冲，红字镜像行
            复制 `source_count_line_id` ⇒ 差异回写链闭合；
          · 原调整单已 reversed 时拒绝重复更正。
        """
        reason = str(reason or '').strip()
        if not reason:
            raise InventoryError(INV_COUNT_REASON_REQUIRED,
                                 '盘点更正必须填写更正原因',
                                 {'count_id': count_id})
        header = self._load_header(count_id)
        if header['status'] != STATUS_POSTED:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅已过账盘点单可发起更正，当前状态: %s' % header['status'],
                {'count_id': count_id, 'status': header['status']})
        adjustment_id = header.get('generated_adjustment_id')
        if _blank(adjustment_id):
            raise InventoryError(INV_COUNT_NO_ADJUSTMENT,
                                 '盘点单未关联差异调整单，无法更正',
                                 {'count_id': count_id})

        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, adjustment_no, status FROM inventory_adjustments '
            'WHERE id = ?', [adjustment_id])
        if not rows:
            raise InventoryError(INV_COUNT_NO_ADJUSTMENT,
                                 '盘点差异调整单 %s 不存在' % adjustment_id,
                                 {'count_id': count_id,
                                  'adjustment_id': adjustment_id})
        adjustment = rows[0]
        if adjustment['status'] == 'reversed':
            raise InventoryError(
                INV_COUNT_ALREADY_CORRECTED,
                '盘点差异调整单 %s 已红冲，禁止重复更正'
                % adjustment.get('adjustment_no'),
                {'count_id': count_id, 'adjustment_id': adjustment_id})
        if adjustment['status'] != 'posted':
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅已过账差异调整单可更正，当前状态: %s' % adjustment['status'],
                {'count_id': count_id, 'adjustment_id': adjustment_id,
                 'status': adjustment['status']})

        from meta.services.inventory_adjustment_service import (
            InventoryAdjustmentService,
        )
        adjustment_service = InventoryAdjustmentService(self.ds, guard=self.guard)
        result = adjustment_service.reverse(adjustment_id, user_info=user_info,
                                            reason=reason)

        logger.info('[inventory-count] correct id=%s no=%s adjustment=%s '
                    '-> reversal=%s', header['id'], header.get('count_no'),
                    adjustment_id, result.get('reversal_adjustment_id'))
        return {
            'count_id': header['id'],
            'count_no': header.get('count_no'),
            'status': STATUS_POSTED,
            'adjustment_id': adjustment_id,
            'adjustment_no': adjustment.get('adjustment_no'),
            'reversal_adjustment_id': result.get('reversal_adjustment_id'),
            'reversal_adjustment_no': result.get('reversal_adjustment_no'),
            'reversal_status': result.get('status'),
            'created': int(result.get('created') or 0),
            'correction_reason': reason,
        }

    def cancel(self, count_id: Any,
               user_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        header = self._load_header(count_id)
        if header['status'] == STATUS_POSTED:
            raise InventoryError(
                INV_DOC_POSTED_LOCKED, '已过账盘点单不可取消',
                {'count_id': count_id, 'status': header['status']})
        if header['status'] not in (STATUS_DRAFT, STATUS_COUNTING,
                                    STATUS_SUBMITTED, STATUS_APPROVED):
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '当前状态不可取消: %s' % header['status'],
                {'count_id': count_id, 'status': header['status']})
        cancelled_by = _user_name(user_info)
        released: List[Any] = []
        with self.ds.transaction():
            if self._serial_ready():
                # 租户谓词：旧库/最小测试库无 tenant_id 列时为空，保持原行为
                tenant_sql, tenant_params = tenant_condition(
                    'document_serial_links', self.ds)
                delete_sql = ('DELETE FROM document_serial_links '
                              "WHERE doc_type = 'inventory_count' AND doc_id = ?")
                delete_params = [header['id']]
                if tenant_sql:
                    delete_sql += ' AND ' + tenant_sql
                    delete_params.extend(tenant_params)
                self.ds.execute(delete_sql, delete_params)
            # 取消后挂起失去意义：释放本单全部 active holds（不删行，保留历史）
            for line in self.lines.load(count_id):
                if self.holds.release(CNT_LINE_OBJECT, line['id'],
                                      released_by=cancelled_by):
                    released.append(line['id'])
            self._apply_transition('cancel', header,
                                   now=now_str())
        for line_id in released:
            self._audit_hold(line_id, {'hold': True},
                             {'hold': False, 'released_by': cancelled_by,
                              'reason': 'inventory_count.cancel'}, user_info)
        logger.info('[inventory-count] cancel id=%s no=%s',
                    header['id'], header.get('count_no'))
        return {'count_id': header['id'], 'count_no': header.get('count_no'),
                'status': STATUS_CANCELLED}

    # ------------------------------------------------------------------
    # 守卫拦截器辅助
    # ------------------------------------------------------------------
    def assert_deletable(self, count_id: Any) -> Dict[str, Any]:
        header = self._load_header(count_id)
        if header['status'] != STATUS_DRAFT:
            code = (INV_DOC_POSTED_LOCKED if header['status'] == STATUS_POSTED
                    else INV_COUNT_STATE_INVALID)
            raise InventoryError(
                code, '仅草稿盘点单可删除，当前状态: %s' % header['status'],
                {'count_id': count_id, 'status': header['status']})
        return header

    def prepare_line_create(self, parent_id: Any, payload: Dict[str, Any],
                            user_info: Optional[Dict[str, Any]] = None
                            ) -> Dict[str, Any]:
        header = self._load_header(parent_id)
        if header['status'] != STATUS_COUNTING:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅盘点中单据可新增行，当前状态: %s' % header['status'],
                {'count_id': parent_id, 'status': header['status']})
        data = dict(payload or {})
        if _blank(data.get('item_id')):
            raise InventoryError(INV_COUNT_LINE_INVALID, '盘点行缺少物料',
                                 {'count_id': parent_id})
        counted = data.get('counted_qty')
        if counted is not None and not _blank(counted) and _float(counted) < 0:
            raise InventoryError(
                INV_COUNT_LINE_INVALID, '实盘数量不能为负',
                {'counted_qty': counted})

        data['count_id'] = header['id']
        data['snapshot_qty'] = 0
        data['source_balance_id'] = None
        data['variance_qty'] = None
        if _blank(data.get('line_no')):
            data['line_no'] = self.lines.next_sequence(header['id'])
        data['stock_status'] = data.get('stock_status') or 'unrestricted'
        if _blank(data.get('location_id')):
            data['location_id'] = header.get('location_id')
        if _blank(data.get('location_id')):
            raise InventoryError(
                INV_COUNT_LINE_INVALID, '新增盘点行必须指定库位',
                {'count_id': parent_id})
        if _blank(data.get('uom_id')):
            data['uom_id'] = self._item_base_uom(data.get('item_id'))
        data['created_at'] = data.get('created_at') or now_str()
        data['updated_at'] = now_str()
        return data

    def prepare_line_update(self, parent_id: Any, line_id: Any,
                            payload: Dict[str, Any],
                            user_info: Optional[Dict[str, Any]] = None
                            ) -> Dict[str, Any]:
        header = self._load_header(parent_id)
        if header['status'] != STATUS_COUNTING:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅盘点中单据可编辑行，当前状态: %s' % header['status'],
                {'count_id': parent_id, 'status': header['status']})
        line = self.lines.load_one(line_id, parent_id)
        if not line:
            raise InventoryError(
                INV_COUNT_LINE_INVALID, '盘点行 %s 不属于盘点单 %s'
                % (line_id, parent_id),
                {'count_id': parent_id, 'line_id': line_id})

        source = dict(payload or {})
        data: Dict[str, Any] = {'count_id': header['id']}
        if 'counted_qty' in source:
            counted = source.get('counted_qty')
            if counted is not None and not _blank(counted) and _float(counted) < 0:
                raise InventoryError(
                    INV_COUNT_LINE_INVALID, '实盘数量不能为负',
                    {'line_id': line_id, 'counted_qty': counted})
            data['counted_qty'] = counted
        if 'variance_reason' in source:
            data['variance_reason'] = source.get('variance_reason')
        if 'remark' in source:
            data['remark'] = source.get('remark')
        data['updated_at'] = now_str()
        return data

    def assert_line_deletable(self, parent_id: Any,
                              line_id: Any) -> Dict[str, Any]:
        header = self._load_header(parent_id)
        if header['status'] != STATUS_COUNTING:
            raise InventoryError(
                INV_COUNT_STATE_INVALID,
                '仅盘点中单据可删除行，当前状态: %s' % header['status'],
                {'count_id': parent_id, 'status': header['status']})
        line = self.lines.load_one(line_id, parent_id)
        if not line:
            raise InventoryError(
                INV_COUNT_LINE_INVALID, '盘点行 %s 不存在' % line_id,
                {'count_id': parent_id, 'line_id': line_id})
        if not _blank(line.get('source_balance_id')):
            raise InventoryError(
                INV_COUNT_LINE_LOCKED, '快照行由 start 生成，不可删除',
                {'count_id': parent_id, 'line_id': line_id})
        return line

    # ------------------------------------------------------------------
    # 挂起查询 / 删除级联
    # ------------------------------------------------------------------
    def list_holds(self, count_id: Any) -> List[Dict[str, Any]]:
        """本单各行 active holds（仅含有挂起的行，按 line_no 排序）。

        供查询接口 / 前端挂起提示使用；状态始终由 holds 派生，不读冗余列。
        """
        result: List[Dict[str, Any]] = []
        for line in self.lines.load(count_id):
            holds = self.holds.active_holds(CNT_LINE_OBJECT, line['id'])
            if holds:
                result.append({'line_id': line['id'],
                               'line_no': line.get('line_no'),
                               'holds': holds})
        return result

    def release_holds_for_count(self, count_id: Any,
                                user_info: Optional[Dict[str, Any]] = None
                                ) -> int:
        """删除抬头前释放本单全部行的 active holds（不删行）。

        与删除同事务执行：删除失败回滚时释放动作一并回滚，不会误放行。
        """
        released_by = _user_name(user_info)
        return sum(1 for line in self.lines.load(count_id)
                   if self.holds.release(CNT_LINE_OBJECT, line['id'],
                                         released_by=released_by))

    def release_holds_for_line(self, line_id: Any,
                               user_info: Optional[Dict[str, Any]] = None
                               ) -> int:
        """删除行前释放该行的 active holds（不删行，与删除同事务）。"""
        return self.holds.release(CNT_LINE_OBJECT, line_id,
                                  released_by=_user_name(user_info))

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _apply_transition(self, action: str, header: Dict[str, Any], *,
                          now: Any,
                          extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P4-0] 盘点单状态写入统一走 apply_state（读状态 → guard → CAS）。

        `updated_at` 沿用调用方 `now`；冲突映射既有 INV_COUNT_STATE_INVALID。
        """
        changes = {'updated_at': now}
        changes.update(extra_sets or {})
        apply_state(
            self.ds, 'inventory_count', CNT_TABLE, action, header.get('id'),
            extra_fields=changes, updated_at_column=None,
            error_factory=lambda error: InventoryError(
                INV_COUNT_STATE_INVALID, '盘点单状态已被并发修改，请刷新后重试',
                {'count_id': header.get('id')}))

    def _load_header(self, count_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % CNT_TABLE,
            [count_id])
        if not rows:
            raise InventoryError(INV_COUNT_NOT_FOUND,
                                 '库存盘点单 %s 不存在' % count_id,
                                 {'count_id': count_id})
        return rows[0]

    def _serial_ready(self) -> bool:
        from meta.services.serial_number_service import serial_schema_ready
        return serial_schema_ready(self.ds)

    def _precheck_serials(self, count_id: Any) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService)
        try:
            SerialNumberService(self.ds).precheck_count(count_id)
        except SerialNumberError as error:
            raise InventoryError(
                error.rule or 'SERIAL_COUNT_SERIAL_REQUIRED', str(error),
                {'field_name': error.field_name or 'serial_no'})

    def _register_serials(self, count_id: Any) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService)
        try:
            SerialNumberService(self.ds).register_count(count_id)
        except SerialNumberError as error:
            raise InventoryError(
                error.rule or 'SERIAL_COUNT_REGISTER_FAILED', str(error),
                {'field_name': error.field_name or 'serial_no'})

    def _item_base_uom(self, item_id: Any) -> Any:
        rows = tenant_scoped_query(
            self.ds, 'SELECT base_uom FROM %s WHERE id = ?' % ITEM_TABLE,
            [item_id])
        if not rows or _blank(rows[0].get('base_uom')):
            raise InventoryError(INV_COUNT_LINE_INVALID,
                                 '物料 %s 不存在或未维护基本单位' % item_id,
                                 {'item_id': item_id})
        return rows[0].get('base_uom')

    def _param_bool(self, code: str, default: bool, org_id: Any) -> bool:
        value = self.params.resolve(code, {'org_id': org_id})
        if value is None:
            return default
        return bool(value)

    def _param_float(self, code: str, default: float, org_id: Any) -> float:
        value = self.params.resolve(code, {'org_id': org_id})
        if value is None:
            return default
        return _float(value, default)
