# -*- coding: utf-8 -*-
"""[S5] HCM 结果与薪资：考勤日结果派生计算。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.6 / §12.8 S25 / S26

口径（单一事实）:
  · `leave_minutes` 只在此单点换算：DAY × standard_daily_minutes、HOUR × 60，
    读取 `absence_request_days`（仅 APPROVED 请假单），不接收外部录入。
  · `ot_minutes` 只聚合 `overtime_records.approved_minutes`（status=CONFIRMED），
    不由打卡时间推算（K3/R7）。
  · 重算不删行：`INSERT ... ON CONFLICT(employee_id, work_date) DO UPDATE`
    刷新指标并递增 `calc_version`（R4）。

状态判定优先级（workday）:
  LEAVE（整天请假无出勤）> MISSING_PUNCH（缺卡）> LATE > EARLY > ABSENT > NORMAL；
  无排班但有打卡 → FIELD（自由/外勤）；法定节假日 → HOLIDAY；非工作日 → REST。
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Tuple

from meta.core.event_names import ATTENDANCE_DAILY_RESULT_CALCULATED
from meta.core.event_outbox import emit_platform_event
from meta.services.holiday_calendar_service import (
    DAY_TYPE_HOLIDAY as _DAY_TYPE_HOLIDAY,
    DAY_TYPE_STATUTORY_HOLIDAY as _DAY_TYPE_STATUTORY,
    DAY_TYPE_WORKDAY as _DAY_TYPE_WORKDAY,
    list_workdays,
    resolve_group_calendar_id,
    resolve_group_day_type,
)
from meta.core.coercion import now_str

# result_status 取值（与 enum_type_id attendance_result_status 对齐）
STATUS_NORMAL = 'NORMAL'
STATUS_LATE = 'LATE'
STATUS_EARLY = 'EARLY'
STATUS_ABSENT = 'ABSENT'
STATUS_MISSING_PUNCH = 'MISSING_PUNCH'
STATUS_LEAVE = 'LEAVE'
STATUS_HOLIDAY = 'HOLIDAY'
STATUS_REST = 'REST'
STATUS_FIELD = 'FIELD'

_SCHEDULE_STATUSES = ('DRAFT', 'PUBLISHED', 'COMPLETED')
_DEFAULT_DAY_START = '00:00:00'


def _parse_dt(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return datetime.fromisoformat(text.replace(' ', 'T'))


def _parse_day_start(value: Any) -> time:
    text = str(value).strip() if value else _DEFAULT_DAY_START
    parts = text.split(':')
    hour = int(parts[0]) if len(parts) > 0 else 0
    minute = int(parts[1]) if len(parts) > 1 else 0
    second = int(parts[2]) if len(parts) > 2 else 0
    return time(hour, minute, second)


def _day_window(work_date: str, day_start: time):
    base = date.fromisoformat(str(work_date))
    start = datetime.combine(base, day_start)
    return start, start + timedelta(days=1)


def _resolve_group_id(conn: sqlite3.Connection, tenant_id: int,
                      employee_id: int, work_date: str) -> int:
    row = conn.execute(
        'SELECT gm.group_id FROM attendance_group_members gm '
        'WHERE gm.tenant_id=? AND gm.employee_id=? '
        '  AND (gm.effective_from IS NULL OR date(gm.effective_from)<=?) '
        '  AND (gm.effective_to IS NULL OR date(gm.effective_to)>=?) '
        'ORDER BY gm.effective_from DESC, gm.id DESC LIMIT 1',
        (tenant_id, employee_id, work_date, work_date),
    ).fetchone()
    if not row or row[0] is None:
        raise ValueError('ATTENDANCE_GROUP_MISSING: employee has no group on work date')
    return int(row[0])


def _load_time_system(conn: sqlite3.Connection, tenant_id: int,
                      group_id: int) -> Dict[str, Any]:
    row = conn.execute(
        'SELECT wts.day_start_time, wts.standard_daily_minutes '
        'FROM attendance_work_time_systems wts '
        'JOIN attendance_groups g ON g.work_time_system_id=wts.id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if not row:
        # fail-closed：缺制度不得回退默认班次
        raise ValueError('WORK_TIME_SYSTEM_MISSING: attendance group has no work time system')
    return {
        'day_start_time': row[0] or _DEFAULT_DAY_START,
        # 默认值真源 = attendance_work_time_system.yaml
        # `standard_daily_minutes.default: 480`（required + DB NOT NULL 同值）
        'standard_daily_minutes': int(row[1]),
    }


def _check_punch_rule(conn: sqlite3.Connection, tenant_id: int, group_id: int) -> None:
    """日结 fail-closed：考勤组必须绑定 ACTIVE 打卡规则。"""
    row = conn.execute(
        'SELECT p.status FROM attendance_groups g '
        'JOIN attendance_punch_rules p ON p.id=g.punch_rule_id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if not row or str(row[0] or '').lower() != 'active':
        raise ValueError('PUNCH_RULE_MISSING: attendance group has no active punch rule')


def _assert_period_open(conn: sqlite3.Connection, tenant_id: int,
                        employee_id: int, work_date: str) -> None:
    """关账写保护：周期汇总已 CLOSED/EXPORTED 时拒绝写入日结果。"""
    row = conn.execute(
        'SELECT 1 FROM attendance_period_summaries '
        'WHERE tenant_id=? AND employee_id=? '
        '  AND period_start<=? AND period_end>=? '
        "  AND status IN ('CLOSED', 'EXPORTED') LIMIT 1",
        (tenant_id, employee_id, work_date, work_date),
    ).fetchone()
    if row:
        raise ValueError('PAYROLL_PERIOD_CLOSED: period already closed for work date')


def _load_day_type(conn: sqlite3.Connection, tenant_id: int,
                   group_id: int, work_date: str) -> Tuple[str, Optional[float]]:
    """派生日类型：统一委托 holiday_calendar_service（单一事实）。

    Returns:
        (day_type, calendar_day.ot_rate 覆盖值|None)

    Raises:
        ValueError: 考勤组未绑定日历 / 日历非 ACTIVE / 例外日类型未知。
    """
    return resolve_group_day_type(conn, tenant_id, group_id, work_date)


def resolve_employee_calendar(conn: sqlite3.Connection, tenant_id: int,
                              employee_id: int, work_date: str) -> Dict[str, Any]:
    """解析员工当日考勤组与派生日类型（供加班倍率等下游复用）。"""
    group_id = _resolve_group_id(conn, tenant_id, employee_id, work_date)
    day_type, ot_rate = _load_day_type(conn, tenant_id, group_id, work_date)
    return {'group_id': group_id, 'day_type': day_type, 'ot_rate': ot_rate}


def _load_schedule(conn: sqlite3.Connection, tenant_id: int,
                   employee_id: int, work_date: str) -> Optional[Dict[str, Any]]:
    marks = ', '.join('?' for _ in _SCHEDULE_STATUSES)
    row = conn.execute(
        'SELECT id, planned_start, planned_end, break_minutes, status '
        'FROM attendance_schedules '
        f'WHERE tenant_id=? AND employee_id=? AND work_date=? AND status IN ({marks}) '
        'ORDER BY id DESC LIMIT 1',
        (tenant_id, employee_id, work_date) + _SCHEDULE_STATUSES,
    ).fetchone()
    if not row:
        return None
    return {
        'id': int(row[0]),
        'planned_start': row[1],
        'planned_end': row[2],
        'break_minutes': int(row[3] or 0),
        'status': row[4],
    }


def _load_punches(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                  window_start: datetime, window_end: datetime) -> List[Dict[str, Any]]:
    rows = conn.execute(
        'SELECT punch_time, punch_type FROM attendance_punch_records '
        'WHERE tenant_id=? AND employee_id=? AND status=? '
        '  AND punch_time>=? AND punch_time<? ORDER BY punch_time',
        (tenant_id, employee_id, 'VALID',
         window_start.strftime('%Y-%m-%d %H:%M:%S'),
         window_end.strftime('%Y-%m-%d %H:%M:%S')),
    ).fetchall()
    return [{'punch_time': _parse_dt(r[0]), 'punch_type': (r[1] or '').upper()}
            for r in rows]


def _load_leave_minutes(conn: sqlite3.Connection, tenant_id: int,
                        employee_id: int, work_date: str,
                        standard_daily_minutes: int) -> int:
    rows = conn.execute(
        'SELECT d.quantity, t.unit FROM absence_request_days d '
        'JOIN absence_requests r ON r.id=d.request_id '
        'JOIN absence_types t ON t.id=r.absence_type_id '
        'WHERE d.tenant_id=? AND r.tenant_id=? AND t.tenant_id=? '
        '  AND r.employee_id=? AND d.work_date=? AND r.status=?',
        (tenant_id, tenant_id, tenant_id, employee_id, work_date, 'approved'),
    ).fetchall()
    total = 0.0
    for quantity, unit in rows:
        qty = float(quantity or 0)
        if str(unit).upper() == 'HOUR':
            total += qty * 60
        elif str(unit).upper() == 'DAY':
            total += qty * standard_daily_minutes
        else:
            total += qty
    return int(round(total))


def _load_waivers(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                  work_date: str) -> Tuple[bool, bool]:
    """读取已通过申诉的免罚类型（整天整类全免；V1 不做分钟级减免）。

    Returns:
        (waive_late, waive_early_leave)
    """
    rows = conn.execute(
        'SELECT exception_type FROM attendance_exception_appeals '
        'WHERE tenant_id=? AND employee_id=? AND work_date=? AND status=?',
        (tenant_id, employee_id, work_date, 'approved'),
    ).fetchall()
    types = {str(row[0]).upper() for row in rows}
    return 'LATE' in types, 'EARLY' in types


def _load_ot_minutes(conn: sqlite3.Connection, tenant_id: int,
                     employee_id: int, work_date: str) -> int:
    row = conn.execute(
        'SELECT COALESCE(SUM(approved_minutes), 0) FROM overtime_records '
        'WHERE tenant_id=? AND employee_id=? AND work_date=? AND status=?',
        (tenant_id, employee_id, work_date, 'CONFIRMED'),
    ).fetchone()
    return int(row[0] or 0) if row else 0


def _scheduled_minutes(schedule: Optional[Dict[str, Any]],
                       standard_daily_minutes: int) -> int:
    if not schedule:
        return standard_daily_minutes
    start = _parse_dt(schedule.get('planned_start'))
    end = _parse_dt(schedule.get('planned_end'))
    if not start or not end or end <= start:
        return standard_daily_minutes
    span = int((end - start).total_seconds() // 60) - int(schedule.get('break_minutes') or 0)
    return max(0, span)


def _judge_status(day_type: str, schedule: Optional[Dict[str, Any]],
                  punches: List[Dict[str, Any]], leave_minutes: int,
                  worked_minutes: int, late_minutes: int,
                  early_leave_minutes: int) -> str:
    if day_type == _DAY_TYPE_STATUTORY:
        return STATUS_HOLIDAY
    if day_type == _DAY_TYPE_HOLIDAY:
        return STATUS_REST
    if not schedule:
        if punches:
            return STATUS_FIELD
        return STATUS_LEAVE if leave_minutes > 0 else STATUS_ABSENT

    if not punches:
        return STATUS_LEAVE if leave_minutes > 0 else STATUS_ABSENT

    has_in = any(p['punch_type'] == 'IN' for p in punches)
    has_out = any(p['punch_type'] == 'OUT' for p in punches)
    if not (has_in and has_out):
        return STATUS_MISSING_PUNCH
    if leave_minutes > 0 and worked_minutes == 0:
        return STATUS_LEAVE
    if late_minutes > 0:
        return STATUS_LATE
    if early_leave_minutes > 0:
        return STATUS_EARLY
    return STATUS_NORMAL


def calculate_daily_result(conn: sqlite3.Connection, tenant_id: int,
                           employee_id: int, work_date: str) -> Dict[str, Any]:
    """计算并落库单个员工单日的考勤结果。

    幂等重算：同一 (employee_id, work_date) 只会存在一行，重算递增 `calc_version`。
    调用方负责事务提交。
    """
    group_id = _resolve_group_id(conn, tenant_id, employee_id, str(work_date))
    _assert_period_open(conn, tenant_id, employee_id, str(work_date))
    time_system = _load_time_system(conn, tenant_id, group_id)
    _check_punch_rule(conn, tenant_id, group_id)
    standard_minutes = time_system['standard_daily_minutes']
    day_start = _parse_day_start(time_system['day_start_time'])
    window_start, window_end = _day_window(str(work_date), day_start)

    day_type, _calendar_ot_rate = _load_day_type(
        conn, tenant_id, group_id, str(work_date))
    schedule = _load_schedule(conn, tenant_id, employee_id, str(work_date))
    punches = _load_punches(conn, tenant_id, employee_id, window_start, window_end)

    schedule_minutes = _scheduled_minutes(schedule, standard_minutes)
    leave_minutes = _load_leave_minutes(
        conn, tenant_id, employee_id, str(work_date), standard_minutes)
    ot_minutes = _load_ot_minutes(conn, tenant_id, employee_id, str(work_date))

    in_times = [p['punch_time'] for p in punches if p['punch_type'] == 'IN']
    out_times = [p['punch_time'] for p in punches if p['punch_type'] == 'OUT']
    first_in = min(in_times) if in_times else None
    last_out = max(out_times) if out_times else None

    break_minutes = int(schedule.get('break_minutes') or 0) if schedule else 0
    worked_minutes = 0
    if first_in and last_out and last_out > first_in:
        worked_minutes = max(
            0, int((last_out - first_in).total_seconds() // 60) - break_minutes)

    late_minutes = 0
    early_leave_minutes = 0
    if schedule:
        planned_start = _parse_dt(schedule.get('planned_start'))
        planned_end = _parse_dt(schedule.get('planned_end'))
        if planned_start and first_in and first_in > planned_start:
            late_minutes = int((first_in - planned_start).total_seconds() // 60)
        if planned_end and last_out and last_out < planned_end:
            early_leave_minutes = int((planned_end - last_out).total_seconds() // 60)

    # 申诉免罚：审批通过的申诉对该日该类异常整类免罚（LATE / EARLY）
    waive_late, waive_early = _load_waivers(
        conn, tenant_id, employee_id, str(work_date))
    if waive_late:
        late_minutes = 0
    if waive_early:
        early_leave_minutes = 0

    if day_type in (_DAY_TYPE_STATUTORY, _DAY_TYPE_HOLIDAY):
        absent_minutes = 0
    else:
        absent_minutes = max(0, schedule_minutes - worked_minutes - leave_minutes)

    result_status = _judge_status(
        day_type, schedule, punches, leave_minutes,
        worked_minutes, late_minutes, early_leave_minutes)

    if result_status == STATUS_ABSENT:
        absent_minutes = max(0, schedule_minutes - leave_minutes)

    payload = {
        'tenant_id': tenant_id,
        'employee_id': employee_id,
        'work_date': str(work_date),
        'group_id': group_id,
        'schedule_id': schedule['id'] if schedule else None,
        'first_in_at': first_in.strftime('%Y-%m-%d %H:%M:%S') if first_in else None,
        'last_out_at': last_out.strftime('%Y-%m-%d %H:%M:%S') if last_out else None,
        'worked_minutes': worked_minutes,
        'late_minutes': late_minutes,
        'early_leave_minutes': early_leave_minutes,
        'absent_minutes': absent_minutes,
        'ot_minutes': ot_minutes,
        'leave_minutes': leave_minutes,
        'result_status': result_status,
        'calc_at': now_str(),
    }

    cols = ', '.join(payload.keys())
    marks = ', '.join('?' for _ in payload)
    conn.execute(
        f'INSERT INTO attendance_daily_results ({cols}, calc_version) '
        f'VALUES ({marks}, 1) '
        'ON CONFLICT(employee_id, work_date) DO UPDATE SET '
        'group_id=excluded.group_id, schedule_id=excluded.schedule_id, '
        'first_in_at=excluded.first_in_at, last_out_at=excluded.last_out_at, '
        'worked_minutes=excluded.worked_minutes, late_minutes=excluded.late_minutes, '
        'early_leave_minutes=excluded.early_leave_minutes, '
        'absent_minutes=excluded.absent_minutes, ot_minutes=excluded.ot_minutes, '
        'leave_minutes=excluded.leave_minutes, result_status=excluded.result_status, '
        'calc_at=excluded.calc_at, '
        'calc_version=attendance_daily_results.calc_version+1, '
        'updated_at=excluded.calc_at',
        tuple(payload.values()),
    )

    row = conn.execute(
        'SELECT id, calc_version FROM attendance_daily_results '
        'WHERE tenant_id=? AND employee_id=? AND work_date=? LIMIT 1',
        (tenant_id, employee_id, str(work_date)),
    ).fetchone()
    result = dict(payload)
    result['calc_version'] = int(row[1]) if row else 1
    # §11 事件：日结果派生完成（含重算）；calc_version 作为幂等后缀
    if row:
        emit_platform_event(
            conn, ATTENDANCE_DAILY_RESULT_CALCULATED, 'attendance_daily_result',
            row[0],
            {'employee_id': employee_id, 'work_date': str(work_date),
             'result_status': result_status, 'worked_minutes': worked_minutes,
             'late_minutes': late_minutes,
             'early_leave_minutes': early_leave_minutes,
             'absent_minutes': absent_minutes, 'ot_minutes': ot_minutes,
             'leave_minutes': leave_minutes,
             'calc_version': result['calc_version']},
            dedupe_suffix=result['calc_version'],
        )
    return result


# ---------------------------------------------------------------------------
# 批量 / 增量重算入口（N5：日结支持批量与增量重算）
# ---------------------------------------------------------------------------

def recalculate_range(conn: sqlite3.Connection, tenant_id: int,
                      employee_ids: List[int],
                      work_date_from: Any, work_date_to: Any,
                      only_workdays: bool = False,
                      group_id: Optional[int] = None) -> Dict[str, Any]:
    """批量重算区间内每个员工的日结果（幂等，可反复执行）。

    Args:
        employee_ids: 员工 id 列表；空列表直接返回零计数。
        only_workdays: True 时仅重算计薪工作日（普通工作日 + 调休上班日）。
        group_id: 非空时仅重算解析到该考勤组的员工，其余计入 ``skipped``。

    Returns:
        {'employee_count', 'day_count', 'processed', 'failed', 'skipped',
         'results': [{'employee_id','work_date','result_status','calc_version'}],
         'errors': [{'employee_id','work_date','error'}]}

    单日失败（规则缺失 / 周期已关账等）不中断批量：错误按员工+日期收集，
    调用方据此重试或人工处理。调用方负责事务提交。
    """
    start_text = str(work_date_from)[:10]
    end_text = str(work_date_to)[:10]
    start = date.fromisoformat(start_text)
    end = date.fromisoformat(end_text)
    if end < start:
        raise ValueError('INVALID_DATE_RANGE: %s > %s' % (start_text, end_text))

    all_dates = [(start + timedelta(days=offset)).isoformat()
                 for offset in range((end - start).days + 1)]

    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    skipped = 0

    for employee_id in employee_ids:
        try:
            resolved_group_id = _resolve_group_id(conn, tenant_id, employee_id, start_text)
        except ValueError as exc:
            errors.append({'employee_id': employee_id, 'work_date': start_text,
                           'error': str(exc)})
            continue
        if group_id is not None and resolved_group_id != group_id:
            skipped += 1
            continue

        dates = all_dates
        if only_workdays:
            try:
                calendar_id = resolve_group_calendar_id(
                    conn, tenant_id, resolved_group_id)
                dates = list_workdays(
                    conn, tenant_id, calendar_id, start_text, end_text)
            except ValueError as exc:
                errors.append({'employee_id': employee_id, 'work_date': start_text,
                               'error': str(exc)})
                continue

        for work_date in dates:
            try:
                row = calculate_daily_result(
                    conn, tenant_id, employee_id, work_date)
            except ValueError as exc:
                errors.append({'employee_id': employee_id, 'work_date': work_date,
                               'error': str(exc)})
                continue
            results.append({
                'employee_id': employee_id,
                'work_date': work_date,
                'result_status': row['result_status'],
                'calc_version': row['calc_version'],
            })

    return {
        'employee_count': len(employee_ids),
        'day_count': len(all_dates),
        'processed': len(results),
        'failed': len(errors),
        'skipped': skipped,
        'results': results,
        'errors': errors,
    }