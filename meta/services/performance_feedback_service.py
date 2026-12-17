# -*- coding: utf-8 -*-
"""HCM B3 绩效反馈服务（performance_feedback_service）。

依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §14.7 / D16 / D37 / §17.3
- 一期不匿名（provider 必填且 provider != subject）；
- ANYTIME 创建即 SUBMITTED（body 必填），提供者本人发起；
- REQUESTED 由 subject 本人 / 其经理 / HR 发起，状态 REQUESTED；提供者 submit / decline；
- REVIEW 仅经理在 MANAGER_EVAL 阶段绑定本评审发起，创建即 SUBMITTED；
- 三档可见性：PUBLIC / MANAGER_ONLY / CONFIDENTIAL（HR 需 read_confidential）。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.performance_score import PerformanceError

FEEDBACK_TABLE = 'performance_feedbacks'
FEEDBACK_OBJECT = 'performance_feedback'
FEEDBACK_TYPES = ('ANYTIME', 'REQUESTED', 'REVIEW')
VISIBILITIES = ('PUBLIC', 'MANAGER_ONLY', 'CONFIDENTIAL')


def _now() -> str:
    from meta.core.coercion import now_str
    return now_str()


def _tenant_scoped_rows(ds, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    return list(tenant_scoped_query(ds, sql, tuple(params or ())))


def _tenant_scoped_one(ds, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_rows(ds, sql, params)
    return rows[0] if rows else None


def _emit(ds, record_id: int, event_type: str, changes: Dict[str, Any]) -> None:
    try:
        from meta.core.change_event_emitter import ChangeEventEmitter
        ChangeEventEmitter(ds, FEEDBACK_OBJECT).emit(int(record_id), event_type, changes)
    except Exception:  # noqa: BLE001
        pass


def _perms(actor: Optional[Dict[str, Any]]) -> Set[str]:
    if not actor:
        return set()
    return {str(p) for p in (actor.get('permissions') or ())}


def _emp_id(actor: Optional[Dict[str, Any]]) -> Optional[int]:
    if not actor:
        return None
    raw = actor.get('employee_id')
    return int(raw) if raw not in (None, '') else None


def load_feedback(ds, feedback_id: Any) -> Optional[Dict[str, Any]]:
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % FEEDBACK_TABLE,
                (int(feedback_id),))


def _must_feedback(ds, feedback_id: Any) -> Dict[str, Any]:
    row = load_feedback(ds, feedback_id)
    if not row:
        raise PerformanceError('PERF_FEEDBACK_NOT_FOUND', '反馈不存在', 404)
    return row


def _assert_distinct(subject: Any, provider: Any) -> None:
    if subject in (None, '') or provider in (None, ''):
        raise PerformanceError('PERF_FEEDBACK_PARTIES_REQUIRED',
                               '反馈对象与提供者必填', 422)
    if str(subject) == str(provider):
        raise PerformanceError('PERF_FEEDBACK_SELF_FORBIDDEN',
                               '反馈提供者不得为反馈对象本人', 422)


def _assert_employee(ds, employee_id: Any, code: str, label: str) -> Dict[str, Any]:
    row = _tenant_scoped_one(ds, 'SELECT * FROM employees WHERE id = ?', (int(employee_id),))
    if not row:
        raise PerformanceError(code, '%s不存在: %s' % (label, employee_id), 422)
    return row


def _is_manager_of(ds, manager_emp_id: Optional[int], employee_id: Any) -> bool:
    if manager_emp_id is None:
        return False
    from meta.services.goal_service import manager_chain_ids
    return int(manager_emp_id) in manager_chain_ids(ds, int(employee_id))


def _visibility(value: Any) -> str:
    visibility = str(value or 'PUBLIC')
    if visibility not in VISIBILITIES:
        raise PerformanceError('PERF_FEEDBACK_VISIBILITY_INVALID',
                               'visibility 非法', 422)
    return visibility


def create_anytime(ds, data: Dict[str, Any],
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = dict(data or {})
    subject = payload.get('subject_employee_id')
    provider = payload.get('provider_employee_id', _emp_id(actor))
    _assert_distinct(subject, provider)
    _assert_employee(ds, subject, 'PERF_FEEDBACK_SUBJECT_INVALID', '反馈对象')
    _assert_employee(ds, provider, 'PERF_FEEDBACK_PROVIDER_INVALID', '提供者')
    if actor is not None and _emp_id(actor) is not None \
            and str(_emp_id(actor)) != str(provider):
        raise PerformanceError('PERF_FORBIDDEN', 'ANYTIME 反馈只能由提供者本人发起', 403)
    body = str(payload.get('body') or '').strip()
    if not body:
        raise PerformanceError('PERF_FEEDBACK_BODY_REQUIRED', '反馈正文必填', 422)
    visibility = _visibility(payload.get('visibility'))
    now = _now()
    with ds.transaction():
        new_id = ds.insert(FEEDBACK_TABLE, {
            'subject_employee_id': int(subject),
            'provider_employee_id': int(provider),
            'review_id': None,
            'feedback_type': 'ANYTIME',
            'status': 'SUBMITTED',
            'visibility': visibility,
            'body': body,
            'submitted_at': now,
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, int(new_id), 'feedback_created', {'feedback_type': 'ANYTIME'})
    return _must_feedback(ds, new_id)


def request_feedback(ds, data: Dict[str, Any],
                     actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = dict(data or {})
    subject = payload.get('subject_employee_id')
    provider = payload.get('provider_employee_id')
    _assert_distinct(subject, provider)
    _assert_employee(ds, subject, 'PERF_FEEDBACK_SUBJECT_INVALID', '反馈对象')
    _assert_employee(ds, provider, 'PERF_FEEDBACK_PROVIDER_INVALID', '提供者')
    if actor is not None:
        emp_id = _emp_id(actor)
        allowed = bool(actor.get('is_hr'))
        if emp_id is not None:
            if str(emp_id) == str(subject):
                allowed = True
            elif _is_manager_of(ds, emp_id, subject):
                allowed = True
        if not allowed:
            raise PerformanceError(
                'PERF_FORBIDDEN', '仅反馈对象本人、其经理或 HR 可发起请求反馈', 403)
    visibility = _visibility(payload.get('visibility'))
    now = _now()
    with ds.transaction():
        new_id = ds.insert(FEEDBACK_TABLE, {
            'subject_employee_id': int(subject),
            'provider_employee_id': int(provider),
            'review_id': None,
            'feedback_type': 'REQUESTED',
            'status': 'REQUESTED',
            'visibility': visibility,
            'body': None,
            'requested_by_user_id': (int(payload['requested_by_user_id'])
                                     if payload.get('requested_by_user_id')
                                     not in (None, '') else
                                     (int(actor.get('user_id'))
                                      if actor and actor.get('user_id') not in (None, '')
                                      else None)),
            'requested_at': now,
            'due_date': payload.get('due_date'),
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, int(new_id), 'feedback_requested', {'subject': int(subject),
                                                  'provider': int(provider)})
    return _must_feedback(ds, new_id)


def create_review_feedback(ds, data: Dict[str, Any],
                           actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = dict(data or {})
    review_id = payload.get('review_id')
    if review_id in (None, ''):
        raise PerformanceError('PERF_REVIEW_REQUIRED', '评审内反馈必须绑定 review_id', 422)
    review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                  (int(review_id),))
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    if str(review.get('status')) != 'MANAGER_EVAL':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '仅 MANAGER_EVAL 阶段可创建评审反馈', 409)
    if actor is not None:
        emp_id = _emp_id(actor)
        is_manager = (emp_id is not None and review.get('manager_employee_id')
                      not in (None, '')
                      and int(review['manager_employee_id']) == emp_id)
        if not (is_manager or actor.get('is_hr')):
            raise PerformanceError('PERF_FORBIDDEN',
                                   '仅经理在 MANAGER_EVAL 阶段可创建评审反馈', 403)
    subject = review['employee_id']
    provider = payload.get('provider_employee_id', _emp_id(actor))
    _assert_distinct(subject, provider)
    _assert_employee(ds, provider, 'PERF_FEEDBACK_PROVIDER_INVALID', '提供者')
    body = str(payload.get('body') or '').strip()
    if not body:
        raise PerformanceError('PERF_FEEDBACK_BODY_REQUIRED', '反馈正文必填', 422)
    visibility = _visibility(payload.get('visibility'))
    now = _now()
    with ds.transaction():
        new_id = ds.insert(FEEDBACK_TABLE, {
            'subject_employee_id': int(subject),
            'provider_employee_id': int(provider),
            'review_id': int(review['id']),
            'feedback_type': 'REVIEW',
            'status': 'SUBMITTED',
            'visibility': visibility,
            'body': body,
            'submitted_at': now,
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, int(new_id), 'feedback_created', {'feedback_type': 'REVIEW',
                                                'review_id': int(review['id'])})
    return _must_feedback(ds, new_id)


def _apply_feedback_state(ds, feedback: Dict[str, Any], action: str,
                          extra_fields: Optional[Dict[str, Any]] = None
                          ) -> Dict[str, Any]:
    from meta.core.state_action import apply_state
    from meta.core.transition_service import TransitionConflict
    try:
        apply_state(ds, FEEDBACK_OBJECT, FEEDBACK_TABLE, action,
                    int(feedback['id']), extra_fields=dict(extra_fields or {}),
                    record=dict(feedback))
    except TransitionConflict as exc:
        raise PerformanceError('PERF_FEEDBACK_INVALID_STATE',
                               '反馈当前状态 %s 不允许 %s'
                               % (feedback.get('status'), action), 409)
    return _must_feedback(ds, feedback['id'])


def submit_feedback(ds, feedback_id: Any, body: str,
                    actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    feedback = _must_feedback(ds, feedback_id)
    if str(feedback.get('status')) != 'REQUESTED':
        raise PerformanceError('PERF_FEEDBACK_INVALID_STATE', '仅已请求反馈可提交', 409)
    if actor is not None and _emp_id(actor) is not None \
            and str(_emp_id(actor)) != str(feedback.get('provider_employee_id')):
        raise PerformanceError('PERF_FORBIDDEN', '仅反馈提供者可提交', 403)
    body_text = str(body or '').strip()
    if not body_text:
        raise PerformanceError('PERF_FEEDBACK_BODY_REQUIRED', '反馈正文必填', 422)
    with ds.transaction():
        updated = _apply_feedback_state(ds, feedback, 'submit', {
            'body': body_text, 'submitted_at': _now()})
    _emit(ds, int(feedback['id']), 'feedback_submitted', {})
    return updated


def decline_feedback(ds, feedback_id: Any, reason: Optional[str] = None,
                     actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    feedback = _must_feedback(ds, feedback_id)
    if str(feedback.get('status')) != 'REQUESTED':
        raise PerformanceError('PERF_FEEDBACK_INVALID_STATE', '仅已请求反馈可拒绝', 409)
    if actor is not None and _emp_id(actor) is not None \
            and str(_emp_id(actor)) != str(feedback.get('provider_employee_id')):
        raise PerformanceError('PERF_FORBIDDEN', '仅反馈提供者可拒绝', 403)
    if not str(reason or '').strip():
        raise PerformanceError('PERF_REASON_REQUIRED', '拒绝反馈必须填写原因', 422)
    with ds.transaction():
        updated = _apply_feedback_state(ds, feedback, 'decline', {
            'decline_reason': str(reason).strip()})
    _emit(ds, int(feedback['id']), 'feedback_declined', {})
    return updated


def serialize_feedback_for(ds, actor: Optional[Dict[str, Any]],
                           feedback: Dict[str, Any]) -> Dict[str, Any]:
    """反馈读取唯一裁剪出口：按可见性 & 角色裁剪，不可读 → 403。"""
    if not actor:
        raise PerformanceError('PERF_FEEDBACK_FORBIDDEN', '无权读取该反馈', 403)
    perm = _perms(actor)
    is_hr = bool(actor.get('is_hr'))
    emp_id = _emp_id(actor)
    visibility = str(feedback.get('visibility') or 'PUBLIC')
    allowed = False
    if emp_id is not None and str(feedback.get('provider_employee_id')) == str(emp_id):
        allowed = True
    if is_hr:
        if visibility == 'CONFIDENTIAL' \
                and 'performance_feedback:read_confidential' not in perm:
            allowed = False
        else:
            allowed = True
    elif emp_id is not None and str(feedback.get('subject_employee_id')) == str(emp_id):
        if visibility == 'PUBLIC':
            allowed = True
    elif emp_id is not None and _is_manager_of(ds, emp_id,
                                               feedback.get('subject_employee_id')):
        if visibility in ('PUBLIC', 'MANAGER_ONLY'):
            allowed = True
    elif actor.get('is_approver') and visibility == 'PUBLIC':
        allowed = True
    if not allowed:
        raise PerformanceError('PERF_FEEDBACK_FORBIDDEN', '无权读取该反馈', 403)
    return dict(feedback)


def list_visible_feedbacks(ds, actor: Optional[Dict[str, Any]],
                           filters: Optional[Dict[str, Any]] = None
                           ) -> List[Dict[str, Any]]:
    spec = filters or {}
    where: List[str] = []
    params: List[Any] = []
    for field in ('subject_employee_id', 'provider_employee_id', 'review_id',
                  'feedback_type', 'status', 'visibility'):
        if spec.get(field) not in (None, ''):
            col = field if field.endswith('_id') or field in (
                'feedback_type', 'status', 'visibility') else field
            where.append('%s = ?' % col)
            value = spec[field]
            if col.endswith('_id'):
                value = int(value)
            params.append(value)
    sql = 'SELECT * FROM %s' % FEEDBACK_TABLE
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY id DESC'
    result: List[Dict[str, Any]] = []
    for row in _tenant_scoped_rows(ds, sql, params):
        try:
            result.append(serialize_feedback_for(ds, actor, row))
        except PerformanceError:
            continue
    return result
