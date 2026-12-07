# -*- coding: utf-8 -*-
"""L4 PII 揭示申请与审批（子规格 D-PII-06 / §6.2 / §13）。

流程:
  1. 申请人调用 ``create_reveal_request`` → 建 ``tasks``（type=approval，状态 waiting_approval）；
  2. 另一名具备 ``person_pii:reveal_approve`` 的用户审批 → 通过则签发一次性 grant；
  3. 申请人携带 grant_token 调用 ``POST /api/v2/person/pii/reveal`` 完成单次揭示。

约束:
  · 复用 ``tasks`` + ``task_state_machine``（不新建审批引擎）；
  · 申请人 ≠ 审批人（四眼原则，状态机 ``approve_authorized`` 守卫兜底）；
  · 同一申请人 + 对象 + 记录 + 字段的在途申请幂等（``child_task.ensure_task``）。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.child_task import ensure_task
from meta.core.permission_gate import evaluate_code
from meta.core.pii_reveal_grant import issue_grant
from meta.core.state_action import apply_state
from meta.core.task_state_machine import (
    TaskTransitionError,
    TransitionContext,
    require_transition,
)
from meta.core.transition_service import TransitionConflict

#: 申请单据类型（tasks.doc_ref_type）
REQUEST_DOC_TYPE = 'person_pii_reveal_request'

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


def request_key(object_type: str, record_id: Any, field: str,
                user_id: Any) -> str:
    """在途申请幂等键（申请人 + 对象 + 记录 + 字段）。"""
    return '%s:%s:%s:%s' % (object_type, record_id, field, user_id)


def create_reveal_request(ds, *, user_id: Any, user_name: str,
                          object_type: str, record_id: int, field: str,
                          purpose_code: str, reason: str) -> Dict[str, Any]:
    """创建（或复用）一条 L4 揭示申请，返回 ``{task_id, created, status}``。"""
    key = request_key(object_type, record_id, field, user_id)
    payload = {
        'object_type': str(object_type),
        'record_id': int(record_id),
        'field': str(field),
        'purpose_code': str(purpose_code),
        'reason': str(reason or ''),
        'applicant_id': str(user_id),
        'applicant_name': str(user_name or ''),
        'applied_at': datetime.now().isoformat(),
    }

    def _factory() -> Dict[str, Any]:
        return {
            'title': 'PII 揭示申请：%s#%s.%s' % (object_type, record_id, field),
            'type': 'approval',
            'status': STATUS_OPEN,
            'priority': 'P1',
            'app_id': '',
            'executor_type': 'human',
            'assign_policy': 'claim',
            'executor_candidates': json.dumps([]),
            'executor_config': json.dumps({
                'completion_mode': 'any',
                'decision_actions': {
                    'approve': PERM_APPROVE,
                    'reject': PERM_APPROVE,
                },
            }),
            'inputs': json.dumps(payload, ensure_ascii=False),
            'doc_ref': str(record_id),
            'doc_ref_type': REQUEST_DOC_TYPE,
            'doc_ref_id': key,
            'created_by': str(user_id),
            'created_at': datetime.now().isoformat(),
        }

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
    return {
        'task_id': task_id,
        'created': created,
        'status': STATUS_OPEN,
        'inputs': payload,
    }


def load_request_task(ds, task_id: Any, tenant_id: int) -> Optional[Dict[str, Any]]:
    """按 ID 读取揭示申请任务；非本租户或非本单据类型返回 None。"""
    rows = ds.query('SELECT * FROM tasks WHERE id = ?', (str(task_id),))
    if not rows:
        return None
    row = rows[0]
    if str(row.get('doc_ref_type') or '') != REQUEST_DOC_TYPE:
        return None
    if (row.get('tenant_id') is not None
            and int(row['tenant_id']) != int(tenant_id)):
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
    outputs = json.dumps(
        {'approved_by' if decision == 'approve' else 'rejected_by': actor,
         'decided_at': now},
        ensure_ascii=False)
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
        )
        result['grant'] = grant
    if not getattr(ds, 'in_transaction', False):
        ds.commit()

    result['ok'] = True
    return result