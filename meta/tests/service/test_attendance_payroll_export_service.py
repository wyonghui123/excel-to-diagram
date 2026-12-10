# -*- coding: utf-8 -*-
"""[S5] HCM 薪资输入导出：attendance_payroll_export_service 单元测试。

覆盖:
  · 批次版本号递增（1、2）
  · build 聚合工作分钟 / 三类加班 / 带薪与无薪请假天数
  · 计算型项禁止 amount、固定金额项必须 amount
  · item_code / unit 非法、重复行拒绝
  · 导出一致性（status=EXPORTED、exported_at 非空、同步周期汇总）
  · 二次导出 / 已导出批次 rebuild 负向
  · 批次 group 成员范围过滤
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.services.attendance_payroll_export_service import (
    ITEM_LEAVE_PAID_DAYS,
    ITEM_LEAVE_UNPAID_DAYS,
    ITEM_OT_HOLIDAY,
    ITEM_OT_REST_DAY,
    ITEM_OT_WEEKDAY,
    ITEM_SHIFT_ALLOWANCE,
    ITEM_WORK_MINUTES,
    add_payroll_line,
    build_payroll_lines,
    export_payroll_batch,
    generate_payroll_batch,
)

pytestmark = pytest.mark.unit

PERIOD_START = '2026-12-01'
PERIOD_END = '2026-12-31'

_SCHEMA = """
CREATE TABLE attendance_payroll_inputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    group_id INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    exported_at DATETIME,
    exported_by INTEGER,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (period_start, period_end, group_id, version)
);
CREATE TABLE attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    quantity DECIMAL(12, 4) NOT NULL DEFAULT 0,
    unit VARCHAR(16) NOT NULL,
    amount DECIMAL(12, 2),
    source_type VARCHAR(32),
    source_id INTEGER,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (batch_id, employee_id, item_code)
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
    worked_minutes INTEGER NOT NULL DEFAULT 0,
    result_status VARCHAR(16) NOT NULL DEFAULT 'NORMAL',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (employee_id, work_date)
);
CREATE TABLE overtime_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    approved_minutes INTEGER NOT NULL DEFAULT 0,
    ot_type VARCHAR(16) NOT NULL DEFAULT 'WEEKDAY',
    status VARCHAR(16) NOT NULL DEFAULT 'CONFIRMED',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
);
CREATE TABLE absence_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    absence_type_id INTEGER,
    start_at DATETIME,
    end_at DATETIME,
    total_quantity DECIMAL(10, 4) NOT NULL DEFAULT 0,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    status VARCHAR(16) NOT NULL DEFAULT 'APPROVED',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
);
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    is_paid INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    closed_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (employee_id, period_start, period_end)
);
"""


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
    c.row_factory = None
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO absence_types (id, is_paid) VALUES (1, 1)")
    c.execute("INSERT INTO absence_types (id, is_paid) VALUES (2, 0)")
    c.commit()
    yield c
    c.close()


def _add_result(conn, employee_id, work_date, worked=480):
    conn.execute(
        "INSERT INTO attendance_daily_results "
        "(employee_id, work_date, group_id, worked_minutes, result_status) "
        "VALUES (?, ?, 1, ?, 'NORMAL')",
        (employee_id, work_date, worked),
    )
    conn.commit()


def _add_ot(conn, employee_id, work_date, minutes, ot_type='WEEKDAY',
            status='CONFIRMED'):
    conn.execute(
        "INSERT INTO overtime_records "
        "(employee_id, work_date, approved_minutes, ot_type, status) "
        "VALUES (?, ?, ?, ?, ?)",
        (employee_id, work_date, minutes, ot_type, status),
    )
    conn.commit()


def _add_absence(conn, employee_id, absence_type_id, quantity, unit,
                 start_at='2026-12-05 09:00:00', status='APPROVED'):
    conn.execute(
        "INSERT INTO absence_requests "
        "(employee_id, absence_type_id, start_at, end_at, total_quantity, unit, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (employee_id, absence_type_id, start_at, '2026-12-05 18:00:00',
         quantity, unit, status),
    )
    conn.commit()


def _lines(conn, batch_id):
    rows = conn.execute(
        "SELECT employee_id, item_code, quantity, unit, amount, source_type, source_id "
        "FROM attendance_payroll_input_lines WHERE tenant_id = 1 AND batch_id = ?",
        (batch_id,),
    ).fetchall()
    return {(r[0], r[1]): r for r in rows}


# ---------------------------------------------------------------------------
# 批次版本
# ---------------------------------------------------------------------------

def test_version_increments(conn):
    first = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    second = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)

    assert first['version'] == 1
    assert second['version'] == 2
    assert first['batch_id'] != second['batch_id']


def test_version_scoped_by_group(conn):
    none_group = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    group_five = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END, group_id=5)

    assert none_group['version'] == 1
    assert group_five['version'] == 1


# ---------------------------------------------------------------------------
# build 聚合
# ---------------------------------------------------------------------------

def test_build_aggregates_work_and_overtime(conn):
    employee_id = 3001
    _add_result(conn, employee_id, '2026-12-01', worked=480)
    _add_result(conn, employee_id, '2026-12-02', worked=480)
    _add_ot(conn, employee_id, '2026-12-03', 60, 'WEEKDAY')
    _add_ot(conn, employee_id, '2026-12-05', 120, 'REST_DAY')
    _add_ot(conn, employee_id, '2026-12-08', 30, 'HOLIDAY')
    _add_ot(conn, employee_id, '2026-12-09', 999, 'WEEKDAY', status='REVERSED')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    result = build_payroll_lines(conn, 1, batch['batch_id'])

    assert result['batch_id'] == batch['batch_id']
    assert result['line_count'] == 4
    lines = _lines(conn, batch['batch_id'])
    assert lines[(employee_id, ITEM_WORK_MINUTES)][2] == 960
    assert lines[(employee_id, ITEM_WORK_MINUTES)][3] == 'MINUTE'
    assert lines[(employee_id, ITEM_WORK_MINUTES)][4] is None
    assert lines[(employee_id, ITEM_WORK_MINUTES)][5] == 'PERIOD_SUMMARY'
    assert lines[(employee_id, ITEM_WORK_MINUTES)][6] == batch['batch_id']
    assert lines[(employee_id, ITEM_OT_WEEKDAY)][2] == 60
    assert lines[(employee_id, ITEM_OT_REST_DAY)][2] == 120
    assert lines[(employee_id, ITEM_OT_HOLIDAY)][2] == 30
    assert lines[(employee_id, ITEM_OT_WEEKDAY)][5] == 'OVERTIME'


def test_build_paid_and_unpaid_leave_days(conn):
    _add_absence(conn, 4001, 1, 2, 'DAY')      # 带薪 2 天
    _add_absence(conn, 4002, 2, 4, 'HOUR')     # 无薪 4 小时 = 0.5 天

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    result = build_payroll_lines(conn, 1, batch['batch_id'])

    assert result['line_count'] == 2
    lines = _lines(conn, batch['batch_id'])
    assert lines[(4001, ITEM_LEAVE_PAID_DAYS)][2] == 2.0
    assert lines[(4001, ITEM_LEAVE_PAID_DAYS)][3] == 'DAY'
    assert lines[(4001, ITEM_LEAVE_PAID_DAYS)][5] == 'ABSENCE'
    assert lines[(4002, ITEM_LEAVE_UNPAID_DAYS)][2] == 0.5


def test_build_respects_group_members(conn):
    conn.execute("INSERT INTO attendance_group_members "
                 "(group_id, employee_id, effective_from, effective_to) "
                 "VALUES (1, 5001, '2026-01-01 00:00:00', NULL)")
    conn.execute("INSERT INTO attendance_group_members "
                 "(group_id, employee_id, effective_from, effective_to) "
                 "VALUES (1, 5002, '2026-01-01 00:00:00', '2026-11-30 00:00:00')")
    conn.commit()
    _add_result(conn, 5001, '2026-12-01', worked=480)
    _add_result(conn, 5002, '2026-12-01', worked=480)

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END, group_id=1)
    build_payroll_lines(conn, 1, batch['batch_id'])

    lines = _lines(conn, batch['batch_id'])
    assert (5001, ITEM_WORK_MINUTES) in lines
    assert (5002, ITEM_WORK_MINUTES) not in lines


# ---------------------------------------------------------------------------
# add_payroll_line 校验
# ---------------------------------------------------------------------------

def test_calc_item_amount_forbidden(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='PAYROLL_AMOUNT_FORBIDDEN'):
        add_payroll_line(conn, 1, batch['batch_id'], 6001,
                         ITEM_WORK_MINUTES, 480, 'MINUTE', amount=100)


def test_fixed_item_amount_required(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='PAYROLL_AMOUNT_REQUIRED'):
        add_payroll_line(conn, 1, batch['batch_id'], 6001,
                         ITEM_SHIFT_ALLOWANCE, 1, 'AMOUNT')


def test_invalid_item_code(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='INVALID_ITEM_CODE'):
        add_payroll_line(conn, 1, batch['batch_id'], 6001, 'BOGUS_ITEM', 1, 'MINUTE')


def test_invalid_unit(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='INVALID_UNIT'):
        add_payroll_line(conn, 1, batch['batch_id'], 6001,
                         ITEM_WORK_MINUTES, 480, 'WEEK')


def test_duplicate_line_rejected(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    add_payroll_line(conn, 1, batch['batch_id'], 6001,
                     ITEM_WORK_MINUTES, 480, 'MINUTE')

    with pytest.raises(ValueError, match='DUPLICATE_PAYROLL_LINE'):
        add_payroll_line(conn, 1, batch['batch_id'], 6001,
                         ITEM_WORK_MINUTES, 480, 'MINUTE')


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

def test_export_marks_status_and_time(conn):
    conn.execute("INSERT INTO attendance_period_summaries "
                 "(employee_id, period_start, period_end, status, tenant_id) "
                 "VALUES (7001, ?, ?, 'CLOSED', 1)", (PERIOD_START, PERIOD_END))
    conn.commit()
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)

    result = export_payroll_batch(conn, 1, batch['batch_id'], exported_by=9)

    assert result['batch_id'] == batch['batch_id']
    assert result['exported_at'] is not None
    row = conn.execute(
        "SELECT status, exported_at, exported_by FROM attendance_payroll_inputs "
        "WHERE tenant_id = 1 AND id = ?", (batch['batch_id'],)).fetchone()
    assert row[0] == 'EXPORTED'
    assert row[1] is not None
    assert row[2] == 9
    summary = conn.execute(
        "SELECT status FROM attendance_period_summaries "
        "WHERE tenant_id = 1 AND period_start = ? AND period_end = ?",
        (PERIOD_START, PERIOD_END)).fetchone()
    assert summary[0] == 'EXPORTED'


def test_export_twice_raises(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    export_payroll_batch(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='BATCH_ALREADY_EXPORTED'):
        export_payroll_batch(conn, 1, batch['batch_id'])


def test_rebuild_exported_batch_raises(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    export_payroll_batch(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='BATCH_EXPORTED_READONLY'):
        build_payroll_lines(conn, 1, batch['batch_id'])


def test_build_missing_batch_raises(conn):
    with pytest.raises(ValueError, match='BATCH_NOT_FOUND'):
        build_payroll_lines(conn, 1, 999999)