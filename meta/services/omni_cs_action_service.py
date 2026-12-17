# -*- coding: utf-8 -*-
"""客服工作台委托动作服务（case_action 动作台账 + 动作矩阵 + 审批阈值参数化）。

依据: docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
      §2.1 case_action / §6.1 权限动作矩阵 / §7.4 动作矩阵 / §9 T8

口径:
  · 每动作落 `case_actions` 台账（action_code / status / approval_task_id /
    dedupe_key / amount / reason_code / result），不新增动作回执表；
  · 写面全部委托既有领域服务：
      客服内核 → HelpdeskService（回复 / 备注 / 认领 / 分派 / 升级 / 解决 /
                 关闭 / 重开）
      售后域   → OmniAfterSaleService（审核 / 驳回 / 验货 / 退款 / 处置）
                  + case_evidence_service.submit_evidence（举证）
  · 审批阈值参数化：`after_sale.refund_approval_amount`（缺省 1000）；
    调价（refund_adjust）/ 手工退款（manual_refund）恒需审批；
    退款申请（request_refund）超阈需审批；未审批通过不可执行；
  · 幂等：同 case_id + dedupe_key 的重复调用直接返回既有动作（不二次执行）。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.services.approval_task_service import ApprovalTaskService
from meta.services.case_evidence_service import submit_evidence
from meta.services.helpdesk import HelpdeskService
from meta.services.omni_after_sale_service import (
    DEFAULT_APPROVAL_THRESHOLD,
    OmniAfterSaleService,
)
from meta.services.omni_common import as_int, now, rows, tenant_id
from meta.services.omni_cs_workbench_service import CaseWorkbenchService
from meta.services.omni_order_flow_service import OmniOrderFlowService

APPROVAL_THRESHOLD_PARAM = 'after_sale.refund_approval_amount'
APPROVAL_PERMISSION = 'cs_workbench:approve'
TASK_OBJECT_TYPE = 'case_action'

#: 审批人策略快照（工作台动作审批：客服主管角色单级审批）
APPROVAL_POLICY_SNAPSHOT = {
    'policy_code': 'cs_workbench_action_approval',
    'steps': [{
        'stage_no': 1,
        'step_no': 1,
        'action_type': 'approve',
        'approver_type': 'user',
        'approver_ref': 'cs_supervisor',
        'approve_mode': 'any',
    }],
}

HELPDESK_ACTIONS = frozenset({
    'reply', 'internal_note', 'claim', 'assign', 'escalate',
    'resolve', 'close', 'reopen',
})

OMNI_ACTIONS = frozenset({
    'submit_after_sale', 'approve_after_sale', 'reject_after_sale', 'inspect',
    'request_refund', 'refund_adjust', 'manual_refund',
    'disposition', 'submit_evidence', 'negotiate', 'compensate',
})

#: HelpdeskService 动作码 ↔ case_type.config.allowed_actions 白名单码
HELPDESK_WHITELIST_MAP = {
    'claim': 'claim',
    'assign': 'assign',
    'escalate': 'escalate',
    'resolve': 'helpdesk_resolve',
    'close': 'helpdesk_close',
    'reopen': 'helpdesk_reopen',
}

#: 补偿审批阈值参数（缺省 1000，可由参数中心覆盖）
COMPENSATE_THRESHOLD_PARAM = 'after_sale.compensation_approval_amount'
DEFAULT_COMPENSATE_THRESHOLD = 1000.0

#: 动作矩阵：动作码 → 分组 / 权限码 / 审批要求（never | threshold | always）
#: 权限码与规格 §6.1 角色权限表 / §7.4 动作矩阵保持一致。
ACTION_DEFS: Dict[str, Dict[str, str]] = {
    'reply': {'group': 'helpdesk', 'permission': 'cs_case:reply',
              'approval': 'never'},
    'internal_note': {'group': 'helpdesk', 'permission': 'cs_case:reply',
                      'approval': 'never'},
    'claim': {'group': 'helpdesk', 'permission': 'cs_case:claim',
              'approval': 'never'},
    'assign': {'group': 'helpdesk', 'permission': 'cs_case:assign',
               'approval': 'never'},
    'escalate': {'group': 'helpdesk', 'permission': 'cs_case:escalate',
                 'approval': 'never'},
    'resolve': {'group': 'helpdesk', 'permission': 'cs_case:resolve',
                'approval': 'never'},
    'close': {'group': 'helpdesk', 'permission': 'cs_case:close',
              'approval': 'never'},
    'reopen': {'group': 'helpdesk', 'permission': 'cs_case:reopen',
               'approval': 'never'},
    'submit_after_sale': {'group': 'after_sale',
                          'permission': 'cs_after_sale:submit',
                          'approval': 'never'},
    'approve_after_sale': {'group': 'after_sale',
                           'permission': 'cs_after_sale:review',
                           'approval': 'never'},
    'reject_after_sale': {'group': 'after_sale',
                          'permission': 'cs_after_sale:review',
                          'approval': 'never'},
    'inspect': {'group': 'after_sale',
                'permission': 'cs_after_sale:receive', 'approval': 'never'},
    'request_refund': {'group': 'after_sale',
                       'permission': 'cs_after_sale:refund_request',
                       'approval': 'threshold'},
    'refund_adjust': {'group': 'after_sale',
                      'permission': 'cs_after_sale:refund_adjust',
                      'approval': 'always'},
    'manual_refund': {'group': 'after_sale',
                      'permission': 'cs_after_sale:refund_request',
                      'approval': 'always'},
    'disposition': {'group': 'after_sale',
                    'permission': 'cs_after_sale:disposition',
                    'approval': 'never'},
    'submit_evidence': {'group': 'after_sale',
                        'permission': 'cs_evidence:submit',
                        'approval': 'never'},
    'negotiate': {'group': 'after_sale',
                  'permission': 'cs_evidence:submit',
                  'approval': 'never'},
    'compensate': {'group': 'after_sale',
                   'permission': 'cs_compensate',
                   'approval': 'threshold'},
}


class CsActionError(Exception):
    """工作台动作错误（携带错误码与 HTTP 状态）。"""

    def __init__(self, code: str, message: str, status: int = 400):
        self.code = code
        self.status = status
        super().__init__('{0}: {1}'.format(code, message))


def _permission_allowed(permissions: Optional[List[str]], code: str) -> bool:
    if permissions is None:
        return True
    if '*' in permissions:
        return True
    return code in permissions


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class CsActionService:
    """客服工作台动作委托服务（case_actions 台账 + 审批门禁 + 幂等）。"""

    def __init__(self, data_source: Any, *,
                 helpdesk: Optional[Any] = None,
                 omni: Optional[Any] = None,
                 order_flow: Optional[Any] = None):
        self.ds = data_source
        self._helpdesk = helpdesk
        self._omni = omni
        self._order_flow = order_flow

    # ------------------------------------------------------------ 依赖
    @property
    def helpdesk(self):
        if self._helpdesk is None:
            self._helpdesk = HelpdeskService(self.ds)
        return self._helpdesk

    @property
    def omni(self):
        if self._omni is None:
            self._omni = OmniAfterSaleService(self.ds)
        return self._omni

    @property
    def order_flow(self):
        if self._order_flow is None:
            self._order_flow = OmniOrderFlowService(self.ds)
        return self._order_flow

    # ------------------------------------------------------------ 基础
    def _tenant(self) -> int:
        return tenant_id()

    def _load_case(self, case_id: Any, tenant: int) -> Dict[str, Any]:
        case_key = as_int(case_id)
        if not case_key:
            raise CsActionError('CS_CASE_NOT_FOUND', '案例不存在', 404)
        found = rows(
            self.ds,
            'SELECT * FROM cases WHERE id = ? AND tenant_id = ? LIMIT 1',
            [case_key, tenant])
        if not found:
            raise CsActionError('CS_CASE_NOT_FOUND', '案例不存在', 404)
        return found[0]

    def _assert_shop_scope(self, case_id: int, tenant: int,
                           allowed_shop_ids: Any) -> None:
        scope = CaseWorkbenchService._normalize_scope(allowed_shop_ids)
        if scope is None:
            return
        found = rows(
            self.ds,
            'SELECT shop_id FROM cs_case_view WHERE case_id = ? AND '
            'tenant_id = ? LIMIT 1',
            [case_id, tenant])
        shop_id = as_int(found[0].get('shop_id')) if found else 0
        if shop_id not in scope:
            raise CsActionError('CS_CASE_NOT_FOUND', '案例不存在或无权访问', 404)

    def _load_action(self, action_id: Any, tenant: int) -> Dict[str, Any]:
        found = rows(
            self.ds,
            'SELECT * FROM case_actions WHERE id = ? AND tenant_id = ? LIMIT 1',
            [as_int(action_id), tenant])
        if not found:
            raise CsActionError('CS_ACTION_NOT_FOUND', '动作不存在', 404)
        return found[0]

    @staticmethod
    def _dedupe_key(case_id: int, action: str,
                    payload: Dict[str, Any]) -> str:
        explicit = str(payload.get('dedupe_key') or '').strip()
        if explicit:
            return explicit[:160]
        canonical = {
            key: value for key, value in payload.items()
            if key not in ('dedupe_key', 'actor')
        }
        digest = hashlib.sha1(
            json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                       default=str).encode('utf-8')).hexdigest()[:12]
        return 'cs:%d:%s:%s' % (case_id, action, digest)

    def _requires_approval(self, action: str, payload: Dict[str, Any]) -> bool:
        rule = ACTION_DEFS[action]['approval']
        if rule == 'always':
            return True
        if rule != 'threshold':
            return False
        amount = payload.get('amount')
        try:
            amount_value = float(amount) if amount not in (None, '') else 0.0
        except (TypeError, ValueError):
            amount_value = 0.0
        if action == 'compensate':
            param_code, default_threshold = (
                COMPENSATE_THRESHOLD_PARAM, DEFAULT_COMPENSATE_THRESHOLD)
        else:
            param_code, default_threshold = (
                APPROVAL_THRESHOLD_PARAM, DEFAULT_APPROVAL_THRESHOLD)
        raw_threshold = read_parameter(self.ds, param_code, default_threshold)
        try:
            threshold = float(raw_threshold)
        except (TypeError, ValueError):
            threshold = float(default_threshold)
        return amount_value > threshold

    def _case_type_profile(self, case_row: Dict[str, Any], tenant: int):
        """读取 case_type 行与 JSON config（白名单 / 关闭原因校验用）。"""
        found = rows(
            self.ds,
            'SELECT * FROM case_types WHERE tenant_id = ? AND (id = ? OR code = ?) '
            'LIMIT 1',
            [tenant, as_int(case_row.get('case_type_id')),
             str(case_row.get('case_type_code') or '')])
        if not found:
            return {}, {}
        raw = found[0].get('config')
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = {}
        return found[0], (raw if isinstance(raw, dict) else {})

    def _assert_action_allowed(self, case_row: Dict[str, Any], action: str,
                               tenant: int) -> None:
        """Helpdesk 动作白名单：case_type.config.allowed_actions。"""
        mapped = HELPDESK_WHITELIST_MAP.get(action)
        if not mapped:
            return
        _type_row, config = self._case_type_profile(case_row, tenant)
        allowed = config.get('allowed_actions')
        if isinstance(allowed, str):
            try:
                allowed = json.loads(allowed)
            except (TypeError, ValueError):
                allowed = None
        if isinstance(allowed, (list, tuple)) and allowed \
                and mapped not in allowed:
            raise CsActionError(
                'CS_ACTION_NOT_ALLOWED',
                '动作 {0} 不在 case_type.allowed_actions 白名单中'.format(action),
                422)

    def _next_seq_no(self, case_id: int) -> int:
        found = rows(
            self.ds,
            'SELECT COALESCE(MAX(seq_no), 0) AS max_seq FROM case_actions '
            'WHERE case_id = ?',
            [case_id])
        return as_int(found[0].get('max_seq') if found else 0) + 1

    # ------------------------------------------------------------ 委托执行
    def _delegate(self, action: str, case_id: int,
                  payload: Dict[str, Any], actor: str) -> Any:
        data = dict(payload or {})
        group = ACTION_DEFS[action]['group']
        if group == 'helpdesk':
            svc = self.helpdesk
            if action == 'reply':
                return svc.post_message(
                    case_id, str(data.get('body') or ''), actor=actor)
            if action == 'internal_note':
                return svc.add_internal_note(
                    case_id, str(data.get('body') or ''), actor=actor)
            if action == 'claim':
                return svc.claim(case_id, actor=actor)
            if action == 'assign':
                return svc.assign(
                    case_id, str(data.get('owner_user_id') or ''), actor=actor)
            if action == 'escalate':
                return svc.escalate(
                    case_id, str(data.get('severity') or ''), actor=actor,
                    reason=str(data.get('reason') or ''))
            if action == 'resolve':
                return svc.resolve(
                    case_id, str(data.get('note') or ''), actor=actor,
                    close_code=data.get('close_code'))
            if action == 'close':
                case_row = self._load_case(case_id, self._tenant())
                _type_row, cfg = self._case_type_profile(
                    case_row, self._tenant())
                close_codes = list(cfg.get('close_codes') or [])
                close_code = data.get('close_code') or case_row.get('close_code')
                if close_codes and not close_code:
                    raise CsActionError(
                        'CS_CASE_CLOSE_CODE_REQUIRED',
                        '关闭工单必须提供关闭原因码 close_code', 422)
                if close_code and close_codes and close_code not in close_codes:
                    raise CsActionError(
                        'CS_CASE_CLOSE_CODE_INVALID',
                        '关闭原因码不在 case_type.close_codes 内', 422)
                return svc.close(case_id, actor=actor)
            if action == 'reopen':
                return svc.reopen(
                    case_id, str(data.get('reason') or ''), actor=actor)
        if group == 'after_sale':
            if action == 'submit_after_sale':
                return self.omni.create_after_sale(data, actor=actor)
            if action == 'negotiate':
                return self.omni.record_negotiation_event(
                    case_id, data, actor=actor)
            if action == 'submit_evidence':
                evidence_payload = dict(data)
                evidence_payload.setdefault('case_id', case_id)
                evidence_payload.setdefault('subject_type', 'case')
                evidence_payload.setdefault('subject_id', case_id)
                return submit_evidence(self.ds, evidence_payload, actor=actor)
            if action == 'refund_adjust':
                data.setdefault('mode', 'manual')
                data.setdefault('adjustment', True)
                return self.omni.request_refund(case_id, data, actor=actor)
            if action == 'manual_refund':
                data.setdefault('mode', 'manual')
                return self.omni.request_refund(case_id, data, actor=actor)
            if action == 'request_refund':
                return self.omni.request_refund(case_id, data, actor=actor)
            if action == 'approve_after_sale':
                return self.omni.approve_after_sale(case_id, data, actor=actor)
            if action == 'reject_after_sale':
                return self.omni.reject_after_sale(case_id, data, actor=actor)
            if action == 'inspect':
                return self.omni.inspect_after_sale(case_id, data, actor=actor)
            if action == 'disposition':
                return self.omni.assign_disposition(
                    case_id, data, actor=actor)
            if action == 'compensate':
                tenant = self._tenant()
                order_id = as_int(data.get('sales_order_id')) or \
                    CaseWorkbenchService(self.ds)._resolve_order_id(
                        case_id, tenant)
                if not order_id:
                    raise CsActionError(
                        'CS_COMPENSATE_ORDER_MISSING',
                        '案例未关联销售订单，无法发起补偿', 422)
                context = data.get('context')
                return self.order_flow.request_compensation(
                    order_id, amount=data.get('amount') or 0,
                    compensation_type=(data.get('compensation_type')
                                       or 'appeasement'),
                    operator_id=data.get('operator_id') or actor or 'system:cs',
                    reason=data.get('reason') or data.get('remark'),
                    context=context if isinstance(context, dict) else None,
                    actor=actor)
        raise CsActionError(
            'CS_ACTION_NOT_SUPPORTED', '动作 {0!r} 无委托执行器'.format(action),
            400)

    @staticmethod
    def _external_ref(result: Any) -> Optional[str]:
        if not isinstance(result, dict):
            return None
        for key in ('case_id', 'id', 'external_ref', 'refund_seq', 'task_id'):
            value = result.get(key)
            if value not in (None, ''):
                return str(value)
        return None

    def _run_delegate(self, action_row: Dict[str, Any], action: str,
                      case_id: int, payload: Dict[str, Any],
                      actor: str) -> Dict[str, Any]:
        """执行动作并回写台账：approved → executing → executed / failed。"""
        action_id = action_row.get('id')
        self.ds.execute(
            "UPDATE case_actions SET status = 'executing', updated_by = ? "
            "WHERE id = ?",
            [actor, action_id])
        try:
            result = self._delegate(action, case_id, payload, actor)
        except CsActionError:
            raise
        except Exception as exc:  # noqa: BLE001 - 委托异常落 failed 台账
            code = getattr(exc, 'code', 'CS_ACTION_EXECUTION_FAILED')
            self.ds.execute(
                "UPDATE case_actions SET status = 'failed', result = ?, "
                "updated_by = ? WHERE id = ?",
                [_dump({'code': code, 'message': str(exc)}), actor, action_id])
            raise CsActionError(
                'CS_ACTION_EXECUTION_FAILED',
                str(exc), 422)
        external_ref = self._external_ref(result)
        self.ds.execute(
            "UPDATE case_actions SET status = 'executed', executed_by = ?, "
            "executed_at = ?, external_ref = ?, result = ?, updated_by = ? "
            "WHERE id = ?",
            [actor, now(), external_ref, _dump(result), actor, action_id])
        return self._load_action(action_id, self._tenant())

    # ------------------------------------------------------------ 对外：提出 / 执行
    def submit_action(self, case_id: Any, action: str, payload: Optional[Dict[str, Any]] = None,
                      *, actor: str = '', permissions: Optional[List[str]] = None,
                      allowed_shop_ids: Any = None) -> Dict[str, Any]:
        """工作台动作入口：幂等检查 → 审批判定 → 写台账 → 直接执行或挂审批。"""
        action = str(action or '').strip()
        definition = ACTION_DEFS.get(action)
        if definition is None:
            raise CsActionError(
                'CS_ACTION_UNKNOWN', '未定义的工作台动作: {0!r}'.format(action),
                400)
        if not _permission_allowed(permissions, definition['permission']):
            raise CsActionError(
                'CS_ACTION_FORBIDDEN',
                '缺少动作权限: {0}'.format(definition['permission']), 403)
        data = dict(payload or {})
        tenant = self._tenant()
        case_row = self._load_case(case_id, tenant)
        case_key = as_int(case_row.get('id'))
        self._assert_shop_scope(case_key, tenant, allowed_shop_ids)
        self._assert_action_allowed(case_row, action, tenant)

        dedupe_key = self._dedupe_key(case_key, action, data)
        existing = rows(
            self.ds,
            'SELECT * FROM case_actions WHERE tenant_id = ? AND case_id = ? '
            'AND dedupe_key = ? LIMIT 1',
            [tenant, case_key, dedupe_key])
        if existing:
            return {
                'action': existing[0],
                'approval_required': bool(existing[0].get('approval_required')),
                'idempotent': True,
                'executed': existing[0].get('status') == 'executed',
            }

        approval_required = self._requires_approval(action, data)
        status = 'approval_pending' if approval_required else 'approved'
        amount = data.get('amount')
        try:
            amount_value = float(amount) if amount not in (None, '') else None
        except (TypeError, ValueError):
            amount_value = None
        now_dt = now()
        row = {
            'tenant_id': tenant,
            'case_id': case_key,
            'dedupe_key': dedupe_key,
            'action_code': action,
            'action_group': 'other',
            'seq_no': self._next_seq_no(case_key),
            'status': status,
            'amount': amount_value,
            'reason_code': data.get('reason_code'),
            'approval_required': 1 if approval_required else 0,
            'approval_task_id': None,
            'decided_by': None if approval_required else 'system:auto',
            'decided_at': None if approval_required else now_dt,
            'executor_key': 'cs_workbench',
            'remark': data.get('remark'),
            'result': None,
            'created_at': now_dt,
            'created_by': actor,
            'updated_by': actor,
        }
        action_id = self.ds.insert('case_actions', row)
        if approval_required:
            task_id = ApprovalTaskService(self.ds).create_task(
                TASK_OBJECT_TYPE, action_id,
                policy_snapshot=APPROVAL_POLICY_SNAPSHOT,
                actor=actor, origin_key=dedupe_key)
            if not task_id:
                self.ds.execute(
                    'DELETE FROM case_actions WHERE id = ?', [action_id])
                raise CsActionError(
                    'CS_ACTION_APPROVAL_TASK_FAILED',
                    '动作需审批但审批任务创建失败', 500)
            self.ds.execute(
                'UPDATE case_actions SET approval_task_id = ? WHERE id = ?',
                [task_id, action_id])
            action_row = self._load_action(action_id, tenant)
            return {
                'action': action_row,
                'approval_required': True,
                'idempotent': False,
                'executed': False,
            }

        action_row = self._load_action(action_id, tenant)
        try:
            executed = self._run_delegate(
                action_row, action, case_key, data, actor)
        except CsActionError:
            raise
        return {
            'action': executed,
            'approval_required': False,
            'idempotent': False,
            'executed': True,
        }

    # ------------------------------------------------------------ 对外：审批 / 执行已批准动作
    def decide_action(self, action_id: Any, approved: bool, *,
                      actor: str = '', comment: str = '',
                      permissions: Optional[List[str]] = None) -> Dict[str, Any]:
        """审批决策：approval_pending → approved / rejected。"""
        if not _permission_allowed(permissions, APPROVAL_PERMISSION):
            raise CsActionError(
                'CS_ACTION_FORBIDDEN',
                '缺少审批权限: {0}'.format(APPROVAL_PERMISSION), 403)
        tenant = self._tenant()
        action = self._load_action(action_id, tenant)
        if action.get('status') != 'approval_pending':
            raise CsActionError(
                'CS_ACTION_STATE_INVALID',
                '动作状态 {0!r} 不允许审批（需 approval_pending）'.format(
                    action.get('status')), 409)
        target = 'approved' if approved else 'rejected'
        remark = action.get('remark') or ''
        if comment:
            remark = '{0}\n{1}'.format(remark, comment) if remark else comment
        self.ds.execute(
            'UPDATE case_actions SET status = ?, decided_by = ?, '
            'decided_at = ?, remark = ?, updated_by = ? WHERE id = ?',
            [target, actor, now(), remark or None, actor, action.get('id')])
        return self._load_action(action.get('id'), tenant)

    def approve_action(self, action_id: Any, *, actor: str = '',
                       comment: str = '',
                       permissions: Optional[List[str]] = None) -> Dict[str, Any]:
        return self.decide_action(
            action_id, True, actor=actor, comment=comment,
            permissions=permissions)

    def reject_action(self, action_id: Any, *, actor: str = '',
                      comment: str = '',
                      permissions: Optional[List[str]] = None) -> Dict[str, Any]:
        return self.decide_action(
            action_id, False, actor=actor, comment=comment,
            permissions=permissions)

    def execute_approved(self, action_id: Any,
                         payload: Optional[Dict[str, Any]] = None,
                         *, actor: str = '',
                         permissions: Optional[List[str]] = None) -> Dict[str, Any]:
        """执行已批准动作：未审批（approval_pending）不可执行。"""
        tenant = self._tenant()
        action = self._load_action(action_id, tenant)
        action_code = str(action.get('action_code') or '')
        definition = ACTION_DEFS.get(action_code)
        if definition and not _permission_allowed(
                permissions, definition['permission']):
            raise CsActionError(
                'CS_ACTION_FORBIDDEN',
                '缺少动作权限: {0}'.format(definition['permission']), 403)
        status = action.get('status')
        if status == 'executed':
            return action
        if status == 'approval_pending':
            raise CsActionError(
                'CS_ACTION_APPROVAL_PENDING',
                '动作需审批通过后才能执行（当前 approval_pending）', 409)
        if status != 'approved':
            raise CsActionError(
                'CS_ACTION_STATE_INVALID',
                '动作状态 {0!r} 不允许执行'.format(status), 409)
        return self._run_delegate(
            action, action_code, as_int(action.get('case_id')), dict(payload or {}),
            actor)

    # ------------------------------------------------------------ 对外：批量动作（逐笔独立回执）
    def bulk_submit(self, case_ids: Any, action: str,
                    payload: Optional[Dict[str, Any]] = None,
                    *, actor: str = '',
                    permissions: Optional[List[str]] = None,
                    allowed_shop_ids: Any = None) -> Dict[str, Any]:
        """批量委托动作：逐案独立执行 + 逐条回执（部分失败不影响其余）。

        动作未定义 / 无权限为整批拒绝；单案不存在 / 越权 / 状态冲突 / 执行失败
        记录在对应回执中。
        """
        action = str(action or '').strip()
        definition = ACTION_DEFS.get(action)
        if definition is None:
            raise CsActionError(
                'CS_ACTION_UNKNOWN', '未定义的工作台动作: {0!r}'.format(action),
                400)
        if not _permission_allowed(permissions, definition['permission']):
            raise CsActionError(
                'CS_ACTION_FORBIDDEN',
                '缺少动作权限: {0}'.format(definition['permission']), 403)
        if isinstance(case_ids, str):
            case_ids = [item for item in case_ids.split(',') if item.strip()]
        keys = [as_int(item) for item in (case_ids or []) if as_int(item)]
        if not keys:
            raise CsActionError(
                'CS_ACTION_INVALID_PARAM', 'case_ids 不能为空', 400)
        if len(keys) > 200:
            raise CsActionError(
                'CS_ACTION_INVALID_PARAM', '单次批量动作不超过 200 个案例', 400)
        results: List[Dict[str, Any]] = []
        success_count = 0
        tenant = self._tenant()
        for case_key in keys:
            try:
                self._assert_bulk_precondition(case_key, action, tenant)
                outcome = self.submit_action(
                    case_key, action, payload, actor=actor,
                    permissions=permissions,
                    allowed_shop_ids=allowed_shop_ids)
                success_count += 1
                results.append({
                    'case_id': case_key,
                    'ok': True,
                    'idempotent': outcome.get('idempotent', False),
                    'executed': outcome.get('executed', False),
                    'approval_required': outcome.get('approval_required', False),
                    'action_id': (outcome.get('action') or {}).get('id'),
                    'status': (outcome.get('action') or {}).get('status'),
                })
            except CsActionError as exc:
                results.append({
                    'case_id': case_key,
                    'ok': False,
                    'code': exc.code,
                    'message': str(exc).split(': ', 1)[-1],
                    'status': exc.status,
                })
        return {
            'action': action,
            'total': len(results),
            'success_count': success_count,
            'failure_count': len(results) - success_count,
            'results': results,
        }

    def _assert_bulk_precondition(self, case_key: int, action: str,
                                  tenant: int) -> None:
        """平台售后批量同意前置：仅 received/processing 且无进行中仲裁。"""
        if action != 'approve_after_sale':
            return
        found = rows(
            self.ds,
            'SELECT cas.status AS status, cas.arbitration_status AS arbitration_status '
            'FROM channel_after_sales cas WHERE cas.tenant_id = ? AND '
            '(cas.linked_case_id = ? OR cas.id = ('
            ' SELECT CAST(c.source_object_id AS INTEGER) FROM cases c '
            " WHERE c.id = ? AND c.source_object_type = 'channel_after_sale'"
            ')) LIMIT 1',
            [tenant, case_key, case_key])
        if not found:
            return
        status = str(found[0].get('status') or '').strip().lower()
        arbitration = str(found[0].get('arbitration_status') or '').strip().lower()
        if status not in ('received', 'processing'):
            raise CsActionError(
                'CS_BATCH_APPROVE_STATUS_INVALID',
                '平台售后批量同意仅限 received/processing（当前 {0}）'.format(
                    status or '-'), 422)
        if arbitration not in ('', 'none', 'closed', 'decided'):
            raise CsActionError(
                'CS_BATCH_APPROVE_ARBITRATION_ACTIVE',
                '平台售后存在仲裁，不可批量同意', 422)

    # ------------------------------------------------------------ 对外：台账查询
    def list_actions(self, case_id: Any) -> List[Dict[str, Any]]:
        tenant = self._tenant()
        case_key = as_int(case_id)
        return rows(
            self.ds,
            'SELECT * FROM case_actions WHERE tenant_id = ? AND case_id = ? '
            'ORDER BY seq_no ASC, id ASC',
            [tenant, case_key])
