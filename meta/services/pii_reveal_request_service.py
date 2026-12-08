# -*- coding: utf-8 -*-
"""L4 PII 揭示申请与审批（子规格 D-PII-06 / §6.2 / §13）。

流程:
  1. 申请人调用 ``create_reveal_request`` → 建 ``tasks``（type=approval，状态 waiting_approval）；
  2. 另一名具备 ``person_pii:reveal_approve`` 的用户审批 → 通过则签发一次性 grant；
  3. 申请人携带 grant_token 调用 ``POST /api/v2/person/pii/reveal`` 完成单次揭示。

约束:
  · 复用 ``tasks`` + ``task_state_machine``（不新建审批引擎）；
  · 申请人 ≠ 审批人（四眼原则，状态机 ``approve_authorized`` 守卫兜底）；
  · 同一申请人 + 对象 + 记录 + 字段的在途申请幂等（``child_task.ensure_task``）；
  · [P2-①] 审批人与时限来自 ``approval_policies``（scope_bo=目标对象 +
    trigger_action=pii_reveal），候选池 / SLA 与通用审批同口径；
    策略存在但无法安全执行（多阶段 / 会签 / 空候选池）时 fail-closed。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.child_task import ensure_task
from meta.core.permission_gate import evaluate_code
from meta.core.pii_access_audit import CODE_POLICY_UNAVAILABLE
from meta.core.pii_reveal_grant import grant_ttl_seconds, issue_grant
from meta.core.state_action import apply_state
from meta.core.task_state_machine import (
    TaskTransitionError,
    TransitionContext,
    require_transition,
)
from meta.core.transition_service import TransitionConflict

logger = logging.getLogger(__name__)

#: 申请单据类型（tasks.doc_ref_type）
REQUEST_DOC_TYPE = 'person_pii_reveal_request'

#: 揭示审批策略匹配键（approval_policies.scope_bo + trigger_action）
TRIGGER_ACTION_PII_REVEAL = 'pii_reveal'

PERM_REQUEST = 'person_pii:reveal_request'
PERM_APPROVE = 'person_pii:reveal_approve'

STATUS_OPEN = 'waiting_approval'
STATUS_APPROVED = 'done'
STATUS_REJECTED = 'failed'

#: 状态写入只经 task.yaml transitions 声明（禁止裸写 SET status）
TRANSITION_APPROVE = 'task_waiting_approval_to_done'
TRANSITION_REJECT = 'task_waiting_approval_to_failed'

CODE_NOT_FOUND = 'PII_REQUEST_NOT_FOUND'
CODE_INVALID = 'PII_REQUEST_INVALID'
CODE_CLOSED = 'PII_REQUEST_CLOSED'
CODE_FOUR_EYES = 'PII_FOUR_EYES_REQUIRED'
CODE_FORBIDDEN = 'PII_FORBIDDEN'
CODE_DECISION_INVALID = 'PII_DECISION_INVALID'
CODE_STATE_CONFLICT = 'PII_STATE_CONFLICT'
# [P2-①] 策略存在但无法安全执行 → 创建即拒绝（fail-closed，不静默放行）
CODE_NO_APPROVER = 'PII_NO_APPROVER'
CODE_POLICY_UNSUPPORTED = 'PII_POLICY_UNSUPPORTED'


def _json_load(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _task_candidates(task: Dict[str, Any]) -> list:
    """读取任务候选池（username 列表）；兼容 JSON 串与已解析列表。"""
    raw = task.get('executor_candidates')
    if isinstance(raw, (list, tuple)):
        values = raw
    elif not raw:
        return []
    else:
        try:
            values = json.loads(str(raw))
        except (TypeError, ValueError):
            return []
    if not isinstance(values, list):
        return []
    return [str(item) for item in values if str(item or '').strip()]


def _resolve_policy_snapshot(ds, object_type: str,
                             record_id: int) -> Optional[Dict[str, Any]]:
    """按「对象 + pii_reveal」解析审批策略快照；无策略 / 策略不可用返回 None。

    策略唯一真源 = ``approval_policies``（经 ``DocumentApprovalResolver`` 求值）。
    解析异常按「无策略」回退并告警：揭示申请的主链路仍是权限码 + 四眼原则，
    旧库缺策略表不应阻断既有能力。
    """
    from meta.services.document_approval_service import DocumentApprovalResolver
    try:
        decision = DocumentApprovalResolver(ds).resolve(
            object_type, record_id, TRIGGER_ACTION_PII_REVEAL)
    except Exception as exc:  # noqa: BLE001 - 策略表缺失/结构异常按无策略回退
        logger.warning('[PII] 揭示审批策略解析失败，按无策略回退：%s', exc)
        return None
    if not decision.get('required'):
        return None
    snapshot = decision.get('snapshot')
    return snapshot if isinstance(snapshot, dict) else None


def _resolve_stage_plan(ds, object_type: str, record_id: int, initiator: str,
                        snapshot: Dict[str, Any]):
    """校验策略形状并解析首阶段候选池，返回 ``(plan, 阻断码)``。

    P2-① 仅支持「单阶段 + approve 动作 + 任一口径」：决策接口一次定终态，
    多阶段 / 会签 / auto / notify 无法安全执行，统一 fail-closed 而非静默降级。
    """
    from meta.services import task_stage

    steps = snapshot.get('steps') or []
    stages = set()
    for step in steps:
        try:
            stages.add(int(step.get('stage_no') or 1))
        except (TypeError, ValueError):
            return None, CODE_POLICY_UNSUPPORTED
    if len(stages) > 1:
        return None, CODE_POLICY_UNSUPPORTED
    if any(str(step.get('approve_mode') or 'any').strip().lower() == 'all'
           for step in steps):
        return None, CODE_POLICY_UNSUPPORTED

    stage_no = min(stages) if stages else 1
    if task_stage.stage_action(snapshot, stage_no) != 'approve':
        return None, CODE_POLICY_UNSUPPORTED

    stage = task_stage.resolve_stage(snapshot, stage_no, {
        'data_source': ds,
        'task_type': str(snapshot.get('task_type') or 'approval'),
        'object_type': object_type,
        'record_id': record_id,
        'initiator': initiator,
        'policy_snapshot': snapshot,
    })
    if not stage.get('candidates'):
        return None, CODE_NO_APPROVER
    return {'stage_no': stage_no, **stage}, ''


def request_key(object_type: str, record_id: Any, field: str,
                user_id: Any) -> str:
    """在途申请幂等键（申请人 + 对象 + 记录 + 字段）。"""
    return '%s:%s:%s:%s' % (object_type, record_id, field, user_id)


def create_reveal_request(ds, *, user_id: Any, user_name: str,
                          object_type: str, record_id: int, field: str,
                          purpose_code: str, reason: str) -> Dict[str, Any]:
    """创建（或复用）一条 L4 揭示申请。

    返回 ``{'ok', 'code', 'task_id', 'created', 'status', 'inputs',
    'policy_matched'}``；``ok=False`` 表示策略存在但无法安全执行（fail-closed）。
    """
    key = request_key(object_type, record_id, field, user_id)
    now = datetime.now()
    payload = {
        'object_type': str(object_type),
        'record_id': int(record_id),
        'field': str(field),
        'purpose_code': str(purpose_code),
        'reason': str(reason or ''),
        'applicant_id': str(user_id),
        'applicant_name': str(user_name or ''),
        'applied_at': now.isoformat(),
    }

    snapshot = _resolve_policy_snapshot(ds, object_type, record_id)
    plan = None
    if snapshot is not None:
        plan, block_code = _resolve_stage_plan(
            ds, object_type, record_id, str(user_name or user_id), snapshot)
        if block_code:
            logger.warning('[PII] 揭示申请被审批策略阻断：object=%s id=%s code=%s',
                           object_type, record_id, block_code)
            return {'ok': False, 'code': block_code, 'task_id': '',
                    'created': False, 'status': '', 'inputs': payload,
                    'policy_matched': True}
        payload['policy_snapshot'] = snapshot
    else:
        # 无策略：保持既有 claim 语义（权限码 + 四眼兜底），仅告警提示未配置
        logger.warning('[PII] 未配置 pii_reveal 审批策略，按无策略回退（claim）：'
                       'object=%s id=%s', object_type, record_id)

    from meta.services import approval_task_service
    columns = set()
    sla_cfg = None
    due_at = None
    if plan is not None:
        columns = {name for name in
                   ('stage_no', 'sla', 'due_at', 'executor_assignee')
                   if approval_task_service.has_task_column(ds, name)}
        sla_cfg, due_at = approval_task_service.resolve_sla(snapshot, now)

    def _factory() -> Dict[str, Any]:
        candidates = list(plan['candidates']) if plan else []
        config: Dict[str, Any] = {
            'completion_mode': 'any',
            'decision_actions': {
                'approve': PERM_APPROVE,
                'reject': PERM_APPROVE,
            },
        }
        if plan:
            config['action_type'] = plan['action']
            config['assign_source'] = plan['source']
            config['assign_explain'] = plan['explain']
            if plan.get('reason'):
                config['assign_reason'] = plan['reason']
            if plan.get('notify'):
                config['notify_candidates'] = plan['notify']

        row: Dict[str, Any] = {
            'title': 'PII 揭示申请：%s#%s.%s' % (object_type, record_id, field),
            'type': 'approval',
            'status': STATUS_OPEN,
            'priority': 'P1',
            'app_id': '',
            'executor_type': 'human',
            'assign_policy': 'claim',
            'executor_candidates': json.dumps(candidates, ensure_ascii=False),
            'executor_config': json.dumps(config, ensure_ascii=False),
            'inputs': json.dumps(payload, ensure_ascii=False),
            'doc_ref': str(record_id),
            'doc_ref_type': REQUEST_DOC_TYPE,
            'doc_ref_id': key,
            'created_by': str(user_id),
            'created_at': now.isoformat(),
        }
        if plan:
            if 'executor_assignee' in columns:
                row['executor_assignee'] = (candidates[0]
                                           if len(candidates) == 1 else None)
            if 'stage_no' in columns:
                row['stage_no'] = plan['stage_no']
            if sla_cfg:
                if 'sla' in columns:
                    row['sla'] = json.dumps(sla_cfg, ensure_ascii=False)
                if 'due_at' in columns:
                    row['due_at'] = due_at
        return row

    task_id, created = ensure_task(
        ds,
        key={
            'type': 'approval',
            'doc_ref_type': REQUEST_DOC_TYPE,
            'doc_ref_id': key,
        },
        factory=_factory,
        reuse='non_terminal',
    )
    if created and plan is not None:
        if sla_cfg:
            approval_task_service.open_task_sla(ds, task_id, now)
        approval_task_service.seed_task_participations(
            ds, task_id, plan['candidates'], str(user_id),
            notify=plan['notify'])
        logger.info('[PII] 揭示申请命中审批策略 %s：task=%s candidates=%s',
                    snapshot.get('policy_code') or snapshot.get('policy_id'),
                    task_id, len(plan['candidates']))
    return {
        'ok': True,
        'code': '',
        'task_id': task_id,
        'created': created,
        'status': STATUS_OPEN,
        'inputs': payload,
        'policy_matched': plan is not None,
    }


def load_request_task(ds, task_id: Any, tenant_id: int) -> Optional[Dict[str, Any]]:
    """按 ID 读取揭示申请任务；非本租户或非本单据类型返回 None。"""
    rows = ds.query(
        'SELECT * FROM tasks WHERE id = ? AND (tenant_id = ? OR tenant_id IS NULL)',
        (str(task_id), int(tenant_id)))
    if not rows:
        return None
    row = rows[0]
    if str(row.get('doc_ref_type') or '') != REQUEST_DOC_TYPE:
        return None
    return row


def decide_reveal_request(ds, task_id: Any, *, decision: str,
                          comment: str, approver_id: Any,
                          approver_user: Optional[Dict[str, Any]],
                          tenant_id: int) -> Dict[str, Any]:
    """审批揭示申请。

    返回 ``{'ok', 'code', 'task', 'inputs', 'grant'}``；
    ``ok=True`` 时 approve 携带明文 ``grant['token']``。
    """
    result: Dict[str, Any] = {
        'ok': False, 'code': '', 'task': None, 'inputs': {}, 'grant': None,
    }
    task = load_request_task(ds, task_id, tenant_id)
    if task is None:
        result['code'] = CODE_NOT_FOUND
        return result
    result['task'] = task
    inputs = _json_load(task.get('inputs'))
    result['inputs'] = inputs

    if str(decision or '') not in ('approve', 'reject'):
        result['code'] = CODE_DECISION_INVALID
        return result
    if str(task.get('status') or '') != STATUS_OPEN:
        result['code'] = CODE_CLOSED
        return result

    if not evaluate_code(approver_user, PERM_APPROVE):
        result['code'] = CODE_FORBIDDEN
        return result

    applicant = str(task.get('created_by') or '')
    actor = str(approver_id)
    if not applicant or actor == applicant:
        result['code'] = CODE_FOUR_EYES
        return result

    # [P2-①] 策略候选池内才可决策（与权限码、四眼原则同时生效）；
    # 无策略回退（空候选池）保持既有行为，不额外收紧。
    candidates = _task_candidates(task)
    if candidates:
        approver_name = str((approver_user or {}).get('username') or '')
        if not approver_name or approver_name not in candidates:
            result['code'] = CODE_FORBIDDEN
            return result

    # [P2-②] 授权有效期来自控制参数；参数不可用时 fail-closed，
    # 不得以任何硬编码默认值签发（也不推进任务状态）。
    grant_ttl = None
    if decision == 'approve':
        grant_ttl = grant_ttl_seconds(ds)
        if grant_ttl is None:
            result['code'] = CODE_POLICY_UNAVAILABLE
            return result

    ctx = TransitionContext(
        actor=actor,
        actor_has_review_permission=True,
        submitter_id=applicant,
        requires_four_eyes=True,
    )
    target_status = STATUS_APPROVED if decision == 'approve' else STATUS_REJECTED
    try:
        require_transition(STATUS_OPEN, target_status, ctx)
    except TaskTransitionError:
        result['code'] = CODE_STATE_CONFLICT
        return result

    now = datetime.now().isoformat()
    action = TRANSITION_APPROVE if decision == 'approve' else TRANSITION_REJECT
    # [P2-①] 审批结果固化当时命中的策略快照（策略变更不回溯在途申请）
    outputs_payload = {
        'approved_by' if decision == 'approve' else 'rejected_by': actor,
        'decided_at': now,
    }
    snapshot = inputs.get('policy_snapshot')
    if isinstance(snapshot, dict):
        outputs_payload['policy_snapshot'] = snapshot
    outputs = json.dumps(outputs_payload, ensure_ascii=False)
    extra_fields = {'finished_at': now, 'outputs': outputs}
    if decision == 'reject':
        extra_fields['fail_reason'] = str(comment or '')[:500]
    try:
        apply_state(
            ds, 'task', 'tasks', action, task.get('id'),
            extra_fields=extra_fields, record=task)
    except TransitionConflict:
        # 并发下状态已被他人改写（CAS 未命中）→ 交由上层转 409 语义
        result['code'] = CODE_STATE_CONFLICT
        return result

    if decision == 'approve':
        grant = issue_grant(
            ds,
            tenant_id=tenant_id,
            user_id=applicant,
            object_type=str(inputs.get('object_type') or ''),
            object_id=inputs.get('record_id'),
            field_name=str(inputs.get('field') or ''),
            purpose_code=str(inputs.get('purpose_code') or ''),
            ttl_seconds=grant_ttl,
        )
        result['grant'] = grant
    if not getattr(ds, 'in_transaction', False):
        ds.commit()

    result['ok'] = True
    return result