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
import sqlite3
from datetime import datetime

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
CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_time_system_id INTEGER,
    calendar_id INTEGER,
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
CREATE TABLE absence_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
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
    c = sqlite3.connect(':memory:')
    c.row_factory = None
    c.executescript(_SCHEMA)
    # 基础配置：工时制 STANDARD（日标准 480 分钟）、考勤组 1、成员关系
    c.execute("INSERT INTO attendance_work_time_systems (id, day_start_time, standard_daily_minutes) "
              "VALUES (1, '00:00:00', 480)")
    c.execute("INSERT INTO attendance_groups (id, work_time_system_id, calendar_id) VALUES (1, 1, 1)")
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


def _add_leave(conn, quantity, unit, status='APPROVED'):
    cur = conn.execute(
        "INSERT INTO absence_requests (employee_id, unit, status) VALUES (?, ?, ?)",
        (EMPLOYEE_ID, unit, status),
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

    with pytest.raises(ValueError, match='NO_ATTENDANCE_GROUP'):
        calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)


def test_invalid_punch_ignored(conn):
    _add_schedule(conn)
    _add_punch(conn, '09:00:00', 'IN', status='INVALID')
    _add_punch(conn, '18:00:00', 'OUT', status='INVALID')

    result = calculate_daily_result(conn, 1, EMPLOYEE_ID, WORK_DATE)

    assert result['result_status'] == STATUS_ABSENT
    assert result['worked_minutes'] == 0