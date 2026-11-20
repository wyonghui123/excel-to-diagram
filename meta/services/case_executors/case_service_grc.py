# -*- coding: utf-8 -*-
"""[K9b 2026-11-20] 服务案例与 GRC 案例领域动作执行器。

依据: docs/specs/spec-platform-case-2026-11-19/spec-k9-service-case-draft.md §5 / §13.2
分层纪律:
- 只登记 CUSTOMER_COMPLAINT / AUDIT_FINDING / CONTROL_DEFICIENCY 的领域动作；
  accept / credit_only 沿用内置通配执行器。
- 执行器不改 cases / case_lines / case_actions 状态，状态由 `CaseService` 独占。
- 所有写库走 `ctx.data_source`，**不得** commit（与 `execute_action` 同一事务）。
- 单号确定性生成（`RP-{case_id}-{line_no}`、`REP-{case_no}-{line_no}`），
  重复执行复用既有单据；事务内不调用 `NumberSequenceEngine`。
- `action_group` 必须落在 `case_actions.action_group` CHECK 内：
  纠正类用 `corrective` / `preventive`（不是草案表格里的 `correction` 字样）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Mapping, Optional

from meta.core.case_kernel.executors import (
    CaseActionContext,
    CaseActionDef,
    CaseExecutionError,
    CaseExecutionResult,
    get_case_action_def,
    register_case_executor,
)
from meta.services.rule_hold_service import RuleHoldService

CASE_TYPE_COMPLAINT = 'CUSTOMER_COMPLAINT'
CASE_TYPE_AUDIT = 'AUDIT_FINDING'
CASE_TYPE_CONTROL = 'CONTROL_DEFICIENCY'

CASE_TYPE_CODES = (CASE_TYPE_COMPLAINT, CASE_TYPE_AUDIT, CASE_TYPE_CONTROL)

#: hold 规则键（与 case_hold_bridge 释放口径一致）
HOLD_RECALL = 'case_recall_hold'
HOLD_QUARANTINE = 'case_quarantine_hold'
HOLD_OBJECT_TYPE = 'case_line'

SOURCE_DELIVERY = 'delivery'

CASE_SOURCE_INVALID = 'CASE_SOURCE_INVALID'
CASE_QTY_INVALID = 'CASE_QTY_INVALID'
CASE_QTY_EXCEEDED = 'CASE_QTY_EXCEEDED'
CASE_CORRECTION_REMARK_REQUIRED = 'CASE_CORRECTION_REMARK_REQUIRED'
CASE_LIABILITY_INVALID = 'CASE_LIABILITY_INVALID'
CASE_HOLD_CONFLICT = 'CASE_HOLD_CONFLICT'

SIDE_EFFECT_DELIVERY_CREATED = 'delivery_created'
SIDE_EFFECT_SERVICE_REQUEST_CREATED = 'service_request_created'
SIDE_EFFECT_HOLD_APPLIED = 'hold_applied'


def _now() -> str:
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def _first_row(data_source: Any, sql: str, params: list) -> Optional[Dict[str, Any]]:
    rows = data_source.query(sql, params)
    return rows[0] if rows else None


def _tenant_id(ctx: CaseActionContext) -> int:
    return int((ctx.case or {}).get('tenant_id') or 1)


def _require_line(ctx: CaseActionContext) -> Mapping[str, Any]:
    line = ctx.line
    if not line:
        raise CaseExecutionError(
            CASE_SOURCE_INVALID, '动作 {0} 必须指定 case_line_id'.format(
                (ctx.action or {}).get('action_code')))
    return line


def _open_qty(line: Mapping[str, Any]) -> float:
    return float(line.get('qty_affected') or 0) - float(
        line.get('qty_dispositioned') or 0)


def _case_org(ctx: CaseActionContext) -> int:
    return int((ctx.case or {}).get('org_id') or 1)


def _source_delivery(ctx: CaseActionContext) -> Optional[Dict[str, Any]]:
    case = ctx.case or {}
    if str(case.get('source_object_type') or '') != SOURCE_DELIVERY:
        return None
    source_id = case.get('source_object_id')
    if source_id in (None, ''):
        return None
    return _first_row(
        ctx.data_source,
        'SELECT * FROM deliveries WHERE id = ? AND tenant_id = ?',
        [source_id, _tenant_id(ctx)])


def _ensure_link(ctx: CaseActionContext, relation: str, object_type: str,
                 object_id: str) -> None:
    ctx.data_source.execute(
        'INSERT OR IGNORE INTO case_links '
        '(tenant_id, case_id, relation, object_type, object_id, remark, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [_tenant_id(ctx), (ctx.case or {}).get('id'), relation, object_type,
         str(object_id), 'case_action:{0}'.format((ctx.action or {}).get('id')),
         _now()])


class _ReplaceExecutor:
    """补发：按 `RP-{case_id}-{line_no}` 建一张 draft 交付单（幂等复用）。"""

    action_code = 'replace'

    def validate(self, ctx: CaseActionContext) -> None:
        line = _require_line(ctx)
        if line.get('item_id') in (None, ''):
            raise CaseExecutionError(
                CASE_SOURCE_INVALID, '补发要求 case_line.item_id 非空')
        qty = (ctx.action or {}).get('qty')
        if qty is None or float(qty) <= 0:
            raise CaseExecutionError(
                CASE_QTY_INVALID, '补发数量必须 > 0，实际 {0!r}'.format(qty))
        if float(qty) > _open_qty(line) + 1e-9:
            raise CaseExecutionError(
                CASE_QTY_EXCEEDED,
                '补发数量 {0} 超过未处置量 {1}'.format(qty, _open_qty(line)))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        case = ctx.case or {}
        action = ctx.action or {}
        line = _require_line(ctx)
        data_source = ctx.data_source
        tenant_id = _tenant_id(ctx)
        delivery_no = 'RP-{0}-{1}'.format(case.get('id'), line.get('line_no'))

        existing = _first_row(
            data_source,
            'SELECT id FROM deliveries WHERE delivery_no = ? AND tenant_id = ?',
            [delivery_no, tenant_id])
        if existing:
            delivery_id = int(existing.get('id'))
        else:
            source = _source_delivery(ctx)
            now = _now()
            delivery_id = int(data_source.insert('deliveries', {
                'tenant_id': tenant_id,
                'delivery_no': delivery_no,
                'doc_type': (source or {}).get('doc_type') or 'sales_delivery',
                'direction': (source or {}).get('direction') or 'outbound',
                'status': 'draft',
                'source': 'case',
                'source_doc_type': 'case',
                'source_doc_id': case.get('id'),
                'source_doc_no': case.get('case_no'),
                'reason_code': action.get('reason_code') or case.get('reason_code'),
                'org_id': case.get('org_id'),
                'remark': 'case_action:{0} replace'.format(action.get('id')),
                'created_at': now,
                'updated_at': now,
            }))
            data_source.insert('delivery_lines', {
                'tenant_id': tenant_id,
                'delivery_id': delivery_id,
                'line_no': 1,
                'source_line_id': line.get('id'),
                'item_id': line.get('item_id'),
                'uom_id': line.get('uom_id'),
                'planned_qty': float(action.get('qty') or 0),
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'status': 'draft',
                'remark': 'case_line:{0}'.format(line.get('id')),
                'created_at': now,
                'updated_at': now,
            })
        return CaseExecutionResult(
            external_ref=delivery_no,
            result={'delivery_id': delivery_id, 'delivery_no': delivery_no},
            side_effects=(SIDE_EFFECT_DELIVERY_CREATED,),
        )


class _RepairExecutor:
    """维修：按 `REP-{case_no}-{line_no}` 建维修服务请求（draft，不过账）。"""

    action_code = 'repair'

    def validate(self, ctx: CaseActionContext) -> None:
        line = _require_line(ctx)
        if not line.get('serial_no') and not str(line.get('remark') or '').strip():
            raise CaseExecutionError(
                CASE_SOURCE_INVALID, '无序列号时维修必须填写行备注（判定维修对象）')

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        case = ctx.case or {}
        line = _require_line(ctx)
        data_source = ctx.data_source
        tenant_id = _tenant_id(ctx)
        request_no = 'REP-{0}-{1}'.format(case.get('case_no'), line.get('line_no'))
        org_id = _case_org(ctx)

        existing = _first_row(
            data_source,
            'SELECT id FROM service_requests WHERE tenant_id = ? AND request_no = ?',
            [tenant_id, request_no])
        if existing:
            request_id = int(existing.get('id'))
        else:
            now = _now()
            request_id = int(data_source.insert('service_requests', {
                'tenant_id': tenant_id,
                'request_no': request_no,
                'title': '维修服务请求 {0}'.format(case.get('case_no')),
                'status': 'draft',
                'priority': 'high' if case.get('severity') == 'critical' else 'medium',
                'requester_org_id': org_id,
                'provider_org_id': org_id,
                'description': case.get('title'),
                'created_at': now,
                'updated_at': now,
            }))
            data_source.insert('service_request_lines', {
                'tenant_id': tenant_id,
                'request_id': request_id,
                'line_no': '1',
                'line_type': 'service',
                'item_id': line.get('item_id'),
                'description': line.get('remark') or case.get('title'),
                'qty': (ctx.action or {}).get('qty') or line.get('qty_affected'),
                'uom_id': line.get('uom_id'),
                'status': 'open',
                'created_at': now,
                'updated_at': now,
            })
        return CaseExecutionResult(
            external_ref=request_no,
            result={'service_request_id': request_id, 'request_no': request_no},
            side_effects=(SIDE_EFFECT_SERVICE_REQUEST_CREATED,),
        )


class _HoldExecutorBase:
    """召回 / 隔离：对 case_line 施加 hold，并留一条 case_links 证据。"""

    action_code = ''
    rule_key = ''
    relation = 'other'
    link_object_type = ''

    def validate(self, ctx: CaseActionContext) -> None:
        line = ctx.line
        if not line:
            raise CaseExecutionError(
                CASE_HOLD_CONFLICT,
                '{0} 必须指定 case_line_id（hold 挂在行级）'.format(self.action_code))
        if not (line.get('lot_no') or line.get('item_id')):
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '{0} 要求 case_line 至少有批号或物料'.format(self.action_code))
        case = ctx.case or {}
        if not (case.get('liability_party_type')
                or (ctx.action or {}).get('liability_party_type')):
            raise CaseExecutionError(
                CASE_LIABILITY_INVALID,
                '{0} 要求案件或动作填写责任方'.format(self.action_code))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        case = ctx.case or {}
        line = _require_line(ctx)
        hold_id = '{0}:{1}'.format(case.get('id'), line.get('id'))
        applied = RuleHoldService(ctx.data_source).apply(
            HOLD_OBJECT_TYPE,
            line.get('id'),
            self.rule_key,
            code=case.get('case_no'),
            reason='{0} via case {1}'.format(self.action_code, case.get('case_no')),
            applied_by=ctx.actor or None,
        )
        _ensure_link(ctx, self.relation, self.link_object_type, hold_id)
        return CaseExecutionResult(
            external_ref=hold_id,
            result={'rule_key': self.rule_key, 'case_line_id': line.get('id'),
                    'hold_applied': bool(applied)},
            side_effects=(SIDE_EFFECT_HOLD_APPLIED,) if applied else (),
        )


class _RecallExecutor(_HoldExecutorBase):
    action_code = 'recall'
    rule_key = HOLD_RECALL
    relation = 'claim'
    link_object_type = 'recall'


class _QuarantineExecutor(_HoldExecutorBase):
    action_code = 'quarantine'
    rule_key = HOLD_QUARANTINE
    relation = 'other'
    link_object_type = 'quarantine'


class _CorrectionExecutorBase:
    """纠正 / 预防 / 补偿性控制：无外部单据，只要求留痕（remark）。"""

    action_code = ''
    result_kind = ''

    def validate(self, ctx: CaseActionContext) -> None:
        if not str((ctx.action or {}).get('remark') or '').strip():
            raise CaseExecutionError(
                CASE_CORRECTION_REMARK_REQUIRED,
                '动作 {0} 必须填写 remark（措施内容）'.format(self.action_code))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        action = ctx.action or {}
        return CaseExecutionResult(
            external_ref='',
            result={'kind': self.result_kind, 'action_id': action.get('id')},
            side_effects=(),
        )


class _CorrectiveActionExecutor(_CorrectionExecutorBase):
    action_code = 'corrective_action'
    result_kind = 'correction'


class _PreventiveActionExecutor(_CorrectionExecutorBase):
    action_code = 'preventive_action'
    result_kind = 'prevention'


class _CompensatingControlExecutor(_CorrectionExecutorBase):
    action_code = 'compensating_control'
    result_kind = 'compensating_control'


class _RiskAcceptExecutor:
    """风险接受：无外部单据；责任方必须为空（GRC liability_mode='none'）。"""

    action_code = 'risk_accept'

    def validate(self, ctx: CaseActionContext) -> None:
        case = ctx.case or {}
        cfg = ctx.case_type
        liability_mode = getattr(cfg, 'liability_mode', None) or 'none'
        if liability_mode != 'none':
            raise CaseExecutionError(
                CASE_LIABILITY_INVALID,
                '风险接受仅适用于 liability_mode=none 的类型（当前 {0}）'.format(
                    liability_mode))
        if case.get('liability_party_type'):
            raise CaseExecutionError(
                CASE_LIABILITY_INVALID,
                '风险接受案件不得填写责任方（liability_party_type={0!r}）'.format(
                    case.get('liability_party_type')))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        action = ctx.action or {}
        return CaseExecutionResult(
            external_ref='',
            result={'kind': 'risk_accept',
                    'approved_by': action.get('decided_by') or ''},
            side_effects=(),
        )


#: 每个类型的动作集合（顺序 = 注册顺序；同名动作按类型分别登记）
TYPE_ACTIONS: Dict[str, tuple] = {
    CASE_TYPE_COMPLAINT: (
        (CaseActionDef('replace', '补发', 'disposition', 'required',
                       'CUSTOMER_COMPLAINT:replace'), _ReplaceExecutor()),
        (CaseActionDef('repair', '维修', 'disposition', 'optional',
                       'CUSTOMER_COMPLAINT:repair'), _RepairExecutor()),
        (CaseActionDef('recall', '召回', 'disposition', 'none',
                       'CUSTOMER_COMPLAINT:recall'), _RecallExecutor()),
        (CaseActionDef('quarantine', '隔离', 'containment', 'none',
                       'CUSTOMER_COMPLAINT:quarantine'), _QuarantineExecutor()),
        (CaseActionDef('corrective_action', '纠正措施', 'corrective', 'none',
                       'CUSTOMER_COMPLAINT:corrective_action'),
         _CorrectiveActionExecutor()),
        (CaseActionDef('preventive_action', '预防措施', 'preventive', 'none',
                       'CUSTOMER_COMPLAINT:preventive_action'),
         _PreventiveActionExecutor()),
    ),
    CASE_TYPE_AUDIT: (
        (CaseActionDef('corrective_action', '纠正措施', 'corrective', 'none',
                       'AUDIT_FINDING:corrective_action'),
         _CorrectiveActionExecutor()),
        (CaseActionDef('preventive_action', '预防措施', 'preventive', 'none',
                       'AUDIT_FINDING:preventive_action'),
         _PreventiveActionExecutor()),
        (CaseActionDef('risk_accept', '风险接受', 'disposition', 'none',
                       'AUDIT_FINDING:risk_accept'), _RiskAcceptExecutor()),
    ),
    CASE_TYPE_CONTROL: (
        (CaseActionDef('corrective_action', '纠正措施', 'corrective', 'none',
                       'CONTROL_DEFICIENCY:corrective_action'),
         _CorrectiveActionExecutor()),
        (CaseActionDef('preventive_action', '预防措施', 'preventive', 'none',
                       'CONTROL_DEFICIENCY:preventive_action'),
         _PreventiveActionExecutor()),
        (CaseActionDef('compensating_control', '补偿性控制', 'corrective', 'none',
                       'CONTROL_DEFICIENCY:compensating_control'),
         _CompensatingControlExecutor()),
        (CaseActionDef('risk_accept', '风险接受', 'disposition', 'none',
                       'CONTROL_DEFICIENCY:risk_accept'), _RiskAcceptExecutor()),
    ),
}


def register_case_service_grc_executors() -> None:
    """幂等登记 3 个类型的领域动作（导入即调用）。"""
    for case_type_code, definitions in TYPE_ACTIONS.items():
        for definition, executor in definitions:
            if get_case_action_def(case_type_code, definition.code) is not None:
                continue
            register_case_executor(executor, definition, case_type_code)


register_case_service_grc_executors()
