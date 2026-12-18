# -*- coding: utf-8 -*-
"""SSC 通用 SLA / OLA / UC 契约服务。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.3 / §8.4 / §8.5
口径:
  · `sla_milestones` 以通用 subject_type/subject_id 承载契约，agreement_level 区分
    SLA/OLA/UC；两者逻辑同构共用本实现；
  · `service_events` append-only + idempotency_key 唯一；SLA 暂停/恢复/升级只由事件推进；
  · 逾期只提优先级/发升级事件/结算里程碑，不改域业务状态。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.coercion import now_str
from meta.core.domain_repo import (
    dumps_json,
    fetch_all,
    fetch_one,
    insert_row,
    table_exists,
    update_row,
)

from meta.services.shared_service_common import (
    EVENT_TABLE as _EVENT_TABLE_CONST,
    MILESTONE_TABLE as _MILESTONE_TABLE_CONST,
    VALID_AGREEMENT_LEVELS,
    fail,
    parse_json_value,
)

EVENT_TABLE = _EVENT_TABLE_CONST
MILESTONE_TABLE = _MILESTONE_TABLE_CONST

VALID_STATES = ('Pending', 'Running', 'Paused', 'Warned', 'Met', 'Breached')
ACTIVE_STATES = ('Pending', 'Running', 'Paused', 'Warned')
EVENT_TYPES = (
    'create', 'accept', 'start', 'hold', 'resume', 'resolve', 'close',
    'cancel', 'sla_trace', 'open', 'escalate', 'qa_result', 'rectified',
    'auto_resolve', 'wo.material_shortage', 'permit_bypassed', 'wo.budget_warn',
)


# ── 时间与策略 ──────────────────────────────────────────────────────────────
def _fmt(value: datetime) -> str:
    return value.strftime('%Y-%m-%d %H:%M:%S')


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip().replace('T', ' ')
    if len(text) >= 19:
        text = text[:19]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _int_minutes(value: Any) -> Optional[int]:
    if value in (None, ''):
        return None
    try:
        return max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return None


def _level_specs(level: str, spec: Any) -> List[Dict[str, Any]]:
    """把单层级策略解析为里程碑规格列表。"""
    level = str(level).upper()
    entries: List[Dict[str, Any]] = []
    if isinstance(spec, (int, float)):
        entries.append({'agreement_level': level, 'milestone_type': 'resolution',
                        'minutes': _int_minutes(spec) or 0, 'warn_minutes': None})
        return entries
    if not isinstance(spec, dict):
        return entries
    milestones = spec.get('milestones')
    if isinstance(milestones, list):
        for item in milestones:
            if not isinstance(item, dict):
                continue
            mtype = item.get('type') or item.get('milestone_type')
            minutes = _int_minutes(item.get('minutes', item.get('duration_minutes')))
            if not mtype or minutes is None:
                continue
            entries.append({
                'agreement_level': level,
                'milestone_type': str(mtype),
                'minutes': minutes,
                'warn_minutes': _int_minutes(item.get('warn_minutes')),
            })
        return entries
    # 形如 {"first_response_minutes": 60, "resolution_minutes": 480}
    warn_default = _int_minutes(spec.get('warn_minutes'))
    for mtype in ('first_response', 'resolution'):
        minutes = None
        for key in ('%s_minutes' % mtype, mtype,
                    '%s_min' % mtype, '%s_sla_minutes' % mtype):
            if key in spec:
                if isinstance(spec[key], dict):
                    inner = spec[key]
                    minutes = _int_minutes(inner.get('minutes',
                                                     inner.get('duration_minutes')))
                    warn = _int_minutes(inner.get('warn_minutes', warn_default))
                else:
                    minutes = _int_minutes(spec[key])
                    warn = warn_default
                if minutes is not None:
                    entries.append({
                        'agreement_level': level,
                        'milestone_type': mtype,
                        'minutes': minutes,
                        'warn_minutes': warn,
                    })
                break
        if minutes is not None:
            continue
        warn_key = '%s_warn_minutes' % mtype
        if warn_key in spec:
            warn = _int_minutes(spec[warn_key])
            if entries and entries[-1]['milestone_type'] == mtype:
                entries[-1]['warn_minutes'] = warn
    return entries


def normalize_sla_policy(policy: Any) -> List[Dict[str, Any]]:
    """解析 SLA 策略为有序里程碑规格（SLA → OLA → UC）。"""
    raw = parse_json_value(policy, {}) if not isinstance(policy, dict) else policy
    if not isinstance(raw, dict) or not raw:
        return []
    result: List[Dict[str, Any]] = []
    has_levels = any(str(key).upper() in VALID_AGREEMENT_LEVELS for key in raw)
    if has_levels:
        for level in VALID_AGREEMENT_LEVELS:
            spec = raw.get(level) or raw.get(level.lower())
            if spec:
                result.extend(_level_specs(level, spec))
    else:
        result.extend(_level_specs('SLA', raw))
    return result


# ── service_event 唯一写入口 ─────────────────────────────────────────────────
def write_event(ds, *, subject_type: str, subject_id: Any,
                event_type: str, occurred_at: Any = None,
                actor: Any = None, payload: Any = None,
                note: str = '', dedupe_key: Optional[str] = None,
                idempotency_key: Optional[str] = None,
                outcome_reason_code: Optional[str] = None,
                manual_intervention: Any = None,
                touchless: Any = None) -> Optional[int]:
    """追加一条服务事件（幂等：idempotency_key 命中直接返回既有 id）。"""
    if event_type not in EVENT_TYPES:
        fail('ssc_invalid_event_type', '未知服务事件类型: %s' % event_type)
    if not subject_type or subject_id in (None, ''):
        fail('ssc_subject_required', '服务事件必须携带 subject_type / subject_id')
    if idempotency_key:
        exists = fetch_one(
            ds, 'SELECT id FROM %s WHERE idempotency_key = ?' % EVENT_TABLE,
            (str(idempotency_key),), EVENT_TABLE)
        if exists:
            return int(exists['id'])
    when = _fmt(_parse_dt(occurred_at) or datetime.now())
    row = {
        'subject_type': str(subject_type),
        'subject_id': str(subject_id),
        'event_type': event_type,
        'occurred_at': when,
        'actor': str(actor) if actor not in (None, '') else None,
        'payload': dumps_json(payload) if payload is not None else None,
        'note': note or None,
        'dedupe_key': dedupe_key,
        'idempotency_key': str(idempotency_key) if idempotency_key else None,
        'outcome_reason_code': outcome_reason_code,
        'manual_intervention': (
            None if manual_intervention is None
            else (1 if bool(manual_intervention) else 0)),
        'touchless': None if touchless is None else (1 if bool(touchless) else 0),
        'created_at': now_str(),
    }
    return int(insert_row(ds, EVENT_TABLE, row))


def _find_event(ds, subject_type: str, subject_id: Any,
                event_types: Iterable[str], order: str = 'DESC') -> Optional[Dict[str, Any]]:
    types = tuple(event_types)
    if not types:
        return None
    placeholders = ', '.join('?' for _ in types)
    return fetch_one(
        ds,
        'SELECT * FROM %s WHERE subject_type = ? AND subject_id = ? '
        'AND event_type IN (%s) ORDER BY occurred_at %s, id %s LIMIT 1'
        % (EVENT_TABLE, placeholders, order, order),
        (str(subject_type), str(subject_id)) + types, EVENT_TABLE)


# ── 里程碑生命周期 ───────────────────────────────────────────────────────────
def _subject_milestones(ds, subject_type: str, subject_id: Any,
                        active_only: bool = True) -> List[Dict[str, Any]]:
    sql = ('SELECT * FROM %s WHERE subject_type = ? AND subject_id = ?'
           % MILESTONE_TABLE)
    params: List[Any] = [str(subject_type), str(subject_id)]
    if active_only:
        sql += " AND state IN ('Pending', 'Running', 'Paused', 'Warned')"
    sql += ' ORDER BY id ASC'
    return fetch_all(ds, sql, tuple(params), MILESTONE_TABLE)


def open_milestones(ds, *, task_id: Any, sla_policy: Any = None,
                    started_at: Any = None, task_meta: Optional[Dict[str, Any]] = None,
                    actor: Any = None) -> List[Dict[str, Any]]:
    """按 SLA 策略快照创建任务里程碑（幂等：同主体+类型+层级不重复创建）。"""
    specs = normalize_sla_policy(sla_policy)
    if not specs:
        return []
    start_dt = _parse_dt(started_at) or datetime.now()
    created: List[Dict[str, Any]] = []
    for spec in specs:
        level = spec['agreement_level']
        if level not in VALID_AGREEMENT_LEVELS:
            continue
        existing = fetch_one(
            ds,
            'SELECT * FROM %s WHERE subject_type = ? AND subject_id = ? '
            'AND milestone_type = ? AND agreement_level = ?' % MILESTONE_TABLE,
            ('task', str(task_id), spec['milestone_type'], level),
            MILESTONE_TABLE)
        if existing:
            created.append(existing)
            continue
        total = int(spec['minutes'] or 0)
        due_dt = start_dt + timedelta(minutes=total)
        warn_dt = None
        if spec.get('warn_minutes') is not None:
            warn_dt = start_dt + timedelta(
                minutes=max(0, total - int(spec['warn_minutes'] or 0)))
        row = {
            'work_order_id': None,
            'subject_type': 'task',
            'subject_id': str(task_id),
            'agreement_level': level,
            'project_id': (task_meta or {}).get('project_id'),
            'milestone_type': spec['milestone_type'],
            'state': 'Running',
            'due_at': _fmt(due_dt),
            'warn_at': _fmt(warn_dt) if warn_dt else None,
            'started_at': _fmt(start_dt),
            'paused_total_minutes': 0,
            'completed_at': None,
            'warned_at': None,
            'breached_at': None,
            'created_at': now_str(),
            'updated_at': now_str(),
        }
        milestone_id = insert_row(ds, MILESTONE_TABLE, row)
        created.append(fetch_one(
            ds, 'SELECT * FROM %s WHERE id = ?' % MILESTONE_TABLE,
            (milestone_id,), MILESTONE_TABLE) or row)
    return created


def pause_milestones(ds, *, subject_type: str, subject_id: Any,
                     actor: Any = None, reason: str = '',
                     occurred_at: Any = None) -> List[Dict[str, Any]]:
    """暂停活跃里程碑并写入 hold 事件（幂等按当前状态）。"""
    when_dt = _parse_dt(occurred_at) or datetime.now()
    active = _subject_milestones(ds, subject_type, subject_id)
    paused: List[Dict[str, Any]] = []
    already_hold = _find_event(ds, subject_type, subject_id, ('hold',))
    if already_hold:
        hold_dt = _parse_dt(already_hold.get('occurred_at'))
        # 已处于暂停态：只有存在 Running/Warned 才说明是新一轮暂停
        if hold_dt and any(m.get('state') in ('Running', 'Warned') for m in active):
            pass
        elif active:
            return []
    for milestone in active:
        if milestone.get('state') not in ('Running', 'Warned'):
            continue
        update_row(ds, MILESTONE_TABLE, int(milestone['id']), {
            'state': 'Paused', 'updated_at': _fmt(when_dt)})
        row = dict(milestone)
        row['state'] = 'Paused'
        paused.append(row)
    write_event(
        ds, subject_type=subject_type, subject_id=subject_id,
        event_type='hold', occurred_at=when_dt, actor=actor,
        payload={'reason': reason or ''},
        idempotency_key='ssc:hold:%s:%s:%s' % (
            subject_type, subject_id, _fmt(when_dt)))
    return paused


def resume_milestones(ds, *, subject_type: str, subject_id: Any,
                      actor: Any = None, occurred_at: Any = None) -> List[Dict[str, Any]]:
    """恢复暂停里程碑：累计暂停分钟并顺延 due_at/warn_at。"""
    when_dt = _parse_dt(occurred_at) or datetime.now()
    paused_rows = [m for m in _subject_milestones(ds, subject_type, subject_id)
                   if m.get('state') == 'Paused']
    if not paused_rows:
        return []
    hold = _find_event(ds, subject_type, subject_id, ('hold',))
    hold_dt = _parse_dt(hold.get('occurred_at')) if hold else None
    delta_minutes = 0
    if hold_dt and when_dt > hold_dt:
        delta_minutes = int((when_dt - hold_dt).total_seconds() // 60)
        if delta_minutes < 0:
            delta_minutes = 0
    resumed: List[Dict[str, Any]] = []
    for milestone in paused_rows:
        updates: Dict[str, Any] = {
            'state': 'Running',
            'paused_total_minutes': int(milestone.get('paused_total_minutes') or 0)
            + delta_minutes,
            'updated_at': _fmt(when_dt),
        }
        for field in ('due_at', 'warn_at'):
            dt = _parse_dt(milestone.get(field))
            if dt and delta_minutes:
                updates[field] = _fmt(dt + timedelta(minutes=delta_minutes))
        update_row(ds, MILESTONE_TABLE, int(milestone['id']), updates)
        row = dict(milestone)
        row.update(updates)
        resumed.append(row)
    write_event(
        ds, subject_type=subject_type, subject_id=subject_id,
        event_type='resume', occurred_at=when_dt, actor=actor,
        payload={'paused_minutes': delta_minutes},
        idempotency_key='ssc:resume:%s:%s:%s' % (
            subject_type, subject_id, _fmt(when_dt)))
    return resumed


def settle_milestones(ds, *, subject_type: str, subject_id: Any,
                      occurred_at: Any = None) -> List[Dict[str, Any]]:
    """结算活跃里程碑：到期前 Met，超过 due_at 为 Breached。"""
    when_dt = _parse_dt(occurred_at) or datetime.now()
    when_text = _fmt(when_dt)
    settled: List[Dict[str, Any]] = []
    for milestone in _subject_milestones(ds, subject_type, subject_id):
        due_dt = _parse_dt(milestone.get('due_at'))
        breached = bool(due_dt and when_dt > due_dt)
        updates: Dict[str, Any] = {
            'state': 'Breached' if breached else 'Met',
            'completed_at': when_text,
            'updated_at': when_text,
        }
        if breached:
            updates['breached_at'] = when_text
        update_row(ds, MILESTONE_TABLE, int(milestone['id']), updates)
        row = dict(milestone)
        row.update(updates)
        settled.append(row)
    return settled


def scan_overdue(ds, *, actor: Any = None, now: Any = None,
                 subject_type: Optional[str] = None,
                 subject_id: Any = None) -> List[Dict[str, Any]]:
    """扫描逾期里程碑：标记 Breached、写 escalate 事件（不把活跃溢出重复升级）。"""
    now_dt = _parse_dt(now) or datetime.now()
    sql = ("SELECT * FROM %s WHERE state IN ('Running', 'Warned') "
           "AND due_at IS NOT NULL AND due_at < ?" % MILESTONE_TABLE)
    params: List[Any] = [_fmt(now_dt)]
    if subject_type:
        sql += ' AND subject_type = ?'
        params.append(str(subject_type))
    if subject_id is not None:
        sql += ' AND subject_id = ?'
        params.append(str(subject_id))
    rows = fetch_all(ds, sql, tuple(params), MILESTONE_TABLE)
    overdue: List[Dict[str, Any]] = []
    for milestone in rows:
        update_row(ds, MILESTONE_TABLE, int(milestone['id']), {
            'state': 'Breached',
            'breached_at': _fmt(now_dt),
            'updated_at': _fmt(now_dt),
        })
        write_event(
            ds, subject_type=milestone['subject_type'],
            subject_id=milestone['subject_id'],
            event_type='escalate', occurred_at=now_dt, actor=actor,
            payload={'reason': 'sla_overdue',
                     'milestone_id': milestone.get('id'),
                     'milestone_type': milestone.get('milestone_type'),
                     'agreement_level': milestone.get('agreement_level'),
                     'due_at': milestone.get('due_at')},
            idempotency_key='ssc:escalate:%s:%s:%s' % (
                milestone.get('subject_type'), milestone.get('subject_id'),
                milestone.get('id')))
        row = dict(milestone)
        row['state'] = 'Breached'
        overdue.append(row)
    return overdue


def escalate_milestone(ds, *, milestone_id: Any, actor: Any = None,
                       reason: str = '', occurred_at: Any = None) -> bool:
    """人工/规则升级一个里程碑（写 escalate 事件，可选提升任务优先级）。"""
    milestone = fetch_one(
        ds, 'SELECT * FROM %s WHERE id = ?' % MILESTONE_TABLE,
        (milestone_id,), MILESTONE_TABLE)
    if not milestone:
        fail('ssc_milestone_not_found', '里程碑不存在: %s' % milestone_id, 404)
    when_dt = _parse_dt(occurred_at) or datetime.now()
    event_id = write_event(
        ds, subject_type=milestone['subject_type'],
        subject_id=milestone['subject_id'], event_type='escalate',
        occurred_at=when_dt, actor=actor,
        payload={'reason': reason or 'manual_escalate',
                 'milestone_id': milestone.get('id')},
        idempotency_key='ssc:escalate:%s:%s:%s:%s' % (
            milestone.get('subject_type'), milestone.get('subject_id'),
            milestone.get('id'), _fmt(when_dt)))
    if milestone.get('subject_type') == 'task' and table_exists(ds, 'tasks'):
        # 任务主键为字符串，走显式更新（只提优先级，不改任务状态机）
        ds.execute(
            'UPDATE tasks SET priority = ?, updated_at = ? WHERE id = ?',
            ('P0', now_str(), str(milestone['subject_id'])))
    return bool(event_id)


def overdue_milestones(ds, *, subject_type: Optional[str] = None,
                       subject_id: Any = None, now: Any = None) -> List[Dict[str, Any]]:
    now_dt = _parse_dt(now) or datetime.now()
    sql = ("SELECT * FROM %s WHERE due_at IS NOT NULL AND due_at < ? "
           "AND state IN ('Pending', 'Running', 'Paused', 'Warned', 'Breached')"
           % MILESTONE_TABLE)
    params: List[Any] = [_fmt(now_dt)]
    if subject_type:
        sql += ' AND subject_type = ?'
        params.append(str(subject_type))
    if subject_id is not None:
        sql += ' AND subject_id = ?'
        params.append(str(subject_id))
    sql += ' ORDER BY due_at ASC, id ASC'
    return fetch_all(ds, sql, tuple(params), MILESTONE_TABLE)


__all__ = [
    'ACTIVE_STATES', 'EVENT_TABLE', 'EVENT_TYPES', 'MILESTONE_TABLE',
    'escalate_milestone', 'normalize_sla_policy', 'open_milestones',
    'overdue_milestones', 'pause_milestones', 'resume_milestones',
    'scan_overdue', 'settle_milestones', 'write_event',
]
