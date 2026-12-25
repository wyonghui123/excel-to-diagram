# -*- coding: utf-8 -*-
"""绩效评审任务投影同步（D5 / §14.8）。

`tasks` 是投影不是事实源：
- 唯一写入口：`sync_review_tasks(review)` / `close_open_review_tasks(review_id)`；
- 幂等键：`type='review', doc_ref_type='performance_review',
  doc_ref_id=str(review.id), task_kind, executor_assignee, origin_key`，
  只复用未终态任务；参与者任务按 `origin_key` 区分 `participant_id`；
- 审批任务经 `ApprovalTaskService.create_task('performance_review', id)`；
- 任务状态变化不反写评审（唯一例外：审批回调 handle_approval）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from meta.core.tenant_sql_guard import tenant_scoped_query

REVIEW_DOC_TYPE = 'performance_review'
TASK_TYPE = 'review'
TERMINAL_TASK_STATUSES = ('done', 'failed', 'cancelled', 'skipped', 'dead')

TASK_KIND_SELF = 'performance_self_eval'
TASK_KIND_MANAGER = 'performance_manager_eval'
TASK_KIND_PARTICIPANT = 'performance_participant_feedback'
TASK_KIND_ACK = 'performance_ack'
TASK_KIND_APPROVAL = 'performance_approval'

_TITLES = {
    TASK_KIND_SELF: '绩效自评：{no}',
    TASK_KIND_MANAGER: '绩效评估：{no}',
    TASK_KIND_PARTICIPANT: '360 反馈：{no}',
    TASK_KIND_ACK: '确认绩效结果：{no}',
}


def _now() -> str:
    from meta.core.coercion import now_str
    return now_str()


def _tenant_scoped_one(ds, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = list(tenant_scoped_query(ds, sql, tuple(params or ())))
    return rows[0] if rows else None


def _tenant_scoped_rows(ds, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    return list(tenant_scoped_query(ds, sql, tuple(params or ())))


def _user_id_of_employee(ds, employee_id: Optional[int]) -> Optional[str]:
    if employee_id in (None, ''):
        return None
    row = _tenant_scoped_one(ds, 'SELECT user_id FROM employees WHERE id = ?', (int(employee_id),))
    if not row:
        return None
    user_id = row.get('user_id')
    return str(user_id) if user_id not in (None, '') else str(employee_id)


def _load_template(ds, template_id: Any) -> Dict[str, Any]:
    row = _tenant_scoped_one(ds, 'SELECT * FROM performance_templates WHERE id = ?',
               (int(template_id),))
    return row or {}


def _open_tasks(ds, review_id: int, include_types: Tuple[str, ...] = (TASK_TYPE,)
                ) -> List[Dict[str, Any]]:
    placeholders = ', '.join('?' for _ in include_types)
    terminal = ', '.join('?' for _ in TERMINAL_TASK_STATUSES)
    return _tenant_scoped_rows(
        ds,
        'SELECT * FROM tasks WHERE doc_ref_type = ? AND doc_ref_id = ? '
        "AND type IN (%s) AND COALESCE(status, '') NOT IN (%s)"
        % (placeholders, terminal),
        (REVIEW_DOC_TYPE, str(review_id)) + tuple(include_types)
        + tuple(TERMINAL_TASK_STATUSES))


def close_open_review_tasks(ds, review_id: int, *, status: str = 'cancelled',
                            reason: str = '', except_kinds: Iterable[str] = (),
                            except_origin_keys: Iterable[str] = (),
                            include_approval: bool = False) -> List[str]:
    """关闭评审未完成任务（CAS 语义：仅未终态）。返回被关闭任务 id 列表。"""
    status = status if status in ('done', 'cancelled') else 'cancelled'
    kinds: Set[str] = {str(k) for k in (except_kinds or ())}
    origins: Set[str] = {str(k) for k in (except_origin_keys or ())}
    task_types: Tuple[str, ...] = (TASK_TYPE, 'approval') if include_approval \
        else (TASK_TYPE,)
    closed: List[str] = []
    now = _now()
    for task in _open_tasks(ds, int(review_id), task_types):
        if task.get('type') == 'approval' and not include_approval:
            continue
        if str(task.get('task_kind') or '') in kinds:
            continue
        if str(task.get('origin_key') or '') in origins:
            continue
        if task.get('id') in (None, ''):
            continue
        ds.update('tasks', task['id'], {
            'status': status,
            'fail_reason': reason or 'review_state_changed',
            'finished_at': now,
            'updated_at': now,
        })
        closed.append(str(task['id']))
    return closed


def _wanted_tasks(ds, review: Dict[str, Any]) -> List[Dict[str, Any]]:
    status = str(review.get('status') or '')
    review_id = int(review['id'])
    review_no = review.get('review_no') or str(review_id)
    template = _load_template(ds, review.get('template_id'))
    wanted: List[Dict[str, Any]] = []

    if status == 'SELF_EVAL':
        assignee = _user_id_of_employee(ds, review.get('employee_id'))
        if assignee:
            wanted.append({
                'task_kind': TASK_KIND_SELF,
                'executor_assignee': assignee,
                'origin_key': 'perf:%d:%s' % (review_id, TASK_KIND_SELF),
                'title': _TITLES[TASK_KIND_SELF].format(no=review_no),
                'inputs': {'review_id': review_id, 'employee_id': review.get('employee_id')},
            })
    elif status == 'MANAGER_EVAL':
        assignee = _user_id_of_employee(ds, review.get('manager_employee_id'))
        if assignee:
            wanted.append({
                'task_kind': TASK_KIND_MANAGER,
                'executor_assignee': assignee,
                'origin_key': 'perf:%d:%s' % (review_id, TASK_KIND_MANAGER),
                'title': _TITLES[TASK_KIND_MANAGER].format(no=review_no),
                'inputs': {'review_id': review_id,
                           'manager_employee_id': review.get('manager_employee_id')},
            })
    elif status == 'PARTICIPANT_FEEDBACK':
        for participant in _tenant_scoped_rows(
                ds,
                'SELECT * FROM performance_review_participants WHERE review_id = ? '
                "AND status IN ('REQUESTED', 'IN_PROGRESS')", (review_id,)):
            assignee = _user_id_of_employee(
                ds, participant.get('participant_employee_id'))
            if not assignee:
                continue
            pid = int(participant['id'])
            wanted.append({
                'task_kind': TASK_KIND_PARTICIPANT,
                'executor_assignee': assignee,
                'origin_key': 'perf:%d:%s:%d' % (review_id, TASK_KIND_PARTICIPANT, pid),
                'title': _TITLES[TASK_KIND_PARTICIPANT].format(no=review_no),
                'inputs': {'review_id': review_id, 'participant_id': pid},
            })
    elif status == 'SHARED':
        if int(template.get('is_employee_ack_required') or 0) == 1:
            assignee = _user_id_of_employee(ds, review.get('employee_id'))
            if assignee:
                wanted.append({
                    'task_kind': TASK_KIND_ACK,
                    'executor_assignee': assignee,
                    'origin_key': 'perf:%d:%s' % (review_id, TASK_KIND_ACK),
                    'title': _TITLES[TASK_KIND_ACK].format(no=review_no),
                    'inputs': {'review_id': review_id,
                               'employee_id': review.get('employee_id')},
                })
    return wanted


def sync_review_tasks(ds, review: Dict[str, Any], *, actor: str = '',
                      create_approval: bool = True) -> Dict[str, Any]:
    """把评审当前状态的待办投影到 tasks（幂等）；返回 {created, reused, closed, approval_task_id}。"""
    review_id = int(review['id'])
    status = str(review.get('status') or '')
    wanted = _wanted_tasks(ds, review)
    wanted_keys = {(w['task_kind'], w['executor_assignee'], w['origin_key'])
                   for w in wanted}

    # 关闭不再需要的普通任务（保留审批任务，审批由 ApprovalTaskService 管）
    closed: List[str] = []
    now = _now()
    for task in _open_tasks(ds, review_id, (TASK_TYPE,)):
        key = (str(task.get('task_kind') or ''),
               str(task.get('executor_assignee') or ''),
               str(task.get('origin_key') or ''))
        if key in wanted_keys:
            continue
        ds.update('tasks', task['id'], {
            'status': 'cancelled',
            'fail_reason': 'review_state_changed',
            'finished_at': now,
            'updated_at': now,
        })
        closed.append(str(task['id']))

    created: List[str] = []
    reused: List[str] = []
    for item in wanted:
        origin_key = item['origin_key']
        # D27：同一评审×任务种类×责任人至多 1 条未完成任务；已终态任务复用原行
        # （重新置 pending），不新增行（避免 tasks(tenant_id, origin_key) 唯一冲突）。
        existing = _tenant_scoped_one(
            ds,
            'SELECT * FROM tasks WHERE doc_ref_type = ? AND doc_ref_id = ? '
            "AND type = ? AND task_kind = ? AND executor_assignee = ? "
            'ORDER BY id DESC LIMIT 1',
            (REVIEW_DOC_TYPE, str(review_id), TASK_TYPE, item['task_kind'],
             item['executor_assignee']))
        payload = {
            'title': item['title'],
            'description': item['title'],
            'inputs': json.dumps(item['inputs'], ensure_ascii=False),
            'updated_at': now,
        }
        if existing:
            if str(existing.get('status') or '') not in TERMINAL_TASK_STATUSES:
                reused.append(str(existing['id']))
                continue
            payload.update({
                'status': 'pending',
                'fail_reason': None,
                'finished_at': None,
            })
            ds.update('tasks', existing['id'], payload)
            created.append(str(existing['id']))
            continue
        task_id = ds.insert('tasks', {
            'title': item['title'],
            'description': item['title'],
            'type': TASK_TYPE,
            'status': 'pending',
            'priority': 'P1',
            'executor_type': 'human',
            'assign_policy': 'direct',
            'doc_ref_type': REVIEW_DOC_TYPE,
            'doc_ref_id': str(review_id),
            'doc_ref': review.get('review_no'),
            'task_kind': item['task_kind'],
            'executor_assignee': item['executor_assignee'],
            'inputs': json.dumps(item['inputs'], ensure_ascii=False),
            'origin_key': origin_key,
            'created_by': actor or '',
            'created_at': now,
            'updated_at': now,
        })
        if task_id:
            created.append(str(task_id))

    approval_task_id = None
    if status == 'PENDING_APPROVAL' and create_approval:
        try:
            from meta.services.approval_task_service import ApprovalTaskService
            approval_task_id = ApprovalTaskService(ds).create_task(
                REVIEW_DOC_TYPE, review_id, actor=str(actor or ''))
            if approval_task_id:
                created.append(str(approval_task_id))
        except Exception:  # noqa: BLE001 - 审批任务失败不阻断主流程（可补建）
            approval_task_id = None

    # 终态（COMPLETED/CANCELLED/DRAFT）关闭未完成的审批任务
    if status in ('COMPLETED', 'CANCELLED', 'DRAFT'):
        try:
            from meta.services.approval_task_service import ApprovalTaskService
            ApprovalTaskService(ds).close_open_tasks(
                REVIEW_DOC_TYPE, review_id,
                status='done' if status == 'COMPLETED' else 'cancelled',
                actor=str(actor or ''))
        except Exception:  # noqa: BLE001
            pass

    return {'created': created, 'reused': reused, 'closed': closed,
            'approval_task_id': approval_task_id}
