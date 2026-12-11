# -*- coding: utf-8 -*-
"""[S5] HCM 考勤周期汇总与关账服务。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md（周期汇总 / 关账口径）

口径:
  · 周期汇总只从 `attendance_daily_results` 聚合，`leave_minutes` 用
    `standard_daily_minutes` 单点换算为 `leave_days`（保留 4 位小数）。
  · `comp_time_earned/used` 只聚合 `comp_time_ledgers` 的 EARN / USE 事件，
    按 `effective_date` 落在统计区间内筛选。
  · 加班上限取自员工在 `period_end` 所在考勤组的工时制 `ot_cap_minutes_per_month`；
    cap<=0 视为未配置，不预警。
  · 已 CLOSED / EXPORTED 的周期不允许再次关账（CLOSED 后不直接改行）。
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit（事务由调用方控制）。
  · 所有原生 SQL 均带 tenant_id 谓词。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.declaration_loader import load_declaration

# 周期类型
PERIOD_TYPE_MONTHLY = 'MONTHLY'
PERIOD_TYPE_PAYROLL_PERIOD = 'PAYROLL_PERIOD'
PERIOD_TYPE_CUSTOM = 'CUSTOM'
_VALID_PERIOD_TYPES = frozenset(
    (PERIOD_TYPE_MONTHLY, PERIOD_TYPE_PAYROLL_PERIOD, PERIOD_TYPE_CUSTOM))

# 周期状态
STATUS_OPEN = 'OPEN'
STATUS_CLOSED = 'CLOSED'
STATUS_EXPORTED = 'EXPORTED'

#: 标准日工时兜底：真源 = `attendance_work_time_system.yaml`
#: › `fields[standard_daily_minutes].default`（required + default: 480）；
#: 本常量仅在声明缺失 / 非法时兜底，避免第二份业务默认值。
_FALLBACK_STANDARD_DAILY_MINUTES = 480
_DECLARED_DEFAULT_CACHE: Dict[Tuple[str, str], Any] = {}


def _declared_field_default(object_type: str, field_id: str, fallback: Any) -> Any:
    """读取 BO 字段声明的 `default`；未声明时回落 fallback（模块级缓存）。"""
    key = (object_type, field_id)
    if key not in _DECLARED_DEFAULT_CACHE:
        value: Any = None
        declaration = load_declaration(object_type) or {}
        for item in declaration.get('fields') or ():
            if isinstance(item, dict) and item.get('id') == field_id:
                value = item.get('default')
                break
        _DECLARED_DEFAULT_CACHE[key] = value
    cached = _DECLARED_DEFAULT_CACHE[key]
    return fallback if cached in (None, '') else cached


def _default_standard_daily_minutes() -> int:
    """标准日工时默认分钟数（声明优先，声明缺失时回落兜底值）。"""
    try:
        return int(_declared_field_default(
            'attendance_work_time_system', 'standard_daily_minutes',
            _FALLBACK_STANDARD_DAILY_MINUTES))
    except (TypeError, ValueError):
        return _FALLBACK_STANDARD_DAILY_MINUTES

# 计入 scheduled_days 的结果状态（排除休息 / 节假日）
_NON_SCHEDULED_STATUSES = ('HOLIDAY', 'REST')
# 计入 attended_days 的结果状态（且 worked_minutes>0）
_ATTENDED_STATUSES = ('NORMAL', 'LATE', 'EARLY', 'FIELD', 'MISSING_PUNCH')


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _load_time_system(conn: sqlite3.Connection, tenant_id: int,
                      employee_id: int, ref_date: str) -> Dict[str, int]:
    """取员工在 ref_date 所在考勤组的工时制标准日分钟与月加班上限。"""
    row = conn.execute(
        'SELECT wts.standard_daily_minutes, wts.ot_cap_minutes_per_month '
        'FROM attendance_group_members gm '
        'JOIN attendance_groups g ON g.id = gm.group_id AND g.tenant_id = gm.tenant_id '
        'JOIN attendance_work_time_systems wts '
        '  ON wts.id = g.work_time_system_id AND wts.tenant_id = g.tenant_id '
        'WHERE gm.tenant_id = ? AND gm.employee_id = ? '
        '  AND (gm.effective_from IS NULL OR date(gm.effective_from) <= ?) '
        '  AND (gm.effective_to IS NULL OR date(gm.effective_to) >= ?) '
        'ORDER BY gm.effective_from DESC, gm.id DESC LIMIT 1',
        (tenant_id, employee_id, ref_date, ref_date),
    ).fetchone()
    default_minutes = _default_standard_daily_minutes()
    if not row:
        return {
            'standard_daily_minutes': default_minutes,
            'ot_cap_minutes_per_month': 0,
        }
    standard = int(row[0] or default_minutes)
    cap = int(row[1] or 0)
    return {
        'standard_daily_minutes': standard or default_minutes,
        'ot_cap_minutes_per_month': cap,
    }


def _aggregate_daily(conn: sqlite3.Connection, tenant_id: int,
                     employee_id: int, period_start: str,
                     period_end: str) -> Dict[str, Any]:
    non_sched = ', '.join('?' for _ in _NON_SCHEDULED_STATUSES)
    attended = ', '.join('?' for _ in _ATTENDED_STATUSES)
    sql = (
        'SELECT '
        'COALESCE(SUM(CASE WHEN result_status NOT IN (' + non_sched + ') '
        'THEN 1 ELSE 0 END), 0), '
        'COALESCE(SUM(CASE WHEN result_status IN (' + attended + ') '
        'AND worked_minutes > 0 THEN 1 ELSE 0 END), 0), '
        'COALESCE(SUM(worked_minutes), 0), '
        'COALESCE(SUM(ot_minutes), 0), '
        'COALESCE(SUM(CASE WHEN late_minutes > 0 THEN 1 ELSE 0 END), 0), '
        'COALESCE(SUM(CASE WHEN early_leave_minutes > 0 THEN 1 ELSE 0 END), 0), '
        "COALESCE(SUM(CASE WHEN result_status = 'ABSENT' THEN 1 ELSE 0 END), 0), "
        'COALESCE(SUM(leave_minutes), 0) '
        'FROM attendance_daily_results '
        'WHERE tenant_id = ? AND employee_id = ? '
        '  AND work_date BETWEEN ? AND ?'
    )
    params = list(_NON_SCHEDULED_STATUSES) + list(_ATTENDED_STATUSES) + [
        tenant_id, employee_id, period_start, period_end]
    row = conn.execute(sql, params).fetchone()
    return {
        'scheduled_days': int(row[0] or 0),
        'attended_days': int(row[1] or 0),
        'worked_minutes': int(row[2] or 0),
        'ot_minutes': int(row[3] or 0),
        'late_count': int(row[4] or 0),
        'early_count': int(row[5] or 0),
        'absent_days': int(row[6] or 0),
        'leave_minutes': float(row[7] or 0),
    }


def _aggregate_comp_time(conn: sqlite3.Connection, tenant_id: int,
                         employee_id: int, period_start: str,
                         period_end: str) -> Dict[str, int]:
    row = conn.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN event_type = 'EARN' THEN minutes ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN event_type = 'USE' THEN minutes ELSE 0 END), 0) "
        'FROM comp_time_ledgers '
        'WHERE tenant_id = ? AND employee_id = ? '
        '  AND effective_date BETWEEN ? AND ?',
        (tenant_id, employee_id, period_start, period_end),
    ).fetchone()
    return {
        'comp_time_earned': int(row[0] or 0),
        'comp_time_used': int(row[1] or 0),
    }


def _fetch_summary(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                   period_start: str, period_end: str) -> Optional[Dict[str, Any]]:
    cur = conn.execute(
        'SELECT * FROM attendance_period_summaries '
        'WHERE tenant_id = ? AND employee_id = ? '
        '  AND period_start = ? AND period_end = ? LIMIT 1',
        (tenant_id, employee_id, period_start, period_end),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def get_period_summary(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                       period_start: str, period_end: str) -> Optional[Dict[str, Any]]:
    """读取某员工某周期的汇总行，不存在返回 None。"""
    return _fetch_summary(conn, tenant_id, employee_id, period_start, period_end)


def close_period(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                 period_start: str, period_end: str,
                 period_type: str = PERIOD_TYPE_MONTHLY,
                 org_id: Optional[int] = None) -> Dict[str, Any]:
    """关账：聚合周期指标并写入 / 更新 attendance_period_summaries。

    Raises:
        ValueError: INVALID_PERIOD_TYPE / PERIOD_ALREADY_CLOSED
    """
    if period_type not in _VALID_PERIOD_TYPES:
        raise ValueError('INVALID_PERIOD_TYPE')

    existing = _fetch_summary(conn, tenant_id, employee_id, period_start, period_end)
    if existing and existing.get('status') in (STATUS_CLOSED, STATUS_EXPORTED):
        raise ValueError('PERIOD_ALREADY_CLOSED')

    time_system = _load_time_system(conn, tenant_id, employee_id, period_end)
    standard = time_system['standard_daily_minutes']
    cap = time_system['ot_cap_minutes_per_month']

    daily = _aggregate_daily(conn, tenant_id, employee_id, period_start, period_end)
    comp = _aggregate_comp_time(conn, tenant_id, employee_id, period_start, period_end)

    leave_days = round(daily['leave_minutes'] / standard, 4) if standard else 0.0
    ot_minutes = daily['ot_minutes']
    is_ot_cap_exceeded = 1 if cap > 0 and ot_minutes > cap else 0

    now = _now()
    metrics = (
        period_type,
        daily['scheduled_days'],
        daily['attended_days'],
        daily['worked_minutes'],
        ot_minutes,
        daily['late_count'],
        daily['early_count'],
        daily['absent_days'],
        leave_days,
        comp['comp_time_earned'],
        comp['comp_time_used'],
        is_ot_cap_exceeded,
        STATUS_CLOSED,
        now,
    )

    if existing:
        conn.execute(
            'UPDATE attendance_period_summaries SET '
            'period_type = ?, scheduled_days = ?, attended_days = ?, '
            'worked_minutes = ?, ot_minutes = ?, late_count = ?, early_count = ?, '
            'absent_days = ?, leave_days = ?, comp_time_earned = ?, '
            'comp_time_used = ?, is_ot_cap_exceeded = ?, status = ?, '
            'closed_at = ?, updated_at = ?, org_id = COALESCE(?, org_id) '
            'WHERE tenant_id = ? AND id = ?',
            metrics + (now, org_id, tenant_id, existing['id']),
        )
    else:
        conn.execute(
            'INSERT INTO attendance_period_summaries '
            '(tenant_id, employee_id, period_start, period_end, period_type, '
            ' scheduled_days, attended_days, worked_minutes, ot_minutes, '
            ' late_count, early_count, absent_days, leave_days, '
            ' comp_time_earned, comp_time_used, is_ot_cap_exceeded, '
            ' status, closed_at, org_id, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (tenant_id, employee_id, period_start, period_end)
            + metrics[:16] + (org_id, now, now),
        )

    result = _fetch_summary(conn, tenant_id, employee_id, period_start, period_end)
    return result if result is not None else {}


def close_all_periods(conn: sqlite3.Connection, tenant_id: int,
                      period_start: Optional[str] = None,
                      period_end: Optional[str] = None) -> Dict[str, Any]:
    """批量关账（作业入口）：逐条关账区间内的未关账汇总行。

    Args:
        period_start / period_end: 仅处理与区间有交集的汇总行；None 表示不限。

    Returns:
        {'scanned': n, 'closed': n, 'failed': [...]}；单行失败不阻断其余行。
    """
    sql = ('SELECT id, employee_id, period_start, period_end, period_type, org_id '
           'FROM attendance_period_summaries WHERE tenant_id=? AND status=?')
    params: List[Any] = [tenant_id, STATUS_OPEN]
    if period_start:
        sql += ' AND period_end>=?'
        params.append(period_start)
    if period_end:
        sql += ' AND period_start<=?'
        params.append(period_end)
    rows = conn.execute(sql + ' ORDER BY employee_id, period_start', params).fetchall()

    closed = 0
    failed: List[Dict[str, Any]] = []
    for _sid, employee_id, ps, pe, ptype, org_id in rows:
        try:
            close_period(conn, tenant_id, int(employee_id), str(ps), str(pe),
                         period_type=str(ptype or PERIOD_TYPE_MONTHLY),
                         org_id=int(org_id) if org_id is not None else None)
            closed += 1
        except ValueError as exc:
            failed.append({'employee_id': employee_id, 'period_start': str(ps),
                           'period_end': str(pe), 'error': str(exc)})
    return {'scanned': len(rows), 'closed': closed, 'failed': failed}