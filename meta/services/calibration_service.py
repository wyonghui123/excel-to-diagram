# -*- coding: utf-8 -*-
"""HCM B3 绩效校准服务（calibration_service）。

依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §14.6 / D13 / D35 / D36 / §17.1
- `calibration_placements` 是校准事实源（SUBMITTED 后只读）；
- `reviews.calibrated_level_id` 是投影缓存，唯一写者 = `submit_session()`
  （单事务回写最近一次 SUBMITTED 场次的 COALESCE(calibrated, original)）；
- 仅 `axis_mode=PERFORMANCE` 可打开；改档必填 reason；不改评分/评级/总分。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.performance_score import PerformanceError, effective_level

SESSION_TABLE = 'calibration_sessions'
PLACEMENT_TABLE = 'calibration_placements'
SESSION_OBJECT = 'calibration_session'
ELIGIBLE_SQL = (
    "manager_submitted_at IS NOT NULL AND completed_at IS NULL "
    "AND status != 'CANCELLED'")


def _now() -> str:
    from meta.core.coercion import now_str
    return now_str()


def _tenant_scoped_rows(ds, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    return list(tenant_scoped_query(ds, sql, tuple(params or ())))


def _tenant_scoped_one(ds, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_rows(ds, sql, params)
    return rows[0] if rows else None


def _emit(ds, object_type: str, record_id: int, event_type: str,
          changes: Dict[str, Any]) -> None:
    try:
        from meta.core.change_event_emitter import ChangeEventEmitter
        ChangeEventEmitter(ds, object_type).emit(int(record_id), event_type, changes)
    except Exception:  # noqa: BLE001
        pass


def _perms(actor: Optional[Dict[str, Any]]) -> Set[str]:
    if not actor:
        return set()
    return {str(p) for p in (actor.get('permissions') or ())}


def require_calibration_access(actor: Optional[Dict[str, Any]]) -> None:
    if actor is None:
        return
    if actor.get('is_hr') or 'calibration_session:manage' in _perms(actor):
        return
    raise PerformanceError('PERF_CALIBRATION_FORBIDDEN', '无权访问校准场次', 403)


def load_session(ds, session_id: Any) -> Optional[Dict[str, Any]]:
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % SESSION_TABLE,
                (int(session_id),))


def _must_session(ds, session_id: Any) -> Dict[str, Any]:
    row = load_session(ds, session_id)
    if not row:
        raise PerformanceError('PERF_SESSION_NOT_FOUND', '校准场次不存在', 404)
    return row


def _apply_state(ds, session: Dict[str, Any], action: str, *,
                 extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from meta.core.state_action import apply_state
    from meta.core.transition_service import TransitionConflict
    try:
        apply_state(ds, SESSION_OBJECT, SESSION_TABLE, action,
                    int(session['id']), extra_fields=dict(extra_fields or {}),
                    record=dict(session))
    except TransitionConflict as exc:
        raise PerformanceError('PERF_SESSION_INVALID_STATE',
                               '场次当前状态 %s 不允许 %s'
                               % (session.get('status'), action), 409)
    return _must_session(ds, session['id'])


def _allocate_session_no(ds) -> str:
    from meta.services.performance_admin_service import allocate_business_no
    return allocate_business_no(ds, 'CAL')


def create_session(ds, data: Dict[str, Any],
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    payload = dict(data or {})
    cycle_id = payload.get('cycle_id')
    cycle = _tenant_scoped_one(ds, 'SELECT * FROM performance_cycles WHERE id = ?',
                 (int(cycle_id),)) if cycle_id not in (None, '') else None
    if not cycle:
        raise PerformanceError('PERF_CYCLE_NOT_FOUND', '评估周期不存在', 404)
    name = str(payload.get('name') or '').strip()
    if not name:
        raise PerformanceError('PERF_SESSION_NAME_REQUIRED', '场次名称必填', 422)
    axis_mode = str(payload.get('axis_mode') or 'PERFORMANCE')
    if axis_mode != 'PERFORMANCE':
        raise PerformanceError('PERF_CALIBRATION_AXIS_UNSUPPORTED',
                               '一期仅支持 PERFORMANCE 轴模式', 422)
    session_no = _allocate_session_no(ds)
    now = _now()
    facilitator = payload.get('facilitator_user_id')
    if facilitator in (None, '') and actor:
        facilitator = actor.get('user_id')
    with ds.transaction():
        new_id = ds.insert(SESSION_TABLE, {
            'session_no': session_no,
            'cycle_id': int(cycle['id']),
            'name': name,
            'scope_org_id': (int(payload['scope_org_id'])
                             if payload.get('scope_org_id') not in (None, '')
                             else None),
            'status': 'DRAFT',
            'axis_mode': axis_mode,
            'facilitator_user_id': (int(facilitator)
                                    if facilitator not in (None, '') else None),
            'note': payload.get('note'),
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, SESSION_OBJECT, int(new_id), 'calibration_created',
          {'session_no': session_no})
    return _must_session(ds, new_id)


def _scope_org_ids(ds, session: Dict[str, Any]) -> Optional[Set[int]]:
    from meta.services.performance_admin_service import _org_subtree_ids
    return _org_subtree_ids(ds, session.get('scope_org_id'))


def _eligible_reviews(ds, session: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = _tenant_scoped_rows(
        ds,
        'SELECT * FROM performance_reviews WHERE cycle_id = ? AND %s '
        'ORDER BY id ASC' % ELIGIBLE_SQL, (int(session['cycle_id']),))
    scope = _scope_org_ids(ds, session)
    if scope is None:
        return rows
    return [row for row in rows
            if row.get('org_id') is not None and int(row['org_id']) in scope]


def _assert_band_codes(ds, reviews: List[Dict[str, Any]]) -> None:
    template_ids = {int(r['template_id']) for r in reviews if r.get('template_id')}
    if not template_ids:
        return
    placeholders = ', '.join('?' for _ in template_ids)
    templates = _tenant_scoped_rows(ds, 'SELECT id, scale_id FROM performance_templates '
                          'WHERE id IN (%s)' % placeholders, sorted(template_ids))
    scale_ids = {int(t['scale_id']) for t in templates if t.get('scale_id')}
    if not scale_ids:
        return
    placeholders = ', '.join('?' for _ in scale_ids)
    missing = _tenant_scoped_rows(
        ds, 'SELECT scale_id, id FROM rating_scale_levels WHERE scale_id IN (%s) '
            'AND (band_code IS NULL OR band_code = "")' % placeholders,
        sorted(scale_ids))
    if missing:
        raise PerformanceError('PERF_CALIBRATION_BAND_MISSING',
                               '评分量表存在未配置 band_code 的档位', 422)


def _snapshot_placements(ds, session: Dict[str, Any], *,
                         only_new: bool = True) -> List[Dict[str, Any]]:
    reviews = _eligible_reviews(ds, session)
    _assert_band_codes(ds, reviews)
    existing = {int(r['review_id']) for r in _tenant_scoped_rows(
        ds, 'SELECT review_id FROM calibration_placements WHERE session_id = ?',
        (int(session['id']),))}
    created: List[int] = []
    now = _now()
    for review in reviews:
        rid = int(review['id'])
        if rid in existing and only_new:
            continue
        if review.get('rating_level_id') in (None, ''):
            continue
        if rid in existing:
            continue
        with ds.transaction():
            pid = int(ds.insert(PLACEMENT_TABLE, {
                'session_id': int(session['id']),
                'review_id': rid,
                'employee_id': int(review['employee_id']),
                'original_level_id': int(review['rating_level_id']),
                'calibrated_level_id': None,
                'reason': None,
                'adjusted_at': None,
                'created_at': now,
                'updated_at': now,
            }))
        created.append(pid)
    return _tenant_scoped_rows(ds, 'SELECT * FROM %s WHERE session_id = ? ORDER BY id ASC'
                 % PLACEMENT_TABLE, (int(session['id']),))


def open_session(ds, session_id: Any,
                 actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    session = _must_session(ds, session_id)
    if str(session.get('status')) != 'DRAFT':
        raise PerformanceError('PERF_SESSION_INVALID_STATE', '仅草稿场次可打开', 409)
    if str(session.get('axis_mode') or 'PERFORMANCE') != 'PERFORMANCE':
        raise PerformanceError('PERF_CALIBRATION_AXIS_UNSUPPORTED',
                               '一期仅支持 PERFORMANCE 轴模式', 422)
    cycle = _tenant_scoped_one(ds, 'SELECT * FROM performance_cycles WHERE id = ?',
                 (int(session['cycle_id']),))
    if not cycle or str(cycle.get('status')) != 'ACTIVE':
        raise PerformanceError('PERF_CYCLE_NOT_ACTIVE', '仅进行中周期可打开校准', 409)
    with ds.transaction():
        updated = _apply_state(ds, session, 'open',
                               extra_fields={'opened_at': _now()})
        _snapshot_placements(ds, updated)
    _emit(ds, SESSION_OBJECT, int(session['id']), 'calibration_opened', {})
    return _must_session(ds, session['id'])


def sync_session(ds, session_id: Any,
                 actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    session = _must_session(ds, session_id)
    if str(session.get('status')) != 'OPEN':
        raise PerformanceError('PERF_SESSION_READONLY',
                               '仅进行中场次可同步（已提交场次只读）', 409)
    with ds.transaction():
        placements = _snapshot_placements(ds, session, only_new=True)
    return {'session_id': int(session['id']), 'placements': placements}


def update_placement(ds, placement_id: Any, data: Dict[str, Any],
                     actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    placement = _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PLACEMENT_TABLE,
                     (int(placement_id),))
    if not placement:
        raise PerformanceError('PERF_PLACEMENT_NOT_FOUND', '校准明细不存在', 404)
    session = _must_session(ds, placement['session_id'])
    if str(session.get('status')) != 'OPEN':
        raise PerformanceError('PERF_SESSION_READONLY',
                               '仅进行中场次可调整（已提交场次只读）', 409)
    review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                  (int(placement['review_id']),))
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    if str(review.get('status')) in ('CANCELLED',) or review.get('completed_at'):
        raise PerformanceError('PERF_PLACEMENT_REVIEW_CLOSED',
                               '评审已完成或取消，不可校准', 409)
    payload = dict(data or {})
    calibrated_level_id = payload.get('calibrated_level_id')
    if calibrated_level_id in ('',):
        calibrated_level_id = None
    if calibrated_level_id is not None:
        calibrated_level_id = int(calibrated_level_id)
        template = _tenant_scoped_one(ds, 'SELECT * FROM performance_templates WHERE id = ?',
                        (int(review['template_id']),))
        level = _tenant_scoped_one(ds, 'SELECT * FROM rating_scale_levels WHERE id = ? '
                         'AND scale_id = ?',
                     (calibrated_level_id, int(template['scale_id'])))
        if not level:
            raise PerformanceError('PERF_SCALE_LEVEL_INVALID',
                                   '校准档位不属于模板量表', 422)
    reason = payload.get('reason', placement.get('reason'))
    if calibrated_level_id is not None \
            and calibrated_level_id != int(placement['original_level_id']):
        if not str(reason or '').strip():
            raise PerformanceError('PERF_REASON_REQUIRED', '改档必须填写原因', 422)
    now = _now()
    with ds.transaction():
        ds.update(PLACEMENT_TABLE, int(placement['id']), {
            'calibrated_level_id': calibrated_level_id,
            'reason': reason,
            'adjusted_at': now,
            'updated_at': now,
        })
    _emit(ds, SESSION_OBJECT, int(session['id']), 'calibration_placement_updated',
          {'placement_id': int(placement['id']),
           'calibrated_level_id': calibrated_level_id})
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % PLACEMENT_TABLE,
                (int(placement['id']),)) or placement


def submit_session(ds, session_id: Any,
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    session = _must_session(ds, session_id)
    if str(session.get('status')) != 'OPEN':
        raise PerformanceError('PERF_SESSION_INVALID_STATE', '仅进行中场次可提交', 409)
    placements = _tenant_scoped_rows(ds, 'SELECT * FROM %s WHERE session_id = ? ORDER BY id ASC'
                       % PLACEMENT_TABLE, (int(session['id']),))
    for placement in placements:
        calibrated = placement.get('calibrated_level_id')
        if calibrated is not None \
                and int(calibrated) != int(placement['original_level_id']):
            if not str(placement.get('reason') or '').strip():
                raise PerformanceError('PERF_REASON_REQUIRED',
                                       '存在未填写原因的改档记录', 422)
    applied: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    now = _now()
    with ds.transaction():
        session = _apply_state(ds, session, 'submit',
                               extra_fields={'submitted_at': now})
        for placement in placements:
            review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                          (int(placement['review_id']),))
            eligible = bool(
                review
                and review.get('manager_submitted_at') is not None
                and review.get('completed_at') is None
                and str(review.get('status')) != 'CANCELLED')
            if not eligible:
                skipped.append({'placement_id': int(placement['id']),
                                'review_id': int(placement['review_id'])})
                continue
            calibrated = placement.get('calibrated_level_id')
            new_level = int(calibrated) if calibrated is not None \
                else int(placement['original_level_id'])
            before = review.get('calibrated_level_id')
            ds.update('performance_reviews', int(review['id']), {
                'calibrated_level_id': new_level,
                'updated_at': now,
            })
            applied.append({
                'placement_id': int(placement['id']),
                'review_id': int(review['id']),
                'before': before,
                'after': new_level,
                'effective_level_id': new_level,
            })
    _emit(ds, SESSION_OBJECT, int(session['id']), 'calibration_submitted',
          {'applied': len(applied), 'skipped': len(skipped)})
    try:
        from meta.core.change_event_emitter import ChangeEventEmitter
        ChangeEventEmitter(ds, 'performance_calibration').emit(
            int(session['id']), 'calibration_submitted',
            {'session_no': session.get('session_no'),
             'applied': len(applied), 'skipped': len(skipped)})
    except Exception:  # noqa: BLE001
        pass
    return {'session': session, 'applied': applied, 'skipped': skipped}


def cancel_session(ds, session_id: Any,
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    session = _must_session(ds, session_id)
    if str(session.get('status')) not in ('DRAFT', 'OPEN'):
        raise PerformanceError('PERF_SESSION_INVALID_STATE',
                               '仅草稿/进行中场次可取消', 409)
    with ds.transaction():
        updated = _apply_state(ds, session, 'cancel')
    _emit(ds, SESSION_OBJECT, int(session['id']), 'calibration_cancelled', {})
    return updated


def list_placements(ds, session_id: Any,
                    actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    require_calibration_access(actor)
    session = _must_session(ds, session_id)
    placements = _tenant_scoped_rows(ds, 'SELECT * FROM %s WHERE session_id = ? ORDER BY id ASC'
                       % PLACEMENT_TABLE, (int(session['id']),))
    board: Dict[str, List[Dict[str, Any]]] = {'LOW': [], 'MID': [], 'HIGH': []}
    for placement in placements:
        review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                      (int(placement['review_id']),)) or {}
        level_id = (placement.get('calibrated_level_id')
                    if placement.get('calibrated_level_id') is not None
                    else placement.get('original_level_id'))
        level = _tenant_scoped_one(ds, 'SELECT * FROM rating_scale_levels WHERE id = ?',
                     (int(level_id),)) if level_id is not None else {}
        band = (level or {}).get('band_code') or 'MID'
        entry = dict(placement)
        entry['review_no'] = review.get('review_no')
        entry['overall_score'] = review.get('overall_score')
        entry['effective_level_id'] = level_id
        entry['band_code'] = band
        board.setdefault(band, []).append(entry)
    return {'session': session, 'placements': placements, 'board': board}
