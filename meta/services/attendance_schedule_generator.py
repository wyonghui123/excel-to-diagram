# -*- coding: utf-8 -*-
"""HCM 排班域核心服务（M3，S3）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.3 / §4.2 / §6.4 R6
      生成公式 day_index = (work_date − anchor_date) mod cycle_days

口径:
  · shift_pattern 生成: 查 attendance_shift_pattern.pattern_json
    → 命中 day_index → 取 shift_id → is_rest=true 跳过
  · 发布时从 shift 模板快照 planned_start / planned_end / break_minutes
    （§11 S3：模板变更不回溯）
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit
  · 所有原始 SQL 带 tenant_id（tenant_sql_guard 兜底）
"""
from __future__ import annotations

import json as _json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.event_names import ATTENDANCE_SCHEDULE_PUBLISHED
from meta.core.event_outbox import emit_platform_event

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_STATUS_DRAFT = 'DRAFT'
_STATUS_PUBLISHED = 'PUBLISHED'
_STATUS_CANCELLED = 'CANCELLED'
_STATUS_COMPLETED = 'COMPLETED'

_SOURCE_PATTERN = 'PATTERN'


# ---------------------------------------------------------------------------
# shift_pattern 生成
# ---------------------------------------------------------------------------

def compute_day_index(work_date_str: str, anchor_date_str: str, cycle_days: int) -> int:
    """day_index = (work_date − anchor_date) mod cycle_days。

    Args:
        work_date_str / anchor_date_str: 'YYYY-MM-DD' 或 ISO 日期串。
        cycle_days: 循环天数。

    Returns:
        0-based 循环日索引 [0, cycle_days)。
    """
    wd = datetime.fromisoformat(work_date_str).date()
    ad = datetime.fromisoformat(anchor_date_str).date()
    delta = (wd - ad).days
    return delta % cycle_days


def _load_pattern(conn: sqlite3.Connection, tenant_id: int, pattern_id: int) -> Optional[Dict[str, Any]]:
    cur = conn.execute(
        'SELECT id, group_id, cycle_days, anchor_date, pattern_json, status '
        'FROM attendance_shift_patterns WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, pattern_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    return {
        'id': row[0], 'group_id': row[1], 'cycle_days': row[2],
        'anchor_date': row[3], 'pattern_json': _json.loads(row[4]),
        'status': row[5],
    }


def _load_shift(conn: sqlite3.Connection, tenant_id: int, shift_id: int) -> Optional[Dict[str, Any]]:
    """从既有 shift 表加载班次模板（复用 platform.shift）。

    shifts 表列名: start_time VARCHAR(5) / end_time VARCHAR(5) /
                   crosses_midnight INTEGER / break_minutes INTEGER
    """
    cur = conn.execute(
        'SELECT id, name, start_time, end_time, break_minutes, crosses_midnight '
        'FROM shifts WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, shift_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    return {
        'id': row[0], 'name': row[1],
        'start_time': row[2], 'end_time': row[3],
        'break_minutes': row[4], 'crosses_midnight': bool(row[5]),
    }


def _approved_absence_dates(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    date_from: str,
    date_to: str,
) -> set:
    """该员工在区间内已批准休假的 work_date 集合。

    §4.2 步骤 6：已批准休假的日期不生成排班。
    """
    cur = conn.execute(
        'SELECT work_date FROM absence_request_days '
        'WHERE tenant_id=? AND employee_id=? AND work_date>=? AND work_date<=? '
        "AND request_status IN ('APPROVED')",
        (tenant_id, employee_id, date_from, date_to),
    )
    return {r[0] for r in cur.fetchall()}


def _employee_in_group(conn: sqlite3.Connection, tenant_id: int, group_id: int,
                       employee_id: int, work_date: str) -> bool:
    cur = conn.execute(
        'SELECT 1 FROM attendance_group_members '
        'WHERE tenant_id=? AND group_id=? AND employee_id=? '
        "AND scope_type='EMPLOYEE' "
        'AND (effective_from IS NULL OR effective_from<=?) '
        'AND (effective_to IS NULL OR effective_to>=?) LIMIT 1',
        (tenant_id, group_id, employee_id, work_date, work_date),
    )
    return cur.fetchone() is not None


def validate_pattern_json(pattern_json: Any, cycle_days: Any) -> None:
    """校验 pattern_json 结构（§12.5 H4）：恰好覆盖 [0, cycle_days) 且不重复。

    实现统一收敛到 `meta.core.json_contract`（通用 CRUD 保存时同一套规则）。

    Raises:
        ValueError: SHIFT_PATTERN_INVALID
    """
    from meta.core.json_contract import validate_pattern_json as _validate
    _validate(pattern_json, cycle_days)


def _validate_shift_ids(conn: sqlite3.Connection, tenant_id: int,
                        pattern_json: List[Dict[str, Any]]) -> None:
    """校验 pattern 引用的班次模板均存在。"""
    for entry in pattern_json:
        if entry.get('is_rest'):
            continue
        shift_id = entry.get('shift_id')
        if _load_shift(conn, tenant_id, shift_id) is None:
            raise ValueError(f'SHIFT_PATTERN_INVALID: shift {shift_id} not found')


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def generate_schedules_from_pattern(
    conn: sqlite3.Connection,
    tenant_id: int,
    pattern_id: int,
    date_from: str,
    date_to: str,
    employee_ids: Iterable[int],
) -> Dict[str, Any]:
    """从 shift_pattern 批量生成 attendance_schedule 日实例。

    不直接写库——返回 insert dict 列表，由调用方 batch insert。

    Returns:
        {'inserted': [...], 'skipped_rest': n, 'skipped_absence': n,
         'skipped_out_of_group': n, 'errors': [...]}
    """
    pattern = _load_pattern(conn, tenant_id, pattern_id)
    if pattern is None:
        raise ValueError(f'attendance_shift_pattern {pattern_id} not found')
    if pattern['status'] != 'ACTIVE':
        raise ValueError(f'pattern {pattern_id} is not ACTIVE (status={pattern["status"]})')

    inserts: List[Dict[str, Any]] = []
    skipped_rest = 0
    skipped_absence = 0
    skipped_out_of_group = 0
    errors: List[str] = []
    group_id = pattern['group_id']
    anchor_date = pattern['anchor_date']
    cycle_days = pattern['cycle_days']
    pattern_json = pattern['pattern_json']

    validate_pattern_json(pattern_json, cycle_days)
    _validate_shift_ids(conn, tenant_id, pattern_json)

    try:
        start = datetime.fromisoformat(date_from).date()
        end = datetime.fromisoformat(date_to).date()
    except ValueError as exc:
        raise ValueError(f'invalid date range: {exc}')

    for employee_id in employee_ids:
        if not _employee_in_group(conn, tenant_id, group_id, employee_id, date_from):
            skipped_out_of_group += (end - start).days + 1
            continue

        absence_dates = _approved_absence_dates(
            conn, tenant_id, employee_id, date_from, date_to)

        day = start
        while day <= end:
            date_str = day.isoformat()

            if date_str in absence_dates:
                skipped_absence += 1
                day += timedelta(days=1)
                continue

            day_index = compute_day_index(date_str, anchor_date, cycle_days)
            entry = next((e for e in pattern_json if e.get('day_index') == day_index), None)
            if entry is None:
                errors.append(f'pattern {pattern_id} missing day_index {day_index}')
                day += timedelta(days=1)
                continue
            if entry.get('is_rest'):
                skipped_rest += 1
                day += timedelta(days=1)
                continue

            shift_id = entry['shift_id']
            shift = _load_shift(conn, tenant_id, shift_id)
            if shift is None:
                errors.append(f'shift {shift_id} not found for day_index {day_index}')
                day += timedelta(days=1)
                continue

            # 同一天同一员工 seq 自增（§4.2 步骤 3：同日 seq 不冲突）
            existing_seq = conn.execute(
                'SELECT COALESCE(MAX(seq), 0) FROM attendance_schedules '
                'WHERE tenant_id=? AND employee_id=? AND work_date=?',
                (tenant_id, employee_id, date_str),
            ).fetchone()[0] or 0

            planned_start = f'{date_str}T{shift["start_time"]}:00'
            planned_end = f'{date_str}T{shift["end_time"]}:00'

            inserts.append({
                'tenant_id': tenant_id,
                'employee_id': employee_id,
                'work_date': date_str,
                'group_id': group_id,
                'shift_id': shift_id,
                'seq': existing_seq + 1,
                'pattern_id': pattern_id,
                'planned_start': planned_start,
                'planned_end': planned_end,
                'break_minutes': shift['break_minutes'] or 0,
                'source': _SOURCE_PATTERN,
                'status': _STATUS_DRAFT,
            })

            day += timedelta(days=1)

    return {
        'inserted': inserts,
        'skipped_rest': skipped_rest,
        'skipped_absence': skipped_absence,
        'skipped_out_of_group': skipped_out_of_group,
        'errors': errors,
    }


def batch_insert_schedules(conn: sqlite3.Connection, inserts: List[Dict[str, Any]]) -> int:
    """批量 INSERT attendance_schedule 日实例。"""
    if not inserts:
        return 0
    cols = ', '.join(inserts[0].keys())
    marks = ', '.join('?' for _ in inserts[0])
    values = [tuple(d.values()) for d in inserts]
    conn.executemany(
        f'INSERT INTO attendance_schedules ({cols}) VALUES ({marks})', values)
    return len(inserts)


# ---------------------------------------------------------------------------
# 排班合规校验（最小班间休息 / 周计划工时上限）
#   依据: attendance_work_time_system.min_rest_minutes / max_weekly_minutes
#   复用方: publish_schedule（发布）+ attendance_shift_swap_service（换班生效）
# ---------------------------------------------------------------------------

DEFAULT_MIN_REST_MINUTES = 660
DEFAULT_MAX_WEEKLY_MINUTES = 0
_WINDOW_DAYS = 7


def _table_columns(conn: sqlite3.Connection, table: str) -> set:
    """返回表列名集合；表不存在时返回空集（历史库 / 轻量测试库容忍）。"""
    try:
        return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}
    except sqlite3.Error:
        return set()


def _shift_bounds(planned_start: str, planned_end: str) -> Tuple[datetime, datetime]:
    """归一计划时段为 (start, end)；end <= start 视为跨日，end 顺延一天。"""
    start = datetime.fromisoformat(str(planned_start))
    end = datetime.fromisoformat(str(planned_end))
    if end <= start:
        end += timedelta(days=1)
    return start, end


def _planned_minutes(start: datetime, end: datetime, break_minutes: int) -> int:
    return max(0, int((end - start).total_seconds() // 60) - int(break_minutes or 0))


def _resolve_time_system_id(conn: sqlite3.Connection, tenant_id: int, group_id: Optional[int],
                            employee_id: Optional[int], work_date: Optional[str]) -> Optional[int]:
    """考勤组 → 工时制度 id；group 缺列 / 无归属时返回 None。"""
    if group_id is None and employee_id is not None and work_date:
        group_cols = _table_columns(conn, 'attendance_group_members')
        if {'employee_id', 'group_id'} <= group_cols:
            row = conn.execute(
                'SELECT group_id FROM attendance_group_members '
                "WHERE tenant_id=? AND employee_id=? AND scope_type='EMPLOYEE' "
                'AND (effective_from IS NULL OR effective_from<=?) '
                'AND (effective_to IS NULL OR effective_to>=?) '
                'ORDER BY id DESC LIMIT 1',
                (tenant_id, employee_id, work_date, work_date),
            ).fetchone()
            if row:
                group_id = row[0]
    if group_id is None:
        return None
    if 'work_time_system_id' not in _table_columns(conn, 'attendance_groups'):
        return None
    row = conn.execute(
        'SELECT work_time_system_id FROM attendance_groups WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def load_compliance_limits(conn: sqlite3.Connection, tenant_id: int,
                           group_id: Optional[int] = None,
                           employee_id: Optional[int] = None,
                           work_date: Optional[str] = None) -> Dict[str, int]:
    """读取工时制度的排班约束；缺表 / 缺列时回落默认值（0 = 不校验）。"""
    limits = {
        'min_rest_minutes': DEFAULT_MIN_REST_MINUTES,
        'max_weekly_minutes': DEFAULT_MAX_WEEKLY_MINUTES,
    }
    system_id = _resolve_time_system_id(conn, tenant_id, group_id, employee_id, work_date)
    if system_id is None:
        return limits
    cols = _table_columns(conn, 'attendance_work_time_systems')
    wanted = [c for c in ('min_rest_minutes', 'max_weekly_minutes') if c in cols]
    if not wanted:
        return limits
    row = conn.execute(
        f'SELECT {", ".join(wanted)} FROM attendance_work_time_systems '
        f'WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, system_id),
    ).fetchone()
    if row:
        for idx, col in enumerate(wanted):
            if row[idx] is not None:
                limits[col] = int(row[idx])
    return limits


def validate_assignment(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                        work_date: str, planned_start: str, planned_end: str,
                        break_minutes: int = 0, group_id: Optional[int] = None,
                        exclude_schedule_ids: Iterable[int] = ()) -> Dict[str, int]:
    """校验候选班次与既有 PUBLISHED 排班的合规性。

    规则（§2.3 / §6.5）:
      · SHIFT_OVERLAP        候选班次与既有班次时段重叠
      · MIN_REST_VIOLATION   相邻班次间隔 < min_rest_minutes
      · WEEKLY_HOURS_EXCEEDED 自然周（周一起）计划工时 > max_weekly_minutes

    Args:
        exclude_schedule_ids: 视为已失效的排班 id（换班改写前排除原排班）。

    Returns:
        {'min_rest_minutes': n, 'max_weekly_minutes': n}
    """
    limits = load_compliance_limits(conn, tenant_id, group_id, employee_id, work_date)
    min_rest = int(limits['min_rest_minutes'] or 0)
    max_weekly = int(limits['max_weekly_minutes'] or 0)

    start, end = _shift_bounds(planned_start, planned_end)
    week_start = start.date() - timedelta(days=start.date().weekday())
    week_end = week_start + timedelta(days=6)
    weekly_minutes = _planned_minutes(start, end, break_minutes)

    rows = conn.execute(
        'SELECT id, planned_start, planned_end, break_minutes FROM attendance_schedules '
        "WHERE tenant_id=? AND employee_id=? AND status='PUBLISHED' "
        "AND work_date BETWEEN date(?, ?) AND date(?, ?)",
        (tenant_id, employee_id, work_date, f'-{_WINDOW_DAYS} day',
         work_date, f'+{_WINDOW_DAYS} day'),
    ).fetchall()
    excluded = {int(sid) for sid in exclude_schedule_ids}

    for sid, other_start, other_end, other_break in rows:
        if int(sid) in excluded or not other_start or not other_end:
            continue
        s, e = _shift_bounds(other_start, other_end)
        if s < end and start < e:
            raise ValueError(
                f'SHIFT_OVERLAP: schedule {sid} overlaps candidate '
                f'[{planned_start} ~ {planned_end}] for employee {employee_id}')
        if min_rest > 0:
            gap = int(((start - e) if e <= start else (s - end)).total_seconds() // 60)
            if gap < min_rest:
                raise ValueError(
                    f'MIN_REST_VIOLATION: gap {gap}min < {min_rest}min between '
                    f'schedule {sid} and candidate for employee {employee_id}')
        if max_weekly > 0 and week_start <= s.date() <= week_end:
            weekly_minutes += _planned_minutes(s, e, other_break)

    if max_weekly > 0 and weekly_minutes > max_weekly:
        raise ValueError(
            f'WEEKLY_HOURS_EXCEEDED: {weekly_minutes}min > {max_weekly}min '
            f'in week starting {week_start.isoformat()} for employee {employee_id}')
    return limits


# ---------------------------------------------------------------------------
# 发布
# ---------------------------------------------------------------------------

def publish_schedule(conn: sqlite3.Connection, tenant_id: int, schedule_ids: Iterable[int]) -> int:
    """把 DRAFT 状态的 schedule 批量发布为 PUBLISHED。

    §11 S3: 计划时段在 schedule 生成时已从 shift 模板快照
    → 发布时不再读取 shift（模板变更不回溯）。
    """
    ids = list(schedule_ids)
    if not ids:
        return 0
    placeholders = ','.join('?' for _ in ids)

    # 冲突检测：同一员工同日不得同时落在多个 ACTIVE 排班模式（SHIFT_PATTERN_CONFLICT）
    rows = conn.execute(
        f'SELECT id, employee_id, work_date, pattern_id, group_id, '
        f'planned_start, planned_end, break_minutes FROM attendance_schedules '
        f'WHERE tenant_id=? AND status=? AND id IN ({placeholders})',
        (tenant_id, _STATUS_DRAFT, *ids),
    ).fetchall()
    active_patterns: Dict[Tuple[Any, str], set] = {}
    for _sid, employee_id, work_date, pattern_id, *_rest in rows:
        if pattern_id is None:
            continue
        status_row = conn.execute(
            'SELECT status FROM attendance_shift_patterns '
            'WHERE tenant_id=? AND id=? LIMIT 1',
            (tenant_id, pattern_id),
        ).fetchone()
        if status_row and str(status_row[0] or '').upper() == 'ACTIVE':
            key = (employee_id, str(work_date)[:10])
            active_patterns.setdefault(key, set()).add(pattern_id)
    for (employee_id, work_date), pattern_ids in active_patterns.items():
        if len(pattern_ids) > 1:
            raise ValueError(
                f'SHIFT_PATTERN_CONFLICT: employee {employee_id} date {work_date} '
                f'spans active patterns {sorted(pattern_ids)}')

    # 合规校验：发布前逐条校验最小班间休息 / 周计划工时上限
    # （与换班生效共用 validate_assignment；同批多条按逐条视角校验）
    for schedule_id, employee_id, work_date, _pattern_id, group_id, \
            planned_start, planned_end, break_minutes in rows:
        if not planned_start or not planned_end:
            continue
        validate_assignment(
            conn, tenant_id, employee_id, str(work_date)[:10],
            planned_start, planned_end, break_minutes=break_minutes or 0,
            group_id=group_id, exclude_schedule_ids=(schedule_id,),
        )

    cur = conn.execute(
        f'UPDATE attendance_schedules SET status=?, published_at=datetime(\'now\') '
        f'WHERE tenant_id=? AND status=? AND id IN ({placeholders})',
        (_STATUS_PUBLISHED, tenant_id, _STATUS_DRAFT, *ids),
    )
    # §11 事件：排班发布——逐条发布，无 outbox 表时自动短路
    for schedule_id, employee_id, work_date, pattern_id, *_rest in rows:
        emit_platform_event(
            conn, ATTENDANCE_SCHEDULE_PUBLISHED, 'attendance_schedule', schedule_id,
            {'employee_id': employee_id, 'work_date': str(work_date)[:10],
             'pattern_id': pattern_id},
        )
    return cur.rowcount