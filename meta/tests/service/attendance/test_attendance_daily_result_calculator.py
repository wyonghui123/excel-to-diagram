# -*- coding: utf-8 -*-
"""[S5] HCM 日结果派生：attendance_daily_result_calculator 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.6 / §12.8 S25 / S26
范围:
  · 9 种 result_status 判定（NORMAL/LATE/EARLY/ABSENT/MISSING_PUNCH/LEAVE/HOLIDAY/REST/FIELD）
  · leave_minutes 单点换算（DAY × standard_daily_minutes / HOUR × 60）
  · ot_minutes 只聚合 CONFIRMED 加班
  · 重算不删行、calc_version 递增
  · 无考勤组负向用例
"""
import os
from datetime import datetime
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.services.attendance_daily_result_calculator import (
    STATUS_ABSENT,
    STATUS_EARLY,
    STATUS_FIELD,
    STATUS_HOLIDAY,
    STATUS_LATE,
    STATUS_LEAVE,
    STATUS_MISSING_PUNCH,
    STATUS_NORMAL,
    STATUS_REST,
    calculate_daily_result,
    recalculate_range,
)

pytestmark = pytest.mark.unit

WORK_DATE = '2026-12-01'

_SCHEMA = """
CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_start_time VARCHAR(8) NOT NULL DEFAULT '00:00:00',
    standard_daily_minutes INTEGER NOT NULL DEFAULT 480,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_punch_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_time_system_id INTEGER,
    calendar_id INTEGER,
    punch_rule_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE calendars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    day_mask_mon INTEGER NOT NULL DEFAULT 1,
    day_mask_tue INTEGER NOT NULL DEFAULT 1,
    day_mask_wed INTEGER NOT NULL DEFAULT 1,
    day_mask_thu INTEGER NOT NULL DEFAULT 1,
    day_mask_fri INTEGER NOT NULL DEFAULT 1,
    day_mask_sat INTEGER NOT NULL DEFAULT 0,
    day_mask_sun INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE calendar_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    calendar_id INTEGER NOT NULL,
    date DATE NOT NULL,
    day_type VARCHAR(24) NOT NULL,
    ot_rate DECIMAL(6, 2),
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    group_id INTEGER,
    planned_start DATETIME,
    planned_end DATETIME,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'PUBLISHED',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_punch_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    punch_time DATETIME NOT NULL,
    punch_type VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    method VARCHAR(16) NOT NULL DEFAULT 'MANUAL',
    status VARCHAR(16) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE absence_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    absence_type_id INTEGER NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    status VARCHAR(16) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    status VARCHAR(16) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE absence_request_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    quantity DECIMAL(10, 4) NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE overtime_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    approved_minutes INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_exception_appeals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    exception_type VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_daily_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    group_id INTEGER NOT NULL,
    schedule_id INTEGER,
    first_in_at DATETIME,
    last_out_at DATETIME,
    worked_minutes INTEGER NOT NULL DEFAULT 0,
    late_minutes INTEGER NOT NULL DEFAULT 0,
    early_leave_minutes INTEGER NOT NULL DEFAULT 0,
    absent_minutes INTEGER NOT NULL DEFAULT 0,
    ot_minutes INTEGER NOT NULL DEFAULT 0,
    leave_minutes INTEGER NOT NULL DEFAULT 0,
    calc_version INTEGER NOT NULL DEFAULT 0,
    calc_at DATETIME,
    result_status VARCHAR(16) NOT NULL,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (employee_id, work_date)
);
"""

EMPLOYEE_ID = 1001


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.row_factory = None
    c.executescript(_SCHEMA)
    # 基础配置：工时制 STANDARD（日标准 480 分钟）、考勤组 1、成员关系
    c.execute("INSERT INTO attendance_work_time_systems (id, day_start_time, standard_daily_minutes) "
              "VALUES (1, '00:00:00', 480)")
    c.execute("INSERT INTO attendance_punch_rules (id, status) VALUES (1, 'active')")
    c.execute("INSERT INTO calendars (id, status) VALUES (1, 'active')")
    c.execute("INSERT INTO attendance_groups "
              "(id, work_time_system_id, calendar_id, punch_rule_id) VALUES (1, 1, 1, 1)")
    c.execute("INSERT INTO attendance_group_members (group_id, employee_id, effective_from) "
              "VALUES (1, ? , '2026-01-01 00:00:00')", (EMPLOYEE_ID,))
    c.commit()
    yield c
    c.close()


def _add_schedule(conn, status='PUBLISHED'):
    conn.execute(
        "INSERT INTO attendance_schedules "
        "(employee_id, work_date, group_id, planned_start, planned_end, break_minutes, status) "
        "VALUES (?, ?, 1, ?, ?, 60, ?)",
        (EMPLOYEE_ID, WORK_DATE, f'{WORK_DATE} 09:00:00', f'{WORK_DATE} 18:00:00', status),
    )
    conn.commit()


def _add_punch(conn, punch_time, punch_type, status='VALID'):
    conn.execute(
        "INSERT INTO attendance_punch_records (employee_id, punch_time, punch_type, status) "
        "VALUES (?, ?, ?, ?)",
        (EMPLOYEE_ID, f'{WORK_DATE} {punch_time}', punch_type, status),
    )
    conn.commit()


def _add_leave(conn, quantity, unit, status='approved'):
    cur_type = conn.execute(
        "INSERT INTO absence_types (unit) VALUES (?)", (unit,),
    )
    cur = conn.execute(
        "INSERT INTO absence_requests (employee_id, absence_type_id, unit, status) "
        "VALUES (?, ?, ?, ?)",
        (EMPLOYEE_ID, cur_type.lastrowid, unit, status),
    )
    conn.execute(
        "INSERT INTO absence_request_days (request_id, work_date, quantity) VALUES (?, ?, ?)",
        (cur.lastrowid, WORK_DATE, quantity),
    )
    conn.commit()


def _add_ot(conn, minutes, status='CONFIRMED', work_date=WORK_DATE):
    conn.execute(
        "INSERT INTO overtime_records (employee_id, work_date, approved_minutes, status) "
        "VALUES (?, ?, ?, ?)",
        (EMPLOYEE_ID, work_date, minutes, status),
    )
    conn.commit()


def _add_appeal(conn, exception_type, status='approved', work_date=WORK_DATE):
    conn.execute(
        "INSERT INTO attendance_exception_appeals "
        "(employee_id, work_date, exception_type, status) VALUES (?, ?, ?, ?)",
        (EMPLOYEE_ID, work_date, exception_type, status),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# 状态判定
# ---------------------------------------------------------------------------

def test_normal_day(conn):
    _add_schedule(conn)
    _add_punch(conn, '08:55:00', 'IN')
    _add_punch(conn, '18:05:00', 'OUT')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_NORMAL
    assert result['worked_minutes'] == 490  # 08:55~18:05 共 550 分钟，扣休息 60 分钟
    assert result['late_minutes'] == 0
    assert result['absent_minutes'] == 0


def test_late(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:30:00', 'IN')
    _add_punch(conn, '18:00:00', 'OUT')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_LATE
    assert result['late_minutes'] == 30


def test_early_leave(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN')
    _add_punch(conn, '17:00:00', 'OUT')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_EARLY
    assert result['early_leave_minutes'] == 60


def test_late_waived_by_approved_appeal(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:30:00', 'IN')
    _add_punch(conn, '18:00:00', 'OUT')
    _add_appeal(conn, 'LATE', status='approved')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['late_minutes'] == 0
    assert result['result_status'] == STATUS_NORMAL


def test_early_leave_waived_by_approved_appeal(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN')
    _add_punch(conn, '17:00:00', 'OUT')
    _add_appeal(conn, 'EARLY', status='approved')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['early_leave_minutes'] == 0
    assert result['result_status'] == STATUS_NORMAL


def test_appeal_type_is_exclusive(conn):
    """LATE 申诉不影响早退判定（整天整类全免，不是整天全免）。"""
    _add_schedule(conn)
    _add_punch(conn, '09:30:00', 'IN')
    _add_punch(conn, '17:00:00', 'OUT')
    _add_appeal(conn, 'LATE', status='approved')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['late_minutes'] == 0
    assert result['early_leave_minutes'] == 60
    assert result['result_status'] == STATUS_EARLY


@pytest.mark.parametrize('status', ['draft', 'submitted', 'rejected', 'cancelled'])
def test_unapproved_appeal_does_not_waive(conn, status):
    _add_schedule(conn)
    _add_punch(conn, '09:30:00', 'IN')
    _add_punch(conn, '18:00:00', 'OUT')
    _add_appeal(conn, 'LATE', status=status)

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['late_minutes'] == 30
    assert result['result_status'] == STATUS_LATE


def test_missing_punch(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_MISSING_PUNCH
    assert result['worked_minutes'] == 0


def test_absent(conn):
    _add_schedule(conn)

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_ABSENT
    assert result['absent_minutes'] == 480


def test_leave_full_day(conn):
    _add_schedule(conn)
    _add_leave(conn, 1, 'DAY')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_LEAVE
    assert result['leave_minutes'] == 480
    assert result['absent_minutes'] == 0


def test_leave_hour_conversion(conn):
    _add_schedule(conn)
    _add_leave(conn, 2, 'HOUR')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['leave_minutes'] == 120


def test_leave_not_approved_ignored(conn):
    _add_schedule(conn)
    _add_leave(conn, 1, 'DAY', status='PENDING')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['leave_minutes'] == 0
    assert result['result_status'] == STATUS_ABSENT


def test_holiday(conn):
    _add_schedule(conn)
    conn.execute("INSERT INTO calendar_days (calendar_id, date, day_type) "
                 "VALUES (1, ?, 'statutory_holiday')", (WORK_DATE,))
    conn.commit()
    _add_punch(conn, '09:00:00', 'IN')
    _add_punch(conn, '18:00:00', 'OUT')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_HOLIDAY


def test_rest_day(conn):
    conn.execute("INSERT INTO calendar_days (calendar_id, date, day_type) "
                 "VALUES (1, ?, 'holiday')", (WORK_DATE,))
    conn.commit()

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_REST
    assert result['absent_minutes'] == 0


def test_field_without_schedule(conn):
    _add_punch(conn, '10:00:00', 'IN')
    _add_punch(conn, '16:00:00', 'OUT')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_FIELD


# ---------------------------------------------------------------------------
# 口径与幂等
# ---------------------------------------------------------------------------

def test_ot_minutes_only_confirmed(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN')
    _add_punch(conn, '18:00:00', 'OUT')
    _add_ot(conn, 60)
    _add_ot(conn, 30)
    _add_ot(conn, 90, status='REVERSED')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['ot_minutes'] == 90


def test_recalc_increments_version_single_row(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN')
    _add_punch(conn, '18:00:00', 'OUT')

    first = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)
    second = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert first['calc_version'] == 1
    assert second['calc_version'] == 2
    rows = conn.execute(
        "SELECT COUNT(*), MAX(calc_version) FROM attendance_daily_results").fetchone()
    assert rows[0] == 1
    assert rows[1] == 2


def test_no_group_raises(conn):
    conn.execute("DELETE FROM attendance_group_members")
    conn.commit()

    with pytest.raises(ValueError, match='ATTENDANCE_GROUP_MISSING'):
        calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)


# ---------------------------------------------------------------------------
# 日历周掩码派生
# ---------------------------------------------------------------------------

def test_weekend_mask_derived_rest(conn):
    # 2026-12-05 为周六，日历默认 sat/sun=0 → 无例外日时派生 REST
    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, '2026-12-05')

    assert result['result_status'] == STATUS_REST
    assert result['absent_minutes'] == 0


def test_makeup_workday_exception(conn):
    # 例外日 workday → MAKEUP_WORKDAY，按工作日判定（无排班无打卡 → ABSENT）
    conn.execute("INSERT INTO calendar_days (calendar_id, date, day_type) "
                 "VALUES (1, '2026-12-05', 'workday')")
    conn.commit()

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, '2026-12-05')

    assert result['result_status'] == STATUS_ABSENT
    assert result['absent_minutes'] == 480


# ---------------------------------------------------------------------------
# fail-closed（AC20）
# ---------------------------------------------------------------------------

def test_calendar_missing_raises(conn):
    conn.execute("UPDATE calendars SET status='inactive'")
    conn.commit()

    with pytest.raises(ValueError, match='CALENDAR_MISSING'):
        calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)


def test_work_time_system_missing_raises(conn):
    conn.execute("UPDATE attendance_groups SET work_time_system_id=NULL")
    conn.commit()

    with pytest.raises(ValueError, match='WORK_TIME_SYSTEM_MISSING'):
        calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)


def test_punch_rule_missing_raises(conn):
    conn.execute("UPDATE attendance_groups SET punch_rule_id=NULL")
    conn.commit()

    with pytest.raises(ValueError, match='PUNCH_RULE_MISSING'):
        calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)


# ---------------------------------------------------------------------------
# 关账写保护（AC25）
# ---------------------------------------------------------------------------

def test_period_closed_blocks_write(conn):
    conn.execute(
        "INSERT INTO attendance_period_summaries "
        "(employee_id, period_start, period_end, status) "
        "VALUES (?, '2026-12-01', '2026-12-31', 'CLOSED')",
        (EMPLOYEE_ID,))
    conn.commit()

    with pytest.raises(ValueError, match='PAYROLL_PERIOD_CLOSED'):
        calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)


# ---------------------------------------------------------------------------
# 批量重算入口（N5）
# ---------------------------------------------------------------------------

def test_recalculate_range_covers_all_days(conn):
    # 2026-11-30(周一) ~ 2026-12-06(周日)：5 个工作日 + 2 个休息日
    summary = recalculate_range(conn, 1, [EMPLOYEE_ID], '2026-11-30', '2026-12-06')

    assert summary['employee_count'] == 1
    assert summary['day_count'] == 7
    assert summary['processed'] == 7
    assert summary['failed'] == 0
    assert summary['skipped'] == 0
    statuses = {row['work_date']: row['result_status'] for row in summary['results']}
    assert statuses['2026-12-05'] == STATUS_REST
    assert statuses['2026-12-06'] == STATUS_REST
    assert statuses['2026-12-01'] == STATUS_ABSENT
    assert all(row['calc_version'] == 1 for row in summary['results'])
    rows = conn.execute(
        "SELECT COUNT(*) FROM attendance_daily_results").fetchone()
    assert rows[0] == 7


def test_recalculate_range_only_workdays(conn):
    summary = recalculate_range(
        conn, 1, [EMPLOYEE_ID], '2026-11-30', '2026-12-06', only_workdays=True)

    assert summary['day_count'] == 7
    assert summary['processed'] == 5
    dates = [row['work_date'] for row in summary['results']]
    assert '2026-12-05' not in dates
    assert '2026-12-06' not in dates


def test_recalculate_range_repeats_increment_version(conn):
    first = recalculate_range(conn, 1, [EMPLOYEE_ID], '2026-12-01', '2026-12-01')
    second = recalculate_range(conn, 1, [EMPLOYEE_ID], '2026-12-01', '2026-12-01')

    assert first['results'][0]['calc_version'] == 1
    assert second['results'][0]['calc_version'] == 2


def test_recalculate_range_invalid_range_raises(conn):
    with pytest.raises(ValueError, match='INVALID_DATE_RANGE'):
        recalculate_range(conn, 1, [EMPLOYEE_ID], '2026-12-07', '2026-12-01')


def test_recalculate_range_skips_other_group(conn):
    conn.execute("INSERT INTO attendance_groups (id, work_time_system_id, calendar_id, punch_rule_id) "
                 "VALUES (2, 1, 1, 1)")
    conn.commit()

    summary = recalculate_range(
        conn, 1, [EMPLOYEE_ID], '2026-12-01', '2026-12-01', group_id=2)

    assert summary['processed'] == 0
    assert summary['skipped'] == 1


def test_recalculate_range_collects_errors_and_continues(conn):
    # 12-01 已关账 → 该日失败；其余日期仍重算
    conn.execute(
        "INSERT INTO attendance_period_summaries "
        "(employee_id, period_start, period_end, status) "
        "VALUES (?, '2026-12-01', '2026-12-01', 'CLOSED')",
        (EMPLOYEE_ID,))
    conn.commit()

    summary = recalculate_range(conn, 1, [EMPLOYEE_ID], '2026-12-01', '2026-12-02')

    assert summary['processed'] == 1
    assert summary['failed'] == 1
    assert 'PAYROLL_PERIOD_CLOSED' in summary['errors'][0]['error']
    assert summary['errors'][0]['work_date'] == '2026-12-01'


def test_recalculate_range_empty_employee_list(conn):
    summary = recalculate_range(conn, 1, [], '2026-12-01', '2026-12-02')

    assert summary['employee_count'] == 0
    assert summary['processed'] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM attendance_daily_results").fetchone()[0] == 0


def test_invalid_punch_ignored(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN', status='INVALID')
    _add_punch(conn, '18:00:00', 'OUT', status='INVALID')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_ABSENT
    assert result['worked_minutes'] == 0

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
