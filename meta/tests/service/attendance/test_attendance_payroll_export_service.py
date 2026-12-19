# -*- coding: utf-8 -*-
"""[S5] HCM 薪资输入导出：attendance_payroll_export_service 单元测试。

覆盖:
  · 批次版本号递增（1、2）
  · build 聚合工作分钟 / 三类加班 / 带薪与无薪请假天数
  · build 就绪门禁：明细非空置 READY、空批次保持 DRAFT
  · 计算型项禁止 amount、固定金额项必须 amount、计件项必须 amount
  · item_code / unit 非法、重复行拒绝
  · 导出一致性（status=EXPORTED、exported_at 非空、同步周期汇总）
  · 未就绪导出 / 空明细导出 / 二次导出 / 已导出批次 rebuild 负向
  · 导出报文 DTO 结构（header / lines）
  · 批次 group 成员范围过滤
"""
import json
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

from meta.services.attendance_payroll_export_service import (
    ITEM_LEAVE_PAID_DAYS,
    ITEM_LEAVE_UNPAID_DAYS,
    ITEM_OT_HOLIDAY,
    ITEM_OT_REST_DAY,
    ITEM_OT_WEEKDAY,
    ITEM_PIECE_OT_PREMIUM,
    ITEM_PIECE_RATE_AMOUNT,
    ITEM_SHIFT_ALLOWANCE,
    ITEM_WORK_MINUTES,
    add_payroll_line,
    build_payroll_export_payload,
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
    remark TEXT,
    warning_json TEXT,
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
    social_insurance_city VARCHAR(40),
    payroll_profile_code VARCHAR(40),
    time_entry_code_id INTEGER,
    project_id INTEGER,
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
    status VARCHAR(16) NOT NULL DEFAULT 'approved',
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
CREATE TABLE piece_rate_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    item_id INTEGER,
    process_code VARCHAR(64),
    work_order_id INTEGER,
    work_order_operation_id INTEGER,
    time_entry_id INTEGER,
    source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL',
    origin_key VARCHAR(120) NOT NULL,
    good_qty DECIMAL(12, 4) NOT NULL DEFAULT 0,
    defect_qty DECIMAL(12, 4) NOT NULL DEFAULT 0,
    unit_price DECIMAL(12, 6) NOT NULL DEFAULT 0,
    amount DECIMAL(14, 4) NOT NULL DEFAULT 0,
    minutes INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    reversal_of_id INTEGER,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, origin_key)
);
CREATE TABLE piece_rate_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(128) NOT NULL,
    work_definition_operation_id INTEGER,
    item_id INTEGER,
    process_code VARCHAR(64),
    base_price REAL NOT NULL,
    tier_mode VARCHAR(16) NOT NULL DEFAULT 'NONE',
    priority INTEGER NOT NULL DEFAULT 100,
    version INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE piece_rate_rule_tiers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    rule_id INTEGER NOT NULL,
    from_qty REAL NOT NULL,
    factor REAL NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE piece_rate_warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    batch_id INTEGER,
    employee_id INTEGER,
    work_date DATE,
    code VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'WARN',
    actual_value REAL,
    threshold_value REAL,
    detail_json TEXT,
    created_at DATETIME
);
CREATE TABLE work_order_operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    seq INTEGER,
    operation_name VARCHAR(200),
    qty_confirmed DECIMAL(12, 4) NOT NULL DEFAULT 0,
    work_definition_operation_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_no VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    work_time_system_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ot_rates TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE employee_payroll_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    employment_id INTEGER,
    pay_frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY',
    currency_id INTEGER,
    base_amount REAL,
    hourly_rate REAL,
    social_insurance_city_id INTEGER,
    payroll_export_profile_id INTEGER,
    bank_account_id INTEGER,
    effective_from DATE NOT NULL,
    effective_to DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE social_insurance_cities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
);
CREATE TABLE payroll_export_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    target_system VARCHAR(16) NOT NULL DEFAULT 'GENERIC_CSV',
    currency_id INTEGER,
    file_format VARCHAR(16) NOT NULL DEFAULT 'CSV',
    column_mapping_json TEXT,
    quantity_decimal_places INTEGER NOT NULL DEFAULT 4,
    amount_decimal_places INTEGER NOT NULL DEFAULT 2,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE payroll_periods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_code VARCHAR(40) NOT NULL,
    pay_frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY',
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    pay_date DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    closed_at DATETIME,
    exported_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.row_factory = None
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO absence_types (id, is_paid) VALUES (1, 1)")
    c.execute("INSERT INTO absence_types (id, is_paid) VALUES (2, 0)")
    # 默认考勤组：加班倍率唯一源（attendance_work_time_systems.ot_rates）
    c.execute("INSERT INTO attendance_work_time_systems (id, ot_rates) "
              "VALUES (1, '{\"WEEKDAY\": 1.5, \"REST_DAY\": 2, \"HOLIDAY\": 3}')")
    c.execute("INSERT INTO attendance_groups (id, code, work_time_system_id) "
              "VALUES (1, 'G1', 1)")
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
                 start_at='2026-12-05 09:00:00', status='approved'):
    conn.execute(
        "INSERT INTO absence_requests "
        "(employee_id, absence_type_id, start_at, end_at, total_quantity, unit, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (employee_id, absence_type_id, start_at, '2026-12-05 18:00:00',
         quantity, unit, status),
    )
    conn.commit()


def _add_employee(conn, employee_id, employee_no, name, tenant_id=1):
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, tenant_id) VALUES (?, ?, ?, ?)",
        (employee_id, employee_no, name, tenant_id),
    )
    conn.commit()


def _add_piece(conn, employee_id, work_date, good_qty, unit_price,
               status='CONFIRMED', amount=None, reversal_of_id=None,
               origin_key=None, minutes=None):
    if amount is None:
        amount = round(good_qty * unit_price, 4)
    conn.execute(
        "INSERT INTO piece_rate_records "
        "(employee_id, work_date, good_qty, unit_price, amount, status, "
        " origin_key, reversal_of_id, source_type, minutes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'MANUAL', ?)",
        (employee_id, work_date, good_qty, unit_price, amount, status,
         origin_key or 'manual:{0}:{1}:{2}'.format(employee_id, work_date, good_qty),
         reversal_of_id, minutes),
    )
    conn.commit()


def _add_membership(conn, employee_id, group_id=1):
    """员工加入考勤组（计件加班加成解析当日倍率用）。"""
    conn.execute(
        "INSERT INTO attendance_group_members "
        "(group_id, employee_id, effective_from, effective_to) "
        "VALUES (?, ?, '2026-01-01 00:00:00', NULL)",
        (group_id, employee_id),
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
# 计件工资接入（T3）
# ---------------------------------------------------------------------------

def test_build_includes_piece_rate_amount(conn):
    # 已确认记录按员工 × 薪资项聚合；草稿不计入
    _add_piece(conn, 6001, '2026-12-02', 10, 3.5, origin_key='mes:A1')
    _add_piece(conn, 6001, '2026-12-03', 5, 2, origin_key='mes:A2')
    _add_piece(conn, 6001, '2026-12-04', 99, 9, status='DRAFT', origin_key='mes:A3')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    result = build_payroll_lines(conn, 1, batch['batch_id'])

    assert result['line_count'] == 1
    assert result['status'] == 'READY'
    row = _lines(conn, batch['batch_id'])[(6001, ITEM_PIECE_RATE_AMOUNT)]
    assert row[2] == 15.0
    assert row[3] == 'PIECE'
    assert row[4] == 45.0
    assert row[5] == 'PIECE_RECORD'
    assert row[6] is not None


def test_build_piece_rate_reversal_nets_to_zero(conn):
    # 同期内确认 + 冲正净额为 0：不写空行，批次保持 DRAFT
    _add_piece(conn, 6002, '2026-12-02', 10, 3, status='REVERSED',
               origin_key='mes:B1')
    _add_piece(conn, 6002, '2026-12-05', -10, 3, amount=-30,
               reversal_of_id=1, origin_key='reversal:B1')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    result = build_payroll_lines(conn, 1, batch['batch_id'])

    assert _lines(conn, batch['batch_id']) == {}
    assert result['line_count'] == 0
    assert result['status'] == 'DRAFT'


def test_build_piece_rate_late_reversal_writes_negative(conn):
    # 原记录在上期（不在本批次周期内），本期只有冲正负数额：照写负数行
    _add_piece(conn, 6004, '2026-11-28', 8, 2.5, status='REVERSED',
               origin_key='mes:D1')
    _add_piece(conn, 6004, '2026-12-02', -8, 2.5, amount=-20,
               reversal_of_id=1, origin_key='reversal:D1')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    row = _lines(conn, batch['batch_id'])[(6004, ITEM_PIECE_RATE_AMOUNT)]
    assert row[2] == -8.0
    assert row[4] == -20.0


def test_build_piece_rate_respects_group_members(conn):
    conn.execute("INSERT INTO attendance_group_members "
                 "(group_id, employee_id, effective_from, effective_to) "
                 "VALUES (1, 6005, '2026-01-01 00:00:00', NULL)")
    conn.commit()
    _add_piece(conn, 6005, '2026-12-02', 4, 2, origin_key='mes:E1')
    _add_piece(conn, 6006, '2026-12-02', 4, 2, origin_key='mes:E2')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END, group_id=1)
    build_payroll_lines(conn, 1, batch['batch_id'])

    lines = _lines(conn, batch['batch_id'])
    assert (6005, ITEM_PIECE_RATE_AMOUNT) in lines
    assert (6006, ITEM_PIECE_RATE_AMOUNT) not in lines


def test_build_piece_rate_twice_is_idempotent(conn):
    _add_piece(conn, 6007, '2026-12-02', 3, 4, origin_key='mes:F1')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    first = build_payroll_lines(conn, 1, batch['batch_id'])
    second = build_payroll_lines(conn, 1, batch['batch_id'])

    assert first['line_count'] == second['line_count'] == 1
    assert len(_lines(conn, batch['batch_id'])) == 1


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


def test_piece_rate_amount_required(conn):
    """计件项属「计算型且带金额」：必须带 amount，带上则放行。"""
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='PAYROLL_AMOUNT_REQUIRED'):
        add_payroll_line(conn, 1, batch['batch_id'], 6001,
                         ITEM_PIECE_RATE_AMOUNT, 120, 'PIECE')

    result = add_payroll_line(conn, 1, batch['batch_id'], 6001,
                              ITEM_PIECE_RATE_AMOUNT, 120, 'PIECE',
                              amount=41.6666, source_type='PIECE_RECORD')
    assert result['amount'] == 41.6666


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

def test_build_marks_ready(conn):
    _add_result(conn, 8001, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)

    result = build_payroll_lines(conn, 1, batch['batch_id'])

    assert result['line_count'] == 1
    assert result['status'] == 'READY'
    row = conn.execute(
        "SELECT status FROM attendance_payroll_inputs WHERE tenant_id = 1 AND id = ?",
        (batch['batch_id'],)).fetchone()
    assert row[0] == 'READY'


def test_build_empty_stays_draft(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)

    result = build_payroll_lines(conn, 1, batch['batch_id'])

    assert result['line_count'] == 0
    assert result['status'] == 'DRAFT'
    row = conn.execute(
        "SELECT status FROM attendance_payroll_inputs WHERE tenant_id = 1 AND id = ?",
        (batch['batch_id'],)).fetchone()
    assert row[0] == 'DRAFT'


def test_build_twice_is_idempotent(conn):
    _add_result(conn, 8101, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)

    first = build_payroll_lines(conn, 1, batch['batch_id'])
    second = build_payroll_lines(conn, 1, batch['batch_id'])

    assert first['line_count'] == second['line_count'] == 1
    assert second['status'] == 'READY'


def test_export_draft_batch_raises_not_ready(conn):
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)

    with pytest.raises(ValueError, match='BATCH_NOT_READY'):
        export_payroll_batch(conn, 1, batch['batch_id'])


def test_export_empty_ready_batch_raises_batch_empty(conn):
    _add_result(conn, 8201, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    conn.execute(
        "DELETE FROM attendance_payroll_input_lines "
        "WHERE tenant_id = 1 AND batch_id = ?", (batch['batch_id'],))
    conn.commit()

    with pytest.raises(ValueError, match='BATCH_EMPTY'):
        export_payroll_batch(conn, 1, batch['batch_id'])


def test_export_marks_status_and_time(conn):
    conn.execute("INSERT INTO attendance_period_summaries "
                 "(employee_id, period_start, period_end, status, tenant_id) "
                 "VALUES (7001, ?, ?, 'CLOSED', 1)", (PERIOD_START, PERIOD_END))
    conn.commit()
    _add_result(conn, 7001, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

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
    _add_result(conn, 8301, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    export_payroll_batch(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='BATCH_ALREADY_EXPORTED'):
        export_payroll_batch(conn, 1, batch['batch_id'])


def test_rebuild_exported_batch_raises(conn):
    _add_result(conn, 8401, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    export_payroll_batch(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='BATCH_EXPORTED_READONLY'):
        build_payroll_lines(conn, 1, batch['batch_id'])


def test_build_missing_batch_raises(conn):
    with pytest.raises(ValueError, match='BATCH_NOT_FOUND'):
        build_payroll_lines(conn, 1, 999999)


# ---------------------------------------------------------------------------
# 导出报文 DTO
# ---------------------------------------------------------------------------

def test_export_payload_structure(conn):
    _add_employee(conn, 9001, 'E9001', '张三')
    _add_result(conn, 9001, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    exported = export_payroll_batch(conn, 1, batch['batch_id'], exported_by=9)

    payload = build_payroll_export_payload(conn, 1, batch['batch_id'])

    header = payload['header']
    assert header['batch_id'] == batch['batch_id']
    assert header['version'] == 1
    assert header['period_start'] == PERIOD_START
    assert header['period_end'] == PERIOD_END
    assert header['currency'] == 'CNY'
    assert header['exported_at'] == exported['exported_at']
    assert header['group_code'] is None
    assert header['org_code'] is None

    assert len(payload['lines']) == 1
    line = payload['lines'][0]
    assert line == {
        'employee_id': 9001,
        'employee_no': 'E9001',
        'employee_name': '张三',
        'item_code': ITEM_WORK_MINUTES,
        'external_item_code': ITEM_WORK_MINUTES,
        'quantity': 480.0,
        'unit': 'MINUTE',
        'amount': None,
        'currency': 'CNY',
        'source_type': 'PERIOD_SUMMARY',
        'source_id': batch['batch_id'],
        'period_start': PERIOD_START,
        'period_end': PERIOD_END,
        'batch_version': 1,
        'social_insurance_city': None,
        'payroll_profile_code': None,
        'cost_center_code': None,
        'time_entry_code_id': None,
        'project_id': None,
    }


def test_export_payload_line_count_matches_lines(conn):
    _add_result(conn, 9101, '2026-12-01', worked=480)
    _add_ot(conn, 9101, '2026-12-03', 60, 'WEEKDAY')
    _add_absence(conn, 9101, 1, 2, 'DAY')
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    built = build_payroll_lines(conn, 1, batch['batch_id'])

    payload = build_payroll_export_payload(conn, 1, batch['batch_id'])

    assert len(payload['lines']) == built['line_count'] == 3
    assert payload['header']['exported_at'] is None


def test_export_payload_missing_batch_raises(conn):
    with pytest.raises(ValueError, match='BATCH_NOT_FOUND'):
        build_payroll_export_payload(conn, 1, 999999)


def test_payroll_line_dimension_passthrough(conn):
    """[P1 T08] 可选维度 time_entry_code_id / project_id 透传；未填时为 None。"""
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    added = add_payroll_line(
        conn, 1, batch['batch_id'], 9001, ITEM_WORK_MINUTES, 8, 'HOUR',
        source_type='MANUAL', time_entry_code_id=7, project_id=9)
    assert added['time_entry_code_id'] == 7
    assert added['project_id'] == 9
    payload = build_payroll_export_payload(conn, 1, batch['batch_id'])
    assert len(payload['lines']) == 1
    line = payload['lines'][0]
    assert line['time_entry_code_id'] == 7
    assert line['project_id'] == 9


# ---------------------------------------------------------------------------
# 批次稽核快照（warning_json）+ 人工备注（remark）
# ---------------------------------------------------------------------------

def _snapshot(conn, batch_id):
    row = conn.execute(
        'SELECT warning_json FROM attendance_payroll_inputs WHERE id = ?',
        (batch_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def _warning_rows(conn, batch_id):
    """库内副本：批次预警表行（按写入顺序）。"""
    return conn.execute(
        'SELECT code, employee_id, severity, period_start, period_end, detail_json '
        'FROM piece_rate_warnings WHERE tenant_id = 1 AND batch_id = ? ORDER BY id',
        (batch_id,)).fetchall()


def test_build_writes_min_wage_warning_snapshot(conn, monkeypatch):
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter',
                        lambda ds, code, default=None: '60')
    _add_result(conn, 9201, '2026-12-01', worked=480)
    # 10 件 × 4 元 = 40 元 / 8 小时 = 5 元/时 < 60
    _add_piece(conn, 9201, '2026-12-01', good_qty=10, unit_price=4, minutes=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    snapshot = _snapshot(conn, batch['batch_id'])
    assert [w['code'] for w in snapshot['warnings']] == ['PIECE_RATE_BELOW_MIN_WAGE']
    assert snapshot['warnings'][0]['employee_id'] == 9201
    assert snapshot['warnings'][0]['severity'] == 'WARN'
    assert snapshot['generated_at']
    # 批次快照与库内副本同源同批写入（T10）
    rows = _warning_rows(conn, batch['batch_id'])
    assert [row[0] for row in rows] == [w['code'] for w in snapshot['warnings']]
    assert rows[0][1] == 9201 and rows[0][2] == 'WARN'
    assert (rows[0][3], rows[0][4]) == (PERIOD_START, PERIOD_END)
    assert json.loads(rows[0][5])


def test_build_snapshot_empty_when_param_missing(conn, monkeypatch):
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter',
                        lambda ds, code, default=None: None)
    _add_result(conn, 9301, '2026-12-01', worked=480)
    _add_piece(conn, 9301, '2026-12-01', good_qty=10, unit_price=4, minutes=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    assert _snapshot(conn, batch['batch_id'])['warnings'] == []
    assert _warning_rows(conn, batch['batch_id']) == []


def test_rebuild_overwrites_snapshot_and_keeps_remark(conn, monkeypatch):
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter',
                        lambda ds, code, default=None: '60')
    _add_result(conn, 9401, '2026-12-01', worked=480)
    _add_piece(conn, 9401, '2026-12-01', good_qty=10, unit_price=4, minutes=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    conn.execute('UPDATE attendance_payroll_inputs SET remark = ? WHERE id = ?',
                 ('含 1 人补发', batch['batch_id']))
    conn.commit()

    build_payroll_lines(conn, 1, batch['batch_id'])
    build_payroll_lines(conn, 1, batch['batch_id'])

    assert len(_snapshot(conn, batch['batch_id'])['warnings']) == 1, '快照覆盖不得累积'
    assert len(_warning_rows(conn, batch['batch_id'])) == 1, '库内副本覆盖不得累积'
    remark = conn.execute(
        'SELECT remark FROM attendance_payroll_inputs WHERE id = ?',
        (batch['batch_id'],)).fetchone()[0]
    assert remark == '含 1 人补发', '系统重建不得覆盖人工备注'


# ---------------------------------------------------------------------------
# 计件加班加成与非计件工时折算（T7）
# ---------------------------------------------------------------------------

def _stub_params(monkeypatch, mapping):
    """按参数 code 分派桩值；未登记的参数回落到调用方默认值。"""
    def fake(ds, code, default=None):
        return mapping.get(code, default)
    monkeypatch.setattr('meta.core.parameter_reader.read_parameter', fake)


def test_piece_ot_premium_and_ot_shrink(conn, monkeypatch):
    # 出勤 480、计件 240 分钟 40 元 → 非计件占比 0.5：
    #   ATT_OT_WEEKDAY 120 → 60 分钟；加成 = 40 × min(1, 120/480) × (1.5-1) = 5 元
    _stub_params(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    _add_membership(conn, 9501)
    _add_result(conn, 9501, '2026-12-05', worked=480)
    _add_piece(conn, 9501, '2026-12-05', good_qty=10, unit_price=4, minutes=240)
    _add_ot(conn, 9501, '2026-12-05', 120, 'WEEKDAY')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    result = build_payroll_lines(conn, 1, batch['batch_id'])

    lines = _lines(conn, batch['batch_id'])
    assert result['line_count'] == 4
    assert lines[(9501, ITEM_WORK_MINUTES)][2] == 480
    assert lines[(9501, ITEM_OT_WEEKDAY)][2] == 60
    assert lines[(9501, ITEM_PIECE_RATE_AMOUNT)][4] == 40.0
    premium = lines[(9501, ITEM_PIECE_OT_PREMIUM)]
    assert premium[2] == 1.0
    assert premium[3] == 'AMOUNT'
    assert premium[4] == 5.0
    assert premium[5] == 'PIECE_RECORD'


def test_ot_minutes_not_shrunk_in_hourly_rate_mode(conn, monkeypatch):
    # HOURLY_RATE 口径（回滚开关）：加班分钟保持原值，且不生成计件加成行
    _stub_params(monkeypatch, {'attendance_piece_ot_mode': 'HOURLY_RATE'})
    _add_membership(conn, 9502)
    _add_result(conn, 9502, '2026-12-05', worked=480)
    _add_piece(conn, 9502, '2026-12-05', good_qty=10, unit_price=4, minutes=240)
    _add_ot(conn, 9502, '2026-12-05', 120, 'WEEKDAY')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    result = build_payroll_lines(conn, 1, batch['batch_id'])

    lines = _lines(conn, batch['batch_id'])
    assert result['line_count'] == 3
    assert lines[(9502, ITEM_OT_WEEKDAY)][2] == 120
    assert (9502, ITEM_PIECE_OT_PREMIUM) not in lines


def test_missing_ot_rate_blocks_build(conn, monkeypatch):
    # 考勤组倍率缺 WEEKDAY → PIECE_OT_RATE_MISSING 整批 block，禁止静默兜底 1.5
    _stub_params(monkeypatch, {'attendance_piece_ot_mode': 'UNIT_PRICE_ADJUST'})
    conn.execute("INSERT INTO attendance_work_time_systems (id, ot_rates) "
                 "VALUES (2, '{\"REST_DAY\": 2}')")
    conn.execute("INSERT INTO attendance_groups (id, code, work_time_system_id) "
                 "VALUES (2, 'G2', 2)")
    conn.commit()
    _add_membership(conn, 9503, group_id=2)
    _add_result(conn, 9503, '2026-12-05', worked=480)
    _add_piece(conn, 9503, '2026-12-05', good_qty=10, unit_price=4, minutes=240)
    _add_ot(conn, 9503, '2026-12-05', 120, 'WEEKDAY')

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='PIECE_OT_RATE_MISSING'):
        build_payroll_lines(conn, 1, batch['batch_id'])


# ---------------------------------------------------------------------------
# B1-T6 明细两列快照（spec §2.6 / §10-S6）
# ---------------------------------------------------------------------------

def _add_city(conn, city_id, code, name='测试城市', tenant_id=1, status='active'):
    conn.execute(
        "INSERT INTO social_insurance_cities (id, code, name, tenant_id, status) "
        "VALUES (?, ?, ?, ?, ?)", (city_id, code, name, tenant_id, status))
    conn.commit()


def _add_export_profile(conn, profile_id, code, name='导出方案', tenant_id=1):
    conn.execute(
        "INSERT INTO payroll_export_profiles (id, code, name, tenant_id) "
        "VALUES (?, ?, ?, ?)", (profile_id, code, name, tenant_id))
    conn.commit()


def _add_payroll_profile(conn, employee_id, city_id=None, export_profile_id=None,
                         effective_from='2026-01-01', effective_to=None,
                         status='active', tenant_id=1):
    conn.execute(
        "INSERT INTO employee_payroll_profiles "
        "(employee_id, pay_frequency, currency_id, social_insurance_city_id, "
        " payroll_export_profile_id, effective_from, effective_to, status, tenant_id) "
        "VALUES (?, 'MONTHLY', 1, ?, ?, ?, ?, ?, ?)",
        (employee_id, city_id, export_profile_id, effective_from, effective_to,
         status, tenant_id))
    conn.commit()


def _close_payroll_profile(conn, employee_id, effective_to='2026-11-30'):
    conn.execute(
        "UPDATE employee_payroll_profiles SET effective_to = ?, status = 'inactive' "
        "WHERE tenant_id = 1 AND employee_id = ?", (effective_to, employee_id))
    conn.commit()


def _snapshots(conn, batch_id):
    rows = conn.execute(
        "SELECT employee_id, item_code, social_insurance_city, payroll_profile_code "
        "FROM attendance_payroll_input_lines WHERE tenant_id = 1 AND batch_id = ?",
        (batch_id,)).fetchall()
    return {(r[0], r[1]): (r[2], r[3]) for r in rows}


def test_snapshot_columns_empty_without_profile(conn):
    # 未配置薪资关系的租户：两列空，行为与今天一致（向后兼容）
    _add_result(conn, 7001, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    assert _snapshots(conn, batch['batch_id'])[(7001, ITEM_WORK_MINUTES)] == (None, None)


def test_snapshot_columns_filled_from_profile(conn):
    # build 时按员工生效薪资关系写入城市编码 + 导出方案编码快照
    _add_city(conn, 1, '310100')
    _add_export_profile(conn, 2, 'SAP_HCM')
    _add_payroll_profile(conn, 7002, city_id=1, export_profile_id=2)
    _add_result(conn, 7002, '2026-12-01', worked=480)

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    assert _snapshots(conn, batch['batch_id'])[(7002, ITEM_WORK_MINUTES)] == (
        '310100', 'SAP_HCM')


def test_rebuild_refreshes_snapshot(conn):
    # 调薪 / 换城市 = 关闭旧版本 + 新版本生效；rebuild 全量刷新快照
    _add_city(conn, 1, '310100')
    _add_city(conn, 3, '440300')
    _add_payroll_profile(conn, 7003, city_id=1)
    _add_result(conn, 7003, '2026-12-01', worked=480)

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    assert _snapshots(conn, batch['batch_id'])[(7003, ITEM_WORK_MINUTES)][0] == '310100'

    _close_payroll_profile(conn, 7003)
    _add_payroll_profile(conn, 7003, city_id=3, effective_from='2026-12-01')
    build_payroll_lines(conn, 1, batch['batch_id'])

    assert _snapshots(conn, batch['batch_id'])[(7003, ITEM_WORK_MINUTES)][0] == '440300'


def test_exported_batch_snapshot_frozen(conn):
    # EXPORTED 后快照冻结：rebuild 被拒，profile 变更不影响报文（两次导出逐字节一致）
    _add_city(conn, 1, '310100')
    _add_payroll_profile(conn, 7004, city_id=1)
    _add_result(conn, 7004, '2026-12-01', worked=480)

    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    export_payroll_batch(conn, 1, batch['batch_id'])
    first = json.dumps(build_payroll_export_payload(conn, 1, batch['batch_id']),
                       ensure_ascii=False, sort_keys=True)

    _close_payroll_profile(conn, 7004)
    _add_city(conn, 3, '440300')
    _add_payroll_profile(conn, 7004, city_id=3, effective_from='2026-12-01')

    with pytest.raises(ValueError, match='BATCH_EXPORTED_READONLY'):
        build_payroll_lines(conn, 1, batch['batch_id'])

    second = json.dumps(build_payroll_export_payload(conn, 1, batch['batch_id']),
                        ensure_ascii=False, sort_keys=True)
    assert second == first
    assert _snapshots(conn, batch['batch_id'])[(7004, ITEM_WORK_MINUTES)][0] == '310100'


# ---------------------------------------------------------------------------
# B1-T7 导出接入方案 + 外码回落 + 币种优先级 + 周期门禁 / 回调
# ---------------------------------------------------------------------------

def _create_payroll_items(conn, rows):
    """建工资项字典表并播种 (code, source_item_code, calc_type)。"""
    conn.execute(
        'CREATE TABLE IF NOT EXISTS payroll_items ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(40) NOT NULL, '
        'name VARCHAR(120) NOT NULL, source_item_code VARCHAR(64), '
        'calc_type VARCHAR(16) NOT NULL, status VARCHAR(16) NOT NULL DEFAULT \'active\', '
        'tenant_id INTEGER NOT NULL DEFAULT 1)')
    for code, source_item_code, calc_type in rows:
        conn.execute(
            'INSERT INTO payroll_items (code, name, source_item_code, calc_type, tenant_id) '
            "VALUES (?, ?, ?, ?, 1)",
            (code, code, source_item_code, calc_type))
    conn.commit()


def _create_currencies(conn, rows):
    conn.execute(
        'CREATE TABLE IF NOT EXISTS currencies ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(10) NOT NULL, '
        'name VARCHAR(40) NOT NULL, tenant_id INTEGER NOT NULL DEFAULT 1, '
        "status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE')")
    for row in rows:
        currency_id, code = row[0], row[1]
        status = row[2] if len(row) > 2 else 'ACTIVE'
        conn.execute(
            'INSERT INTO currencies (id, code, name, tenant_id, status) '
            'VALUES (?, ?, ?, 1, ?)',
            (currency_id, code, code, status))
    conn.commit()


def _create_export_profile(conn, profile_id, code, mapping,
                           target_system='SAP_HCM', currency_id=None,
                           file_format='CSV', status='active'):
    conn.execute(
        'INSERT INTO payroll_export_profiles '
        '(id, code, name, target_system, currency_id, file_format, column_mapping_json, '
        ' status, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)',
        (profile_id, code, code, target_system, currency_id, file_format,
         json.dumps(mapping, ensure_ascii=False), status))
    conn.commit()


def _add_period(conn, period_id=1, status='OPEN',
                start=PERIOD_START, end=PERIOD_END):
    conn.execute(
        'INSERT INTO payroll_periods (id, period_code, period_start, period_end, '
        "status, tenant_id) VALUES (?, ?, ?, ?, ?, 1)",
        (period_id, 'P%d' % period_id, start, end, status))
    conn.commit()


def _period_status(conn, period_id=1):
    return conn.execute('SELECT status FROM payroll_periods WHERE id = ?',
                        (period_id,)).fetchone()[0]


def _batch_status(conn, batch_id):
    return conn.execute('SELECT status FROM attendance_payroll_inputs WHERE id = ?',
                        (batch_id,)).fetchone()[0]


def test_external_item_code_from_dictionary(conn):
    # 字典外码存在时，item_code 仍为内部码，external_item_code 取字典 code
    _create_payroll_items(conn, [('EXT_WORK', ITEM_WORK_MINUTES, 'INPUT')])
    _add_result(conn, 9201, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    payload = build_payroll_export_payload(conn, 1, batch['batch_id'])
    line = payload['lines'][0]
    assert line['item_code'] == ITEM_WORK_MINUTES
    assert line['external_item_code'] == 'EXT_WORK'
    assert 'warnings' not in payload['header']


def test_unmapped_item_falls_back_with_warning(conn):
    # 字典在但缺该内部码：外码回落内部码，并按内部码去重出告警，不阻断导出
    _add_result(conn, 9202, '2026-12-01', worked=480)
    _add_ot(conn, 9202, '2026-12-03', 60, 'WEEKDAY')
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    _create_payroll_items(conn, [('EXT_WORK', ITEM_WORK_MINUTES, 'INPUT')])
    payload = build_payroll_export_payload(conn, 1, batch['batch_id'])

    by_item = {line['item_code']: line for line in payload['lines']}
    assert by_item[ITEM_WORK_MINUTES]['external_item_code'] == 'EXT_WORK'
    assert by_item[ITEM_OT_WEEKDAY]['external_item_code'] == ITEM_OT_WEEKDAY
    assert payload['header']['warnings'] == [
        {'code': 'PAYROLL_ITEM_UNMAPPED', 'item_code': ITEM_OT_WEEKDAY}]


def test_export_profile_renders_mapped_columns(conn):
    # 方案模式：lines 只保留目标列，数量/金额按方案小数位舍入，header 带方案元信息
    _add_employee(conn, 9203, 'E9203', '李四')
    _add_result(conn, 9203, '2026-12-01', worked=480)
    _create_payroll_items(conn, [('EXT_WORK', ITEM_WORK_MINUTES, 'INPUT')])
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    _create_export_profile(conn, 1, 'SAP_HCM_STD', [
        {'target_column': 'EMP_NO', 'source_field': 'employee_no'},
        {'target_column': 'ITEM', 'source_field': 'item_code'},
        {'target_column': 'EXT_ITEM', 'source_field': 'external_item_code'},
        {'target_column': 'QTY', 'source_field': 'quantity'},
        {'target_column': 'AMT', 'source_field': 'amount'},
    ])

    payload = build_payroll_export_payload(conn, 1, batch['batch_id'],
                                           export_profile_id=1)

    assert payload['header']['profile_code'] == 'SAP_HCM_STD'
    assert payload['header']['target_system'] == 'SAP_HCM'
    assert payload['header']['file_format'] == 'CSV'
    assert payload['lines'] == [{
        'EMP_NO': 'E9203', 'ITEM': ITEM_WORK_MINUTES, 'EXT_ITEM': 'EXT_WORK',
        'QTY': 480.0, 'AMT': None}]


def test_currency_priority_employee_then_profile(conn):
    # 优先级：员工薪资关系声明 > 方案币种 > CNY
    _create_currencies(conn, [(1, 'CNY'), (2, 'EUR')])
    _add_result(conn, 9204, '2026-12-01', worked=480)
    _add_payroll_profile(conn, 9204)
    conn.execute('UPDATE employee_payroll_profiles SET currency_id = 2 '
                 'WHERE employee_id = 9204')
    conn.commit()
    _create_export_profile(conn, 2, 'EUR_STD', [
        {'target_column': 'EMP_NO', 'source_field': 'employee_no'},
        {'target_column': 'ITEM', 'source_field': 'item_code'},
        {'target_column': 'QTY', 'source_field': 'quantity'},
    ], currency_id=1)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    payload = build_payroll_export_payload(conn, 1, batch['batch_id'],
                                           export_profile_id=2)
    assert payload['header']['currency'] == 'EUR'

    # 员工未声明币种时回落到方案币种
    conn.execute('UPDATE employee_payroll_profiles SET currency_id = NULL '
                 'WHERE employee_id = 9204')
    conn.commit()
    payload = build_payroll_export_payload(conn, 1, batch['batch_id'],
                                           export_profile_id=2)
    assert payload['header']['currency'] == 'CNY'


def test_multi_currency_batch_rejected(conn):
    _create_currencies(conn, [(1, 'CNY'), (2, 'EUR'), (3, 'USD')])
    _add_result(conn, 9205, '2026-12-01', worked=480)
    _add_result(conn, 9206, '2026-12-01', worked=480)
    _add_payroll_profile(conn, 9205)
    _add_payroll_profile(conn, 9206)
    conn.execute('UPDATE employee_payroll_profiles SET currency_id = 2 '
                 'WHERE employee_id = 9205')
    conn.execute('UPDATE employee_payroll_profiles SET currency_id = 3 '
                 'WHERE employee_id = 9206')
    conn.commit()
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='PAYROLL_BATCH_MULTI_CURRENCY'):
        build_payroll_export_payload(conn, 1, batch['batch_id'])


def test_export_rejects_missing_profile(conn):
    _add_result(conn, 9207, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='PAYROLL_EXPORT_PROFILE_NOT_FOUND'):
        export_payroll_batch(conn, 1, batch['batch_id'], export_profile_id=999)
    assert _batch_status(conn, batch['batch_id']) == 'READY'


def test_locked_period_blocks_new_batch_and_rebuild(conn):
    # 周期锁定后：新建批次与重建明细都被 PAYROLL_PERIOD_LOCKED 拦下
    _add_result(conn, 9209, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    _add_period(conn, 1, 'LOCKED')

    with pytest.raises(ValueError, match='PAYROLL_PERIOD_LOCKED'):
        generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    with pytest.raises(ValueError, match='PAYROLL_PERIOD_LOCKED'):
        build_payroll_lines(conn, 1, batch['batch_id'])


def test_export_callback_marks_period_exported(conn):
    # 批次导出成功后回调周期 LOCKED -> EXPORTED；已导出批次不得再重建
    _add_period(conn, 1, 'OPEN')
    _add_result(conn, 9208, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    conn.execute('UPDATE payroll_periods SET status = ? WHERE id = 1', ('LOCKED',))
    conn.commit()

    result = export_payroll_batch(conn, 1, batch['batch_id'])
    assert result['period_id'] == 1
    assert _period_status(conn, 1) == 'EXPORTED'

    with pytest.raises(ValueError, match='BATCH_EXPORTED_READONLY'):
        build_payroll_lines(conn, 1, batch['batch_id'])


def test_export_period_reuses_batch_timestamp(conn):
    # 决策 D7：周期 exported_at 与批次 exported_at 完全一致（同一个 now，不另取时间）
    _add_result(conn, 9210, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])
    _add_period(conn, 1, 'LOCKED')

    result = export_payroll_batch(conn, 1, batch['batch_id'])

    batch_at = conn.execute(
        'SELECT exported_at FROM attendance_payroll_inputs WHERE id = ?',
        (batch['batch_id'],)).fetchone()[0]
    period_at = conn.execute(
        'SELECT exported_at FROM payroll_periods WHERE id = 1').fetchone()[0]
    assert batch_at == result['exported_at']
    assert period_at == result['exported_at']


def test_currency_missing_declaration_rejected(conn):
    # 决策 D6：币种主数据可用时，无任何声明不再静默回落到 CNY
    _create_currencies(conn, [(1, 'CNY')])
    _add_result(conn, 9211, '2026-12-01', worked=480)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='PAYROLL_CURRENCY_NOT_FOUND'):
        build_payroll_export_payload(conn, 1, batch['batch_id'])


def test_currency_inactive_rejected(conn):
    # 员工薪资关系声明的币种已停用 → 显式失败（不降级到方案币种）
    _create_currencies(conn, [(1, 'CNY'), (2, 'EUR', 'INACTIVE')])
    _add_result(conn, 9212, '2026-12-01', worked=480)
    _add_payroll_profile(conn, 9212)
    conn.execute('UPDATE employee_payroll_profiles SET currency_id = 2 '
                 'WHERE employee_id = 9212')
    conn.commit()
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='PAYROLL_CURRENCY_NOT_FOUND'):
        build_payroll_export_payload(conn, 1, batch['batch_id'])


def test_profile_currency_missing_or_inactive_rejected(conn):
    # 方案币种不存在 / 已停用 → PAYROLL_CURRENCY_NOT_FOUND（不再静默回落）
    _create_currencies(conn, [(1, 'CNY', 'INACTIVE')])
    _add_result(conn, 9213, '2026-12-01', worked=480)
    _create_export_profile(conn, 3, 'STD_CUR', [
        {'target_column': 'EMP_NO', 'source_field': 'employee_no'},
        {'target_column': 'ITEM', 'source_field': 'item_code'},
        {'target_column': 'QTY', 'source_field': 'quantity'},
    ], currency_id=9)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    with pytest.raises(ValueError, match='PAYROLL_CURRENCY_NOT_FOUND'):
        build_payroll_export_payload(conn, 1, batch['batch_id'],
                                     export_profile_id=3)

    conn.execute('UPDATE payroll_export_profiles SET currency_id = 1 WHERE id = 3')
    conn.commit()
    with pytest.raises(ValueError, match='PAYROLL_CURRENCY_NOT_FOUND'):
        build_payroll_export_payload(conn, 1, batch['batch_id'],
                                     export_profile_id=3)


def test_snapshot_ignores_inactive_city_and_profile(conn):
    # 决策 D7：快照 join 只取 ACTIVE 的社保城市 / 导出方案，停用者不冻结进明细
    _add_employee(conn, 9214, 'E9214', '王五')
    _add_result(conn, 9214, '2026-12-01', worked=480)
    _add_city(conn, 1, 'SH', '上海', status='inactive')
    _add_export_profile(conn, 1, 'STD_OFF')
    conn.execute("UPDATE payroll_export_profiles SET status = 'inactive' WHERE id = 1")
    conn.commit()
    _add_payroll_profile(conn, 9214, city_id=1, export_profile_id=1)
    batch = generate_payroll_batch(conn, 1, PERIOD_START, PERIOD_END)
    build_payroll_lines(conn, 1, batch['batch_id'])

    payload = build_payroll_export_payload(conn, 1, batch['batch_id'])
    line = payload['lines'][0]
    assert line['social_insurance_city'] is None
    assert line['payroll_profile_code'] is None

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
