# -*- coding: utf-8 -*-
"""[S5] HCM 周期汇总关账：attendance_period_summary_service 单元测试。

覆盖:
  · 指标聚合（scheduled/attended/worked/ot/late/early/absent）
  · leave_days 换算（leave_minutes / standard_daily_minutes）
  · 加班上限预警 true / false（含 cap=0 不预警）
  · comp_time EARN / USE 汇总
  · CLOSED 再关账 / 非法周期类型负向
  · get_period_summary 读回、OPEN 行升级为 CLOSED
"""
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.services.attendance_period_summary_service import (
    PERIOD_TYPE_CUSTOM,
    PERIOD_TYPE_MONTHLY,
    STATUS_CLOSED,
    STATUS_OPEN,
    close_period,
    get_period_summary,
)

pytestmark = pytest.mark.unit

EMPLOYEE_ID = 2001
PERIOD_START = '2026-12-01'
PERIOD_END = '2026-12-31'

_SCHEMA = """
CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    period_type VARCHAR(24) NOT NULL DEFAULT 'MONTHLY',
    scheduled_days INTEGER NOT NULL DEFAULT 0,
    attended_days INTEGER NOT NULL DEFAULT 0,
    worked_minutes INTEGER NOT NULL DEFAULT 0,
    ot_minutes INTEGER NOT NULL DEFAULT 0,
    late_count INTEGER NOT NULL DEFAULT 0,
    early_count INTEGER NOT NULL DEFAULT 0,
    absent_days INTEGER NOT NULL DEFAULT 0,
    leave_days DECIMAL(10, 4) NOT NULL DEFAULT 0,
    comp_time_earned INTEGER NOT NULL DEFAULT 0,
    comp_time_used INTEGER NOT NULL DEFAULT 0,
    is_ot_cap_exceeded INTEGER NOT NULL DEFAULT 0,
    closed_at DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (employee_id, period_start, period_end)
);
CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_start_time VARCHAR(8) NOT NULL DEFAULT '00:00:00',
    standard_daily_minutes INTEGER NOT NULL DEFAULT 480,
    ot_cap_minutes_per_month INTEGER NOT NULL DEFAULT 0,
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
CREATE TABLE attendance_daily_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    group_id INTEGER,
    schedule_id INTEGER,
    first_in_at DATETIME,
    last_out_at DATETIME,
    worked_minutes INTEGER NOT NULL DEFAULT 0,
    late_minutes INTEGER NOT NULL DEFAULT 0,
    early_leave_minutes INTEGER NOT NULL DEFAULT 0,
    absent_minutes INTEGER NOT NULL DEFAULT 0,
    ot_minutes INTEGER NOT NULL DEFAULT 0,
    leave_minutes INTEGER NOT NULL DEFAULT 0,
    result_status VARCHAR(16) NOT NULL,
    calc_version INTEGER NOT NULL DEFAULT 0,
    calc_at DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (employee_id, work_date)
);
CREATE TABLE comp_time_ledgers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    event_type VARCHAR(16) NOT NULL,
    minutes INTEGER NOT NULL DEFAULT 0,
    effective_date DATE,
    source_type VARCHAR(32),
    source_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.row_factory = None
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO attendance_work_time_systems "
              "(id, standard_daily_minutes, ot_cap_minutes_per_month) "
              "VALUES (1, 480, 120)")
    c.execute("INSERT INTO attendance_groups (id, work_time_system_id, calendar_id) "
              "VALUES (1, 1, 1)")
    c.execute("INSERT INTO attendance_group_members "
              "(group_id, employee_id, effective_from, effective_to) "
              "VALUES (1, ?, '2026-01-01 00:00:00', NULL)", (EMPLOYEE_ID,))
    c.commit()
    yield c
    c.close()


def _add_result(conn, work_date, status, worked=0, late=0, early=0, ot=0,
                leave=0, employee_id=EMPLOYEE_ID):
    conn.execute(
        "INSERT INTO attendance_daily_results "
        "(employee_id, work_date, group_id, worked_minutes, late_minutes, "
        " early_leave_minutes, ot_minutes, leave_minutes, result_status, tenant_id) "
        "VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 1)",
        (employee_id, work_date, worked, late, early, ot, leave, status),
    )
    conn.commit()


def _add_comp(conn, event_type, minutes, effective_date):
    conn.execute(
        "INSERT INTO comp_time_ledgers (employee_id, event_type, minutes, effective_date) "
        "VALUES (?, ?, ?, ?)",
        (EMPLOYEE_ID, event_type, minutes, effective_date),
    )
    conn.commit()


def _seed_mixed_month(conn):
    _add_result(conn, '2026-12-01', 'NORMAL', worked=480, ot=60)
    _add_result(conn, '2026-12-02', 'LATE', worked=470, late=10, ot=30)
    _add_result(conn, '2026-12-03', 'EARLY', worked=440, early=40)
    _add_result(conn, '2026-12-04', 'ABSENT')
    _add_result(conn, '2026-12-05', 'LEAVE', leave=480)
    _add_result(conn, '2026-12-06', 'HOLIDAY')
    _add_result(conn, '2026-12-07', 'REST')


def test_close_period_aggregates_metrics(conn):
    _seed_mixed_month(conn)

    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    assert summary['id'] is not None
    assert summary['status'] == STATUS_CLOSED
    assert summary['scheduled_days'] == 5     # 排除 HOLIDAY / REST
    assert summary['attended_days'] == 3      # NORMAL / LATE / EARLY 且 worked>0
    assert summary['worked_minutes'] == 1390
    assert summary['ot_minutes'] == 90
    assert summary['late_count'] == 1
    assert summary['early_count'] == 1
    assert summary['absent_days'] == 1
    assert summary['leave_days'] == 1.0
    assert summary['is_ot_cap_exceeded'] == 0  # cap=120，ot=90 未超
    assert summary['closed_at'] is not None


def test_leave_days_conversion(conn):
    _add_result(conn, '2026-12-10', 'LEAVE', leave=960)

    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    assert summary['leave_days'] == 2.0  # 960 / 480


def test_ot_cap_exceeded_true(conn):
    conn.execute("UPDATE attendance_work_time_systems SET ot_cap_minutes_per_month = 60")
    conn.commit()
    _add_result(conn, '2026-12-01', 'NORMAL', worked=480, ot=90)

    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    assert summary['ot_minutes'] == 90
    assert summary['is_ot_cap_exceeded'] == 1


def test_ot_cap_disabled_when_zero(conn):
    conn.execute("UPDATE attendance_work_time_systems SET ot_cap_minutes_per_month = 0")
    conn.commit()
    _add_result(conn, '2026-12-01', 'NORMAL', worked=480, ot=5000)

    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    assert summary['is_ot_cap_exceeded'] == 0


def test_comp_time_summary(conn):
    _add_comp(conn, 'EARN', 120, '2026-12-05')
    _add_comp(conn, 'EARN', 60, '2026-12-20')
    _add_comp(conn, 'USE', 30, '2026-12-22')
    _add_comp(conn, 'EARN', 999, '2026-11-30')  # 区间外，应忽略

    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    assert summary['comp_time_earned'] == 180
    assert summary['comp_time_used'] == 30


def test_close_period_already_closed_raises(conn):
    close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)
    conn.commit()

    with pytest.raises(ValueError, match='PERIOD_ALREADY_CLOSED'):
        close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)


def test_invalid_period_type(conn):
    with pytest.raises(ValueError, match='INVALID_PERIOD_TYPE'):
        close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END,
                     period_type='WEEKLY')


def test_custom_period_type_accepted(conn):
    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END,
                           period_type=PERIOD_TYPE_CUSTOM)
    assert summary['period_type'] == PERIOD_TYPE_CUSTOM


def test_get_period_summary_readback(conn):
    assert get_period_summary(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END) is None

    _add_result(conn, '2026-12-01', 'NORMAL', worked=480)
    created = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    loaded = get_period_summary(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)
    assert loaded is not None
    assert loaded['id'] == created['id']
    assert loaded['worked_minutes'] == 480
    assert loaded['status'] == STATUS_CLOSED


def test_open_row_is_updated_not_duplicated(conn):
    conn.execute(
        "INSERT INTO attendance_period_summaries "
        "(employee_id, period_start, period_end, period_type, status, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, 1)",
        (EMPLOYEE_ID, PERIOD_START, PERIOD_END, PERIOD_TYPE_MONTHLY, STATUS_OPEN),
    )
    conn.commit()
    _add_result(conn, '2026-12-01', 'NORMAL', worked=480)

    summary = close_period(conn, 1, EMPLOYEE_ID, PERIOD_START, PERIOD_END)

    assert summary['status'] == STATUS_CLOSED
    assert summary['worked_minutes'] == 480
    count = conn.execute(
        'SELECT COUNT(*) FROM attendance_period_summaries '
        'WHERE tenant_id = 1 AND employee_id = ?', (EMPLOYEE_ID,)).fetchone()[0]
    assert count == 1

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
