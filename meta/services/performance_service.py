# -*- coding: utf-8 -*-
"""HCM B3 绩效评审服务（performance_service）。

依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §5.2 / §14.4–14.5 / §14.8 /
      §15.4–15.8 / §17.1 / §17.3
唯一写入口：
- `_transition_review()`      —— performance_reviews.status（CAS + 事件 + 审计）
- `finalize_review_scores()`  —— calculated_score / overall_score / rating_level_id
- `_set_participant()`        —— performance_review_participants.status
- `serialize_review_for()`    —— 评审读取裁剪矩阵（§15.6）
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.performance_score import (
    PerformanceError, compute_scores, effective_level, validate_manual_input)

REVIEW_TABLE = 'performance_reviews'
REVIEW_OBJECT = 'performance_review'
PARTICIPANT_TABLE = 'performance_review_participants'
ITEM_TABLE = 'performance_review_items'
RATING_TABLE = 'performance_review_ratings'
FEEDBACK_TABLE = 'performance_feedbacks'
SECTION_TABLE = 'performance_template_sections'
TEMPLATE_TABLE = 'performance_templates'

ROLE_SELF = 'SELF'
ROLE_MANAGER = 'MANAGER'
ROLE_PARTICIPANT = 'PARTICIPANT'
PARTICIPANT_ROLES = ('PEER', 'MENTOR', 'CUSTOMER', 'MATRIX_MANAGER')
PARTICIPANT_TERMINAL = ('SUBMITTED', 'DECLINED', 'CANCELLED')
UPSTREAM_REVIEW_STATUSES = ('DRAFT', 'SELF_EVAL', 'MANAGER_EVAL',
                            'PARTICIPANT_FEEDBACK', 'PENDING_APPROVAL', 'SHARED')

#: 分支动作允许的目标状态集合（单目标动作仍以 YAML 声明为准）
REVIEW_ACTION_TARGETS: Dict[str, Tuple[str, ...]] = {
    'start': ('SELF_EVAL', 'MANAGER_EVAL'),
    'submit_self_eval': ('MANAGER_EVAL',),
    'submit_manager_eval': ('PARTICIPANT_FEEDBACK', 'PENDING_APPROVAL',
                            'SHARED', 'COMPLETED'),
    'submit_participant': ('PENDING_APPROVAL', 'SHARED', 'COMPLETED'),
    'approve': ('SHARED', 'COMPLETED'),
    'reject': ('MANAGER_EVAL',),
    'share': ('COMPLETED',),
    'acknowledge': ('COMPLETED',),
    'complete': ('COMPLETED',),
    'cancel': ('CANCELLED',),
    'reopen': ('MANAGER_EVAL',),
}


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
        ChangeEventEmitter(ds, REVIEW_OBJECT).emit(int(record_id), event_type, changes)
    except Exception:  # noqa: BLE001
        pass


def _actor_employee_id(actor: Optional[Dict[str, Any]]) -> Optional[int]:
    if not actor:
        return None
    raw = actor.get('employee_id')
    return int(raw) if raw not in (None, '') else None


def _actor_perms(actor: Optional[Dict[str, Any]]) -> Set[str]:
    if not actor:
        return set()
    return {str(p) for p in (actor.get('permissions') or ())}


def _require_perm(actor: Optional[Dict[str, Any]], perm: str) -> None:
    if actor is None:
        return
    if not (actor.get('is_hr') or perm in _actor_perms(actor)):
        raise PerformanceError('PERF_FORBIDDEN', '缺少权限: %s' % perm, 403)


def load_review(ds, review_id: Any) -> Optional[Dict[str, Any]]:
    return _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                (int(review_id),))


def _must_review(ds, review_id: Any) -> Dict[str, Any]:
    row = load_review(ds, review_id)
    if not row:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    return row


def _template(ds, template_id: Any) -> Dict[str, Any]:
    row = _tenant_scoped_one(ds, 'SELECT * FROM performance_templates WHERE id = ?',
               (int(template_id),))
    if not row:
        raise PerformanceError('PERF_TEMPLATE_NOT_FOUND', '评估模板不存在', 404)
    return row


def _scale_levels(ds, scale_id: Any) -> List[Dict[str, Any]]:
    levels = _tenant_scoped_rows(ds, 'SELECT * FROM rating_scale_levels WHERE scale_id = ? '
                       'ORDER BY score ASC, id ASC', (int(scale_id),))
    if not levels:
        raise PerformanceError('PERF_SCALE_LEVEL_MISSING', '评分量表无可用档位', 422)
    return levels


def _template_scale_levels(ds, template: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _scale_levels(ds, template.get('scale_id'))


# ---------------------------------------------------------------------------
# 状态写入口（唯一）
# ---------------------------------------------------------------------------
def _transition_review(ds, review: Dict[str, Any], action: str, *,
                       to_state: Optional[str] = None,
                       extra_fields: Optional[Dict[str, Any]] = None,
                       reason_code: Optional[str] = None) -> Dict[str, Any]:
    """performance_reviews.status 唯一写入口（CAS + 事件 + 审计）。"""
    from meta.core.state_action import apply_state
    from meta.core.transition_service import TransitionConflict
    from meta.core.transition_engine import load_transitions

    current = str(review.get('status') or '')
    decls = load_transitions().get(REVIEW_OBJECT) or ()
    base = None
    for decl in decls:
        if decl.action == action and current in decl.from_states:
            base = decl
            break
    if base is None:
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '评审当前状态 %s 不允许 %s' % (current, action), 409)
    allowed = REVIEW_ACTION_TARGETS.get(action, (base.to_state,))
    target = to_state or base.to_state
    if target not in allowed:
        raise PerformanceError('PERF_REVIEW_INVALID_TRANSITION',
                               '动作 %s 不允许目标状态 %s' % (action, target), 409)
    try:
        apply_state(ds, REVIEW_OBJECT, REVIEW_TABLE, action, int(review['id']),
                    extra_fields=dict(extra_fields or {}),
                    record=dict(review), reason_code=reason_code,
                    transitions=[replace(base, to_state=target)])
    except TransitionConflict as exc:
        if exc.code == 'E_TRANSITION_NOT_ALLOWED':
            raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                                   '评审当前状态 %s 不允许 %s' % (current, action), 409)
        raise PerformanceError('PERF_REVIEW_INVALID_STATE', str(exc), 409)
    updated = load_review(ds, review['id']) or review
    _emit(ds, int(review['id']), 'review_%s' % action,
          {'status': (current, updated.get('status')),
           'effective_level_id': effective_level(updated)})
    return updated


def _sync_tasks(ds, review_id: Any, actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from meta.services import performance_task_sync as sync
    review = load_review(ds, review_id)
    if not review:
        return {'created': [], 'reused': [], 'closed': []}
    return sync.sync_review_tasks(ds, review,
                                  actor=str((actor or {}).get('user_id') or ''))


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------
def start_review(ds, review_id: Any,
                 actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    review = _must_review(ds, review_id)
    if str(review.get('status')) != 'DRAFT':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE', '仅草稿评审可启动', 409)
    template = _template(ds, review.get('template_id'))
    target = 'SELF_EVAL' if int(template.get('is_self_eval_enabled') or 0) == 1 \
        else 'MANAGER_EVAL'
    with ds.transaction():
        updated = _transition_review(ds, review, 'start', to_state=target)
        _sync_tasks(ds, review['id'], actor)
    return updated


# ---------------------------------------------------------------------------
# 评分 upsert（唯一写 ratings）
# ---------------------------------------------------------------------------
def _validate_levels_in_scale(levels: List[Dict[str, Any]],
                              payload: Iterable[Dict[str, Any]]) -> None:
    valid = {int(lvl['id']) for lvl in levels}
    for entry in payload or ():
        level_id = (entry or {}).get('rating_level_id')
        if level_id in (None, ''):
            continue
        if int(level_id) not in valid:
            raise PerformanceError('PERF_SCALE_LEVEL_INVALID',
                                   '评分档位 %s 不属于模板量表' % level_id, 422)


def upsert_rating(ds, review: Dict[str, Any], item_id: Any, role: str,
                  rater_employee_id: Any, rating_level_id: Any = None,
                  comment: Optional[str] = None,
                  participant_id: Optional[Any] = None) -> int:
    """评分唯一写入口：按 (item, role, COALESCE(participant_id,0)) upsert。"""
    item = _tenant_scoped_one(ds, 'SELECT * FROM performance_review_items WHERE id = ? '
                    'AND review_id = ?', (int(item_id), int(review['id'])))
    if not item:
        raise PerformanceError('PERF_ITEM_NOT_FOUND', '评审项不存在或不属于该评审', 422)
    level_id = int(rating_level_id) if rating_level_id not in (None, '') else None
    pid = int(participant_id) if participant_id not in (None, '') else None
    existing = _tenant_scoped_one(
        ds,
        'SELECT * FROM performance_review_ratings WHERE review_id = ? AND item_id = ? '
        'AND rater_role = ? AND COALESCE(participant_id, 0) = ?',
        (int(review['id']), int(item['id']), role, pid or 0))
    now = _now()
    with ds.transaction():
        if existing:
            ds.update(RATING_TABLE, int(existing['id']), {
                'rating_level_id': level_id,
                'comment': comment,
                'rater_employee_id': int(rater_employee_id),
                'rated_at': now,
                'updated_at': now,
            })
            rating_id = int(existing['id'])
        else:
            rating_id = int(ds.insert(RATING_TABLE, {
                'review_id': int(review['id']),
                'item_id': int(item['id']),
                'rater_role': role,
                'rater_employee_id': int(rater_employee_id),
                'participant_id': pid,
                'rating_level_id': level_id,
                'comment': comment,
                'rated_at': now,
                'created_at': now,
                'updated_at': now,
            }))
    return rating_id


def _load_ratings(ds, review_id: Any) -> List[Dict[str, Any]]:
    return _tenant_scoped_rows(ds, 'SELECT * FROM performance_review_ratings WHERE review_id = ? '
                     'ORDER BY id ASC', (int(review_id),))


def finalize_review_scores(ds, review: Dict[str, Any], calc_method: str,
                           manual_input: Optional[Dict[str, Any]] = None
                           ) -> Dict[str, Any]:
    """分数三件套唯一写入口（内部调 performance_score.compute_scores）。"""
    template = _template(ds, review.get('template_id'))
    levels = _template_scale_levels(ds, template)
    method = str(calc_method or template.get('calc_method') or 'WEIGHTED_AVERAGE')
    if method == 'MANUAL':
        manual = dict(manual_input or {})
        score, level_id = validate_manual_input(
            manual.get('overall_score'), manual.get('rating_level_id'), levels)
        changes = {
            'calculated_score': None,
            'overall_score': float(score),
            'rating_level_id': int(level_id),
            'updated_at': _now(),
        }
        with ds.transaction():
            ds.update(REVIEW_TABLE, int(review['id']), changes)
        result = {
            'calc_method': 'MANUAL',
            'sections': [],
            'raw': None,
            'overall_score': float(score),
            'calculated_score': None,
            'rating_level_id': int(level_id),
        }
        _emit(ds, int(review['id']), 'review_scores_finalized', result)
        return result

    sections = _tenant_scoped_rows(ds, 'SELECT * FROM performance_template_sections '
                         'WHERE template_id = ? ORDER BY sort_order ASC, id ASC',
                     (int(review['template_id']),))
    items = _tenant_scoped_rows(ds, 'SELECT * FROM performance_review_items WHERE review_id = ? '
                      'ORDER BY id ASC', (int(review['id']),))
    ratings = _load_ratings(ds, review['id'])
    tpl_for_calc = {
        'calc_method': 'WEIGHTED_AVERAGE',
        'scale_levels': levels,
    }
    result = compute_scores(tpl_for_calc, sections, items, ratings,
                            manager_employee_id=review.get('manager_employee_id'))
    changes = {
        'calculated_score': result['calculated_score'],
        'overall_score': result['overall_score'],
        'rating_level_id': result['rating_level_id'],
        'updated_at': _now(),
    }
    with ds.transaction():
        ds.update(REVIEW_TABLE, int(review['id']), changes)
    _emit(ds, int(review['id']), 'review_scores_finalized', {
        'calculated_score': result['calculated_score'],
        'overall_score': result['overall_score'],
        'rating_level_id': result['rating_level_id'],
    })
    return result


# ---------------------------------------------------------------------------
# 自评
# ---------------------------------------------------------------------------
def submit_self_eval(ds, review_id: Any, ratings: Iterable[Dict[str, Any]],
                     actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    review = _must_review(ds, review_id)
    if str(review.get('status')) != 'SELF_EVAL':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '仅自评阶段可提交自评', 409)
    emp_id = _actor_employee_id(actor)
    if actor is not None and emp_id is not None and emp_id != int(review['employee_id']):
        if not (actor.get('is_hr') or 'performance_review:update' in _actor_perms(actor)):
            raise PerformanceError('PERF_FORBIDDEN', '仅评审员工本人可提交自评', 403)
    template = _template(ds, review.get('template_id'))
    levels = _template_scale_levels(ds, template)
    payload = list(ratings or ())
    _validate_levels_in_scale(levels, payload)
    with ds.transaction():
        for entry in payload:
            entry = entry or {}
            upsert_rating(ds, review, entry.get('item_id'), ROLE_SELF,
                          review['employee_id'], entry.get('rating_level_id'),
                          entry.get('comment'))
        updated = _transition_review(ds, review, 'submit_self_eval',
                                     extra_fields={'self_submitted_at': _now()})
        _sync_tasks(ds, review['id'], actor)
    return updated


# ---------------------------------------------------------------------------
# 360 参与者
# ---------------------------------------------------------------------------
def _set_participant(ds, participant: Dict[str, Any], action: str,
                     extra_fields: Optional[Dict[str, Any]] = None
                     ) -> Dict[str, Any]:
    """participants.status 唯一写入口。"""
    from meta.core.state_action import apply_state
    from meta.core.transition_service import TransitionConflict
    try:
        apply_state(ds, 'performance_review_participant', PARTICIPANT_TABLE,
                    action, int(participant['id']),
                    extra_fields=dict(extra_fields or {}),
                    record=dict(participant))
    except TransitionConflict as exc:
        raise PerformanceError('PERF_PARTICIPANT_INVALID_STATE',
                               '参与者当前状态 %s 不允许 %s'
                               % (participant.get('status'), action), 409)
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PARTICIPANT_TABLE,
                (int(participant['id']),)) or participant


def _is_review_manager(review: Dict[str, Any], actor: Optional[Dict[str, Any]]) -> bool:
    if not actor:
        return False
    emp_id = _actor_employee_id(actor)
    manager = review.get('manager_employee_id')
    return (emp_id is not None and manager not in (None, '')
            and int(manager) == emp_id)


def _allow_manager_action(review: Dict[str, Any], actor: Optional[Dict[str, Any]],
                          perm: str) -> None:
    if actor is None:
        return
    if _is_review_manager(review, actor) or actor.get('is_hr') \
            or perm in _actor_perms(actor):
        return
    raise PerformanceError('PERF_FORBIDDEN', '缺少权限: %s' % perm, 403)


def add_participant(ds, review_id: Any, data: Dict[str, Any],
                    actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    review = _must_review(ds, review_id)
    if str(review.get('status')) != 'MANAGER_EVAL':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '仅 MANAGER_EVAL 阶段可添加参与者', 409)
    _allow_manager_action(review, actor, 'performance_review:request_participant')
    template = _template(ds, review.get('template_id'))
    if int(template.get('is_participant_enabled') or 0) != 1:
        raise PerformanceError('PERF_PARTICIPANTS_DISABLED',
                               '模板未启用 360 参与者反馈', 422)
    payload = dict(data or {})
    participant_emp = payload.get('participant_employee_id')
    if participant_emp in (None, ''):
        raise PerformanceError('PERF_PARTICIPANT_REQUIRED', '参与者员工必填', 422)
    participant_emp = int(participant_emp)
    if participant_emp == int(review['employee_id']):
        raise PerformanceError('PERF_PARTICIPANT_SELF',
                               '参与者不得为评审对象本人', 422)
    emp = _tenant_scoped_one(ds, 'SELECT * FROM employees WHERE id = ?', (participant_emp,))
    if not emp:
        raise PerformanceError('PERF_PARTICIPANT_INVALID', '参与者员工不存在', 422)
    role_code = str(payload.get('role_code') or 'PEER')
    if role_code not in PARTICIPANT_ROLES:
        raise PerformanceError('PERF_PARTICIPANT_ROLE_INVALID',
                               '参与者角色非法', 422)
    existing = _tenant_scoped_one(ds, 'SELECT * FROM performance_review_participants '
                        'WHERE review_id = ? AND participant_employee_id = ? '
                        'AND role_code = ?',
                    (int(review['id']), participant_emp, role_code))
    if existing and str(existing.get('status')) != 'CANCELLED':
        return existing
    now = _now()
    with ds.transaction():
        if existing:
            # 重新邀请已取消的参与者
            ds.update(PARTICIPANT_TABLE, int(existing['id']), {
                'status': 'REQUESTED', 'requested_at': now, 'due_at': payload.get('due_at'),
                'updated_at': now,
            })
            pid = int(existing['id'])
        else:
            pid = int(ds.insert(PARTICIPANT_TABLE, {
                'review_id': int(review['id']),
                'participant_employee_id': participant_emp,
                'role_code': role_code,
                'status': 'REQUESTED',
                'requested_at': now,
                'due_at': payload.get('due_at'),
                'created_at': now,
                'updated_at': now,
            }))
        _sync_tasks(ds, review['id'], actor)
    _emit(ds, int(review['id']), 'review_participant_added',
          {'participant_id': pid, 'employee_id': participant_emp,
           'role_code': role_code})
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PARTICIPANT_TABLE, (pid,)) \
        or {'id': pid}


def _all_participants_closed(ds, review_id: Any) -> bool:
    rows = _tenant_scoped_rows(ds, 'SELECT status FROM performance_review_participants '
                     'WHERE review_id = ?', (int(review_id),))
    if not rows:
        return True
    return all(str(r.get('status')) in PARTICIPANT_TERMINAL for r in rows)


def _post_review_target(template: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    now = _now()
    if int(template.get('is_approval_required') or 0) == 1:
        return 'PENDING_APPROVAL', {}
    if int(template.get('is_employee_ack_required') or 0) == 1:
        return 'SHARED', {'shared_at': now}
    return 'COMPLETED', {'shared_at': now, 'acknowledged_at': now,
                         'completed_at': now}


def _advance_from_participant_feedback(ds, review: Dict[str, Any],
                                       actor: Optional[Dict[str, Any]],
                                       action: str) -> Dict[str, Any]:
    template = _template(ds, review.get('template_id'))
    target, extra = _post_review_target(template)
    updated = _transition_review(ds, review, action, to_state=target,
                                 extra_fields=extra)
    _sync_tasks(ds, review['id'], actor)
    return updated


def submit_participant_feedback(ds, participant_id: Any,
                                ratings: Iterable[Dict[str, Any]],
                                actor: Optional[Dict[str, Any]] = None
                                ) -> Dict[str, Any]:
    participant = _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PARTICIPANT_TABLE,
                       (int(participant_id),))
    if not participant:
        raise PerformanceError('PERF_PARTICIPANT_NOT_FOUND', '参与者记录不存在', 404)
    if str(participant.get('status')) not in ('REQUESTED', 'IN_PROGRESS'):
        raise PerformanceError('PERF_PARTICIPANT_INVALID_STATE',
                               '参与者当前状态不可提交反馈', 409)
    review = _must_review(ds, participant['review_id'])
    if str(review.get('status')) not in ('MANAGER_EVAL', 'PARTICIPANT_FEEDBACK'):
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '评审当前状态不接受参与者反馈', 409)
    emp_id = _actor_employee_id(actor)
    if actor is not None and emp_id is not None \
            and emp_id != int(participant['participant_employee_id']):
        raise PerformanceError('PERF_FORBIDDEN', '仅参与者本人可提交反馈', 403)
    template = _template(ds, review.get('template_id'))
    levels = _template_scale_levels(ds, template)
    payload = list(ratings or ())
    _validate_levels_in_scale(levels, payload)
    with ds.transaction():
        for entry in payload:
            entry = entry or {}
            if not entry.get('comment') and entry.get('rating_level_id') in (None, ''):
                continue
            upsert_rating(ds, review, entry.get('item_id'), ROLE_PARTICIPANT,
                          participant['participant_employee_id'],
                          entry.get('rating_level_id'), entry.get('comment'),
                          participant_id=participant['id'])
        _set_participant(ds, participant, 'submit',
                         {'submitted_at': _now()})
        updated = review
        if str(review.get('status')) == 'PARTICIPANT_FEEDBACK' \
                and _all_participants_closed(ds, review['id']):
            updated = _advance_from_participant_feedback(
                ds, review, actor, 'submit_participant')
    return updated


def decline_participant(ds, participant_id: Any, reason: Optional[str] = None,
                        actor: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
    participant = _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PARTICIPANT_TABLE,
                       (int(participant_id),))
    if not participant:
        raise PerformanceError('PERF_PARTICIPANT_NOT_FOUND', '参与者记录不存在', 404)
    if str(participant.get('status')) not in ('REQUESTED', 'IN_PROGRESS'):
        raise PerformanceError('PERF_PARTICIPANT_INVALID_STATE',
                               '参与者当前状态不可拒绝', 409)
    emp_id = _actor_employee_id(actor)
    if actor is not None and emp_id is not None \
            and emp_id != int(participant['participant_employee_id']):
        raise PerformanceError('PERF_FORBIDDEN', '仅参与者本人可拒绝反馈', 403)
    review = _must_review(ds, participant['review_id'])
    with ds.transaction():
        updated_participant = _set_participant(
            ds, participant, 'decline',
            {'decline_reason': reason, 'updated_at': _now()})
        updated = review
        if str(review.get('status')) == 'PARTICIPANT_FEEDBACK' \
                and _all_participants_closed(ds, review['id']):
            updated = _advance_from_participant_feedback(
                ds, review, actor, 'submit_participant')
        else:
            _sync_tasks(ds, review['id'], actor)
    updated = dict(updated)
    updated['participant'] = updated_participant
    return updated


def cancel_participant(ds, participant_id: Any, reason: Optional[str] = None,
                       actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    participant = _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PARTICIPANT_TABLE,
                       (int(participant_id),))
    if not participant:
        raise PerformanceError('PERF_PARTICIPANT_NOT_FOUND', '参与者记录不存在', 404)
    review = _must_review(ds, participant['review_id'])
    if str(review.get('status')) not in ('SELF_EVAL', 'MANAGER_EVAL'):
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '仅 SELF_EVAL/MANAGER_EVAL 阶段可取消参与者', 409)
    _allow_manager_action(review, actor, 'performance_review:request_participant')
    with ds.transaction():
        _set_participant(ds, participant, 'cancel',
                         {'decline_reason': reason, 'updated_at': _now()})
        _sync_tasks(ds, review['id'], actor)
    return _must_review(ds, review['id'])


# ---------------------------------------------------------------------------
# 经理评估
# ---------------------------------------------------------------------------
def _validate_manager_required(ds, review: Dict[str, Any],
                               ratings_payload: List[Dict[str, Any]]) -> None:
    sections = _tenant_scoped_rows(ds, 'SELECT * FROM performance_template_sections '
                         'WHERE template_id = ? ORDER BY sort_order ASC, id ASC',
                     (int(review['template_id']),))
    items = _tenant_scoped_rows(ds, 'SELECT * FROM performance_review_items WHERE review_id = ?',
                  (int(review['id']),))
    items_by_section: Dict[int, List[Dict[str, Any]]] = {}
    for item in items:
        items_by_section.setdefault(int(item['section_id']), []).append(item)
    provided = {}
    for entry in ratings_payload:
        entry = entry or {}
        if entry.get('item_id') in (None, '') or entry.get('rating_level_id') in (None, ''):
            continue
        provided[int(entry['item_id'])] = entry
    for section in sections:
        if str(section.get('section_type')) == 'SUMMARY':
            continue
        if int(section.get('is_required') or 0) != 1:
            continue
        section_items = items_by_section.get(int(section['id']), [])
        if not section_items:
            continue  # D33：必填分区 0 item 不阻塞
        for item in section_items:
            if int(item['id']) not in provided:
                raise PerformanceError(
                    'PERF_MANAGER_RATING_REQUIRED',
                    '必填分区「%s」的评审项「%s」缺少经理评分'
                    % (section.get('name'), item.get('title_snapshot')), 422)


def submit_manager_eval(ds, review_id: Any, ratings: Iterable[Dict[str, Any]],
                        actor: Optional[Dict[str, Any]] = None,
                        manual_input: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
    review = _must_review(ds, review_id)
    if str(review.get('status')) != 'MANAGER_EVAL':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '仅经理评估阶段可提交经理评估', 409)
    _allow_manager_action(review, actor, 'performance_review:submit_manager')
    template = _template(ds, review.get('template_id'))
    levels = _template_scale_levels(ds, template)
    payload = list(ratings or ())
    _validate_levels_in_scale(levels, payload)
    _validate_manager_required(ds, review, payload)
    manager_emp = review.get('manager_employee_id')
    if manager_emp in (None, ''):
        raise PerformanceError('PERF_MANAGER_REQUIRED', '评审缺少直属经理快照', 422)
    calc_method = str(template.get('calc_method') or 'WEIGHTED_AVERAGE')
    now = _now()
    with ds.transaction():
        for entry in payload:
            entry = entry or {}
            if entry.get('item_id') in (None, ''):
                continue
            if (entry.get('rating_level_id') in (None, '')
                    and not entry.get('comment')):
                continue
            upsert_rating(ds, review, entry.get('item_id'), ROLE_MANAGER,
                          manager_emp, entry.get('rating_level_id'),
                          entry.get('comment'))
        review = load_review(ds, review['id']) or review
        finalize_review_scores(ds, review, calc_method, manual_input)
        review = load_review(ds, review['id']) or review
        open_participants = _tenant_scoped_rows(
            ds, 'SELECT id FROM performance_review_participants WHERE review_id = ? '
                "AND status IN ('REQUESTED', 'IN_PROGRESS')", (int(review['id']),))
        extra: Dict[str, Any] = {'manager_submitted_at': now}
        if open_participants and int(template.get('is_participant_enabled') or 0) == 1:
            target = 'PARTICIPANT_FEEDBACK'
        else:
            target, extra_post = _post_review_target(template)
            extra.update(extra_post)
        updated = _transition_review(ds, review, 'submit_manager_eval',
                                     to_state=target, extra_fields=extra)
        _sync_tasks(ds, review['id'], actor)
    return updated


# ---------------------------------------------------------------------------
# 审批回调 / 员工确认
# ---------------------------------------------------------------------------
def handle_approval(ds, review_id: Any, decision: str,
                    actor: Optional[Dict[str, Any]] = None,
                    comment: Optional[str] = None) -> Dict[str, Any]:
    decision = str(decision or '').lower()
    if decision not in ('approve', 'reject'):
        raise PerformanceError('PERF_APPROVAL_DECISION_INVALID',
                               '审批决定必须为 approve / reject', 422)
    review = _must_review(ds, review_id)
    current = str(review.get('status'))
    if current != 'PENDING_APPROVAL':
        if current in ('SHARED', 'COMPLETED') and decision == 'approve':
            return review  # 幂等重放
        raise PerformanceError('PERF_REVIEW_INVALID_STATE',
                               '评审当前状态 %s 不接受审批回调' % current, 409)
    template = _template(ds, review.get('template_id'))
    with ds.transaction():
        if decision == 'approve':
            target, extra = _post_review_target(template)
            # 审批通过后：若仍需员工确认 → SHARED；否则 COMPLETED
            if int(template.get('is_approval_required') or 0) == 1:
                if int(template.get('is_employee_ack_required') or 0) == 1:
                    target = 'SHARED'
                    extra = {'shared_at': _now()}
                else:
                    target = 'COMPLETED'
                    extra = {'shared_at': _now(), 'acknowledged_at': _now(),
                             'completed_at': _now()}
            updated = _transition_review(ds, review, 'approve',
                                         to_state=target, extra_fields=extra)
        else:
            updated = _transition_review(
                ds, review, 'reject', to_state='MANAGER_EVAL',
                extra_fields={'manager_submitted_at': None})
        try:
            from meta.services.approval_task_service import ApprovalTaskService
            ApprovalTaskService(ds).close_open_tasks(
                REVIEW_OBJECT, int(review['id']),
                status='done' if decision == 'approve' else 'cancelled',
                actor=str((actor or {}).get('user_id') or ''))
        except Exception:  # noqa: BLE001
            pass
        _sync_tasks(ds, review['id'], actor)
    return updated


def acknowledge(ds, review_id: Any,
                actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    review = _must_review(ds, review_id)
    if str(review.get('status')) != 'SHARED':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE', '仅已共享评审可确认', 409)
    if actor is not None:
        emp_id = _actor_employee_id(actor)
        allowed = (actor.get('is_hr')
                   or 'performance_review:acknowledge' in _actor_perms(actor)
                   or (emp_id is not None
                       and emp_id == int(review['employee_id'])))
        if not allowed:
            raise PerformanceError('PERF_FORBIDDEN', '仅评审员工本人可确认', 403)
    now = _now()
    with ds.transaction():
        updated = _transition_review(
            ds, review, 'acknowledge', to_state='COMPLETED',
            extra_fields={'acknowledged_at': now, 'completed_at': now})
        _sync_tasks(ds, review['id'], actor)
    return updated


# ---------------------------------------------------------------------------
# 取消 / 重开 / 转移经理 / 覆盖分数
# ---------------------------------------------------------------------------
def cancel_review(ds, review_id: Any, reason: Optional[str] = None,
                  actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not str(reason or '').strip():
        raise PerformanceError('PERF_REASON_REQUIRED', '取消评审必须填写原因', 422)
    review = _must_review(ds, review_id)
    _require_perm(actor, 'performance_review:cancel')
    with ds.transaction():
        updated = _transition_review(
            ds, review, 'cancel', to_state='CANCELLED',
            extra_fields={'cancelled_at': _now(), 'cancel_reason': str(reason).strip()})
        from meta.services import performance_task_sync as sync
        sync.close_open_review_tasks(ds, int(review['id']), status='cancelled',
                                     reason='review_cancelled', include_approval=True)
        _sync_tasks(ds, review['id'], actor)
    return updated


def reopen_review(ds, review_id: Any, reason: Optional[str] = None,
                  actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not str(reason or '').strip():
        raise PerformanceError('PERF_REASON_REQUIRED', '重开评审必须填写原因', 422)
    review = _must_review(ds, review_id)
    _require_perm(actor, 'performance_review:reopen')
    with ds.transaction():
        updated = _transition_review(
            ds, review, 'reopen', to_state='MANAGER_EVAL',
            extra_fields={
                'completed_at': None,
                'shared_at': None,
                'acknowledged_at': None,
                'manager_submitted_at': None,
                'calibrated_level_id': None,
                'cancel_reason': str(reason).strip(),
            })
        from meta.services import performance_task_sync as sync
        sync.close_open_review_tasks(ds, int(review['id']), status='cancelled',
                                     reason='review_reopened', include_approval=True)
        _sync_tasks(ds, review['id'], actor)
    return updated


def transfer_manager(ds, review_id: Any, new_manager_employee_id: Any,
                     actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    review = _must_review(ds, review_id)
    if str(review.get('status')) == 'CANCELLED':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE', '已取消评审不可转移经理', 409)
    _require_perm(actor, 'performance_review:transfer_manager')
    if new_manager_employee_id in (None, ''):
        raise PerformanceError('PERF_MANAGER_INVALID', '新经理必填', 422)
    new_manager = int(new_manager_employee_id)
    manager = _tenant_scoped_one(ds, 'SELECT * FROM employees WHERE id = ?', (new_manager,))
    if not manager or str(manager.get('status')) != 'active':
        raise PerformanceError('PERF_MANAGER_INVALID', '新经理不存在或未启用', 422)
    old_manager = review.get('manager_employee_id')
    if old_manager not in (None, '') and int(old_manager) == new_manager:
        return review  # 无变化幂等
    with ds.transaction():
        ds.update(REVIEW_TABLE, int(review['id']), {
            'manager_employee_id': new_manager,
            'updated_at': _now(),
        })
        # 关闭原经理未完成任务，按新状态为新经理重建
        from meta.services import performance_task_sync as sync
        current_status = str(review.get('status'))
        if current_status in ('MANAGER_EVAL', 'SELF_EVAL'):
            # SELF_EVAL 阶段仅当自评完成后才建经理任务（由 sync 按状态判断）
            pass
        _sync_tasks(ds, review['id'], actor)
    _emit(ds, int(review['id']), 'review_manager_transferred',
          {'from': old_manager, 'to': new_manager})
    return _must_review(ds, review['id'])


def override_score(ds, review_id: Any, override_reason: Optional[str] = None,
                   *, overall_score: Any = None, rating_level_id: Any = None,
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not str(override_reason or '').strip():
        raise PerformanceError('PERF_REASON_REQUIRED', '覆盖评分必须填写原因', 422)
    review = _must_review(ds, review_id)
    if str(review.get('status')) == 'CANCELLED':
        raise PerformanceError('PERF_REVIEW_INVALID_STATE', '已取消评审不可覆盖分数', 409)
    _require_perm(actor, 'performance_review:override_score')
    if review.get('manager_submitted_at') in (None, ''):
        raise PerformanceError('PERF_MANAGER_NOT_SUBMITTED',
                               '经理尚未提交评估，不可覆盖分数', 409)
    template = _template(ds, review.get('template_id'))
    levels = _template_scale_levels(ds, template)
    score, level_id = validate_manual_input(overall_score, rating_level_id, levels)
    before = {'overall_score': review.get('overall_score'),
              'rating_level_id': review.get('rating_level_id')}
    with ds.transaction():
        ds.update(REVIEW_TABLE, int(review['id']), {
            'overall_score': float(score),
            'rating_level_id': int(level_id),
            'override_reason': str(override_reason).strip(),
            'updated_at': _now(),
        })
    _emit(ds, int(review['id']), 'review_score_overridden', {
        'before': before,
        'after': {'overall_score': float(score), 'rating_level_id': int(level_id)},
        'reason': str(override_reason).strip(),
        'calculated_score': review.get('calculated_score'),
    })
    return _must_review(ds, review['id'])


# ---------------------------------------------------------------------------
# 读取裁剪（§15.6）
# ---------------------------------------------------------------------------
def _review_roles(ds, actor: Optional[Dict[str, Any]],
                  review: Dict[str, Any]) -> Set[str]:
    roles: Set[str] = set()
    if not actor:
        return roles
    emp_id = _actor_employee_id(actor)
    perms = _actor_perms(actor)
    if actor.get('is_hr'):
        roles.add('hr')
    if actor.get('is_calibrator') or 'calibration_session:manage' in perms:
        roles.add('calibrator')
    if actor.get('is_approver'):
        roles.add('approver')
    if emp_id is not None:
        if int(review['employee_id']) == emp_id:
            roles.add('employee')
        if review.get('manager_employee_id') not in (None, '') \
                and int(review['manager_employee_id']) == emp_id:
            roles.add('manager')
        participant = _tenant_scoped_one(
            ds, 'SELECT id FROM performance_review_participants WHERE review_id = ? '
                'AND participant_employee_id = ? AND status != ?',
            (int(review['id']), emp_id, 'CANCELLED'))
        if participant:
            roles.add('participant')
    return roles


def _can_view_review(roles: Set[str], review: Dict[str, Any],
                     actor: Optional[Dict[str, Any]]) -> bool:
    if 'hr' in roles:
        org_ids = (actor or {}).get('hr_org_ids') or (actor or {}).get('org_ids')
        if org_ids is None:
            return True
        goal_org = review.get('org_id')
        return goal_org in (None, '') or int(goal_org) in {int(o) for o in org_ids}
    if roles & {'employee', 'manager', 'approver', 'calibrator'}:
        return True
    if 'participant' in roles:
        return True
    return False


def serialize_review_for(ds, actor: Optional[Dict[str, Any]],
                         review: Dict[str, Any]) -> Dict[str, Any]:
    """评审详情唯一裁剪出口（§15.6）。无任何角色 → 403。"""
    roles = _review_roles(ds, actor, review)
    if not roles or not _can_view_review(roles, review, actor):
        raise PerformanceError('PERF_REVIEW_FORBIDDEN', '无权读取该评审', 403)
    status = str(review.get('status') or '')
    shared = status in ('SHARED', 'COMPLETED')
    data: Dict[str, Any] = {
        'id': review.get('id'),
        'review_no': review.get('review_no'),
        'cycle_id': review.get('cycle_id'),
        'template_id': review.get('template_id'),
        'employee_id': review.get('employee_id'),
        'status': status,
    }
    if 'participant' in roles and not (roles & {'employee', 'manager', 'approver',
                                                'calibrator', 'hr'}):
        data['org_id'] = review.get('org_id')
        items = _tenant_scoped_rows(ds, 'SELECT * FROM performance_review_items WHERE review_id = ? '
                          'ORDER BY sort_order ASC, id ASC', (int(review['id']),))
        ratings = _load_ratings(ds, review['id'])
        mine = [r for r in ratings
                if r.get('rater_role') == ROLE_PARTICIPANT
                and str(r.get('rater_employee_id'))
                == str((actor or {}).get('employee_id'))]
        data['items'] = items
        data['ratings'] = mine
        return data

    data.update({
        'org_id': review.get('org_id'),
        'position_id': review.get('position_id'),
        'manager_employee_id': review.get('manager_employee_id'),
        'self_submitted_at': review.get('self_submitted_at'),
        'manager_submitted_at': review.get('manager_submitted_at'),
        'shared_at': review.get('shared_at'),
        'acknowledged_at': review.get('acknowledged_at'),
        'completed_at': review.get('completed_at'),
        'cancelled_at': review.get('cancelled_at'),
        'created_at': review.get('created_at'),
        'updated_at': review.get('updated_at'),
    })

    sections = {int(s['id']): s for s in _tenant_scoped_rows(
        ds, 'SELECT * FROM performance_template_sections WHERE template_id = ?',
        (int(review['template_id']),))}
    items = _tenant_scoped_rows(ds, 'SELECT * FROM performance_review_items WHERE review_id = ? '
                      'ORDER BY sort_order ASC, id ASC', (int(review['id']),))
    data['items'] = items
    ratings = _load_ratings(ds, review['id'])

    is_hr = 'hr' in roles
    is_manager = 'manager' in roles
    is_approver = 'approver' in roles
    is_calibrator = 'calibrator' in roles
    is_employee = 'employee' in roles

    visible_ratings: List[Dict[str, Any]] = []
    for rating in ratings:
        role = rating.get('rater_role')
        sec_id = _item_section(items, rating.get('item_id'))
        section = sections.get(int(sec_id), {}) if sec_id not in (None, '') else {}
        if role == ROLE_SELF:
            if is_employee or is_manager or is_approver or is_hr:
                visible_ratings.append(rating)
        elif role == ROLE_MANAGER:
            if is_manager or is_approver or is_hr:
                visible_ratings.append(rating)
            elif is_employee and shared:
                if int(section.get('is_visible_to_employee') or 0) == 1:
                    visible_ratings.append(rating)
        elif role == ROLE_PARTICIPANT:
            if is_manager or is_approver or is_hr:
                visible_ratings.append(rating)
            elif 'participant' in roles:
                emp_id = _actor_employee_id(actor)
                if emp_id is not None and str(rating.get('rater_employee_id')) == str(emp_id):
                    visible_ratings.append(rating)
    data['ratings'] = visible_ratings
    template_row = _template(ds, review.get('template_id'))
    data['scale_levels'] = [
        {'id': lvl.get('id'), 'score': lvl.get('score'),
         'label': lvl.get('label'), 'band_code': lvl.get('band_code')}
        for lvl in _template_scale_levels(ds, template_row)
    ]

    if is_manager or is_approver or is_calibrator or is_hr:
        data['calculated_score'] = review.get('calculated_score')
        data['overall_score'] = review.get('overall_score')
        data['rating_level_id'] = review.get('rating_level_id')
    elif is_employee and shared:
        data['overall_score'] = review.get('overall_score')

    if is_calibrator or is_hr:
        data['calibrated_level_id'] = review.get('calibrated_level_id')
        data['override_reason'] = review.get('override_reason')

    if (is_employee and shared) or (is_manager and status == 'COMPLETED') \
            or (is_approver and shared) or is_calibrator or is_hr:
        data['effective_level_id'] = effective_level(review)

    # 反馈裁剪
    feedbacks = _tenant_scoped_rows(ds, 'SELECT * FROM performance_feedbacks WHERE review_id = ?',
                      (int(review['id']),))
    allowed_feedbacks: List[Dict[str, Any]] = []
    for fb in feedbacks:
        visibility = str(fb.get('visibility') or 'PUBLIC')
        if is_hr:
            if visibility == 'CONFIDENTIAL' and 'performance_feedback:read_confidential' \
                    not in _actor_perms(actor):
                continue
            allowed_feedbacks.append(fb)
        elif is_manager and visibility in ('PUBLIC', 'MANAGER_ONLY'):
            allowed_feedbacks.append(fb)
        elif (is_employee or is_approver) and visibility == 'PUBLIC':
            allowed_feedbacks.append(fb)
    data['feedbacks'] = allowed_feedbacks
    return data


def _item_section(items: List[Dict[str, Any]], item_id: Any) -> Any:
    for item in items:
        if str(item.get('id')) == str(item_id):
            return item.get('section_id')
    return None


def get_results(ds, actor: Optional[Dict[str, Any]] = None, *,
                cycle_id: Any = None, employee_id: Any = None,
                require_permission: bool = True) -> List[Dict[str, Any]]:
    """只读结果契约（D23）：仅 COMPLETED 评审，effective_level_id 现算不落列。"""
    if require_permission and actor is not None:
        if 'performance_result:read' not in _actor_perms(actor) \
                and not actor.get('is_hr'):
            raise PerformanceError('PERF_FORBIDDEN',
                                   '缺少权限: performance_result:read', 403)
    where = ["status = 'COMPLETED'"]
    params: List[Any] = []
    if cycle_id not in (None, ''):
        where.append('cycle_id = ?')
        params.append(int(cycle_id))
    if employee_id not in (None, ''):
        where.append('employee_id = ?')
        params.append(int(employee_id))
    rows = _tenant_scoped_rows(ds, 'SELECT * FROM performance_reviews WHERE %s ORDER BY '
                     'completed_at ASC, id ASC' % ' AND '.join(where), params)
    result: List[Dict[str, Any]] = []
    for row in rows:
        result.append({
            'review_id': row.get('id'),
            'employee_id': row.get('employee_id'),
            'cycle_id': row.get('cycle_id'),
            'overall_score': row.get('overall_score'),
            'effective_level_id': effective_level(row),
            'calibrated_level_id': row.get('calibrated_level_id'),
            'rating_level_id': row.get('rating_level_id'),
            'completed_at': row.get('completed_at'),
        })
    return result
