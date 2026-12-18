# -*- coding: utf-8 -*-
"""[S4] HCM 考勤：attendance_overtime_service 单元测试。

范围:
  · 折算系数三档 / 非法类型
  · 认定前置校验（不存在 / 未审批 / 分钟非法 / 重复认定）
  · approved_minutes 缺省取 planned_minutes
  · K4：COMP_TIME 写 EARN 台账，PAY 不写
  · 冲销写 REVERSE 并抵扣余额 / 二次冲销拒绝
  · read_approved_ot_minutes 只统计 CONFIRMED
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

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE overtime_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid VARCHAR(40),
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    planned_minutes INTEGER NOT NULL,
    ot_type VARCHAR(16) NOT NULL,
    comp_type VARCHAR(16) NOT NULL DEFAULT 'COMP_TIME',
    reason VARCHAR(256),
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE overtime_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid VARCHAR(40),
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    request_id INTEGER NOT NULL,
    approved_minutes INTEGER NOT NULL,
    ot_type VARCHAR(16) NOT NULL,
    rate DECIMAL(6, 2) NOT NULL,
    comp_type VARCHAR(16) NOT NULL,
    source VARCHAR(16) NOT NULL DEFAULT 'REQUEST',
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'CONFIRMED',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX ux_overtime_records_confirmed_request
    ON overtime_records (request_id) WHERE status = 'CONFIRMED';

CREATE TABLE comp_time_ledgers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid VARCHAR(40),
    employee_id INTEGER NOT NULL,
    event_type VARCHAR(24) NOT NULL,
    minutes INTEGER NOT NULL,
    effective_date DATE,
    expire_date DATE,
    source_type VARCHAR(24) NOT NULL DEFAULT 'MANUAL',
    source_id INTEGER,
    remark VARCHAR(256),
    org_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ot_rates TEXT,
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
    day_mask_sat INTEGER NOT NULL DEFAULT 1,
    day_mask_sun INTEGER NOT NULL DEFAULT 1,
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
CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    status VARCHAR(16) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO attendance_work_time_systems (id, ot_rates) VALUES (1, ?)",
              (json.dumps(OT_TYPE_RATE),))
    c.execute("INSERT INTO calendars (id, status) VALUES (1, 'active')")
    c.execute("INSERT INTO attendance_groups "
              "(id, work_time_system_id, calendar_id) VALUES (1, 1, 1)")
    c.execute("INSERT INTO attendance_group_members "
              "(group_id, employee_id, effective_from) "
              "VALUES (1, ?, '2020-01-01 00:00:00')", (E,))
    yield c
    c.close()


from meta.services.attendance_overtime_service import (  # noqa: E402
    compute_rate,
    confirm_overtime,
    reverse_overtime,
    read_approved_ot_minutes,
    OT_TYPE_RATE,
    RECORD_CONFIRMED,
    RECORD_REVERSED,
)
from meta.services.attendance_comp_time_service import (  # noqa: E402
    read_comp_balance,
)

T = 1  # tenant_id
E = 100  # employee_id

# 申请 ot_type → 日历例外日类型（用于构造派生日类型）
_CALENDAR_DAY_TYPE = {
    'WEEKDAY': 'workday',
    'REST_DAY': 'holiday',
    'HOLIDAY': 'statutory_holiday',
}


def _make_request(conn, *, status='approved', comp_type='COMP_TIME',
                  planned_minutes=120, ot_type='REST_DAY',
                  work_date='2026-01-10', employee_id=E, org_id=9,
                  tenant_id=T, calendar_day_type=None):
    cur = conn.execute(
        'INSERT INTO overtime_requests '
        '(tenant_id, employee_id, work_date, planned_minutes, ot_type, '
        ' comp_type, reason, org_id, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, employee_id, work_date, planned_minutes, ot_type,
         comp_type, '生产赶工', org_id, status),
    )
    request_id = cur.lastrowid

    # 日历例外日：默认按申请 ot_type 映射，也可显式覆盖以验证 AC27
    day_type = calendar_day_type or _CALENDAR_DAY_TYPE[ot_type]
    conn.execute(
        'DELETE FROM calendar_days WHERE calendar_id=1 AND date=?', (work_date,))
    conn.execute(
        'INSERT INTO calendar_days (calendar_id, date, day_type) VALUES (1, ?, ?)',
        (work_date, day_type),
    )
    return request_id


def _ledger_rows(conn):
    return conn.execute(
        'SELECT event_type, minutes, effective_date, source_type, source_id '
        'FROM comp_time_ledgers WHERE tenant_id=? ORDER BY id', (T,)).fetchall()


# ---------------------------------------------------------------------------
# 折算系数
# ---------------------------------------------------------------------------

def test_compute_rate_all_tiers():
    assert compute_rate('WEEKDAY') == 1.5
    assert compute_rate('REST_DAY') == 2.0
    assert compute_rate('HOLIDAY') == 3.0
    assert OT_TYPE_RATE == {'WEEKDAY': 1.5, 'REST_DAY': 2.0, 'HOLIDAY': 3.0}


def test_compute_rate_invalid():
    with pytest.raises(ValueError) as exc:
        compute_rate('WEEKEND')
    assert 'INVALID_OT_TYPE' in str(exc.value)


# ---------------------------------------------------------------------------
# 认定前置校验
# ---------------------------------------------------------------------------

def test_confirm_missing_request(conn):
    with pytest.raises(ValueError) as exc:
        confirm_overtime(conn, T, 9999)
    assert 'OVERTIME_REQUEST_NOT_FOUND' in str(exc.value)


def test_confirm_rejects_unapproved_request(conn):
    rid = _make_request(conn, status='submitted')
    with pytest.raises(ValueError) as exc:
        confirm_overtime(conn, T, rid)
    assert 'OVERTIME_REQUEST_NOT_APPROVED' in str(exc.value)
    assert conn.execute('SELECT COUNT(*) FROM overtime_records').fetchone()[0] == 0


def test_confirm_rejects_excess_minutes(conn):
    rid = _make_request(conn, planned_minutes=120)
    with pytest.raises(ValueError) as exc:
        confirm_overtime(conn, T, rid, approved_minutes=121)
    assert 'INVALID_APPROVED_MINUTES' in str(exc.value)


def test_confirm_rejects_nonpositive_minutes(conn):
    rid = _make_request(conn, planned_minutes=120)
    for minutes in (0, -5):
        with pytest.raises(ValueError) as exc:
            confirm_overtime(conn, T, rid, approved_minutes=minutes)
        assert 'INVALID_APPROVED_MINUTES' in str(exc.value)


def test_confirm_rejects_duplicate(conn):
    rid = _make_request(conn)
    first = confirm_overtime(conn, T, rid)
    assert first['record_id']
    with pytest.raises(ValueError) as exc:
        confirm_overtime(conn, T, rid, approved_minutes=60)
    assert 'OVERTIME_ALREADY_CONFIRMED' in str(exc.value)


# ---------------------------------------------------------------------------
# 认定：分钟缺省 / PAY 与 COMP_TIME 二选一
# ---------------------------------------------------------------------------

def test_confirm_defaults_to_planned_minutes(conn):
    rid = _make_request(conn, planned_minutes=120, ot_type='REST_DAY')
    r = confirm_overtime(conn, T, rid)
    assert r['rate'] == 2.0
    assert r['comp_time_ledger_id'] is not None

    row = conn.execute(
        'SELECT approved_minutes, ot_type, rate, comp_type, source, status '
        'FROM overtime_records WHERE id=?', (r['record_id'],)).fetchone()
    assert row == (120, 'REST_DAY', 2.0, 'COMP_TIME', 'REQUEST', 'CONFIRMED')
    # COMP_TIME 默认写 EARN 台账
    assert _ledger_rows(conn) == [
        ('EARN', 120, '2026-01-10', 'OVERTIME', r['record_id']),
    ]
    assert read_comp_balance(conn, T, E) == 120


def test_confirm_pay_does_not_write_ledger(conn):
    rid = _make_request(conn, comp_type='PAY', ot_type='WEEKDAY',
                        planned_minutes=90, work_date='2026-02-10')
    r = confirm_overtime(conn, T, rid)
    assert r['rate'] == 1.5
    assert r['comp_time_ledger_id'] is None
    assert _ledger_rows(conn) == []
    row = conn.execute(
        'SELECT approved_minutes, comp_type FROM overtime_records WHERE id=?',
        (r['record_id'],)).fetchone()
    assert row == (90, 'PAY')


def test_confirm_comp_time_writes_earn_with_work_date(conn):
    rid = _make_request(conn, comp_type='COMP_TIME', ot_type='HOLIDAY',
                        planned_minutes=90, work_date='2026-05-01', org_id=33)
    r = confirm_overtime(conn, T, rid, approved_minutes=60)
    assert r['rate'] == 3.0
    assert r['comp_time_ledger_id'] is not None
    rows = _ledger_rows(conn)
    assert rows == [('EARN', 60, '2026-05-01', 'OVERTIME', r['record_id'])]
    ledger_org = conn.execute(
        'SELECT org_id FROM comp_time_ledgers WHERE id=?',
        (r['comp_time_ledger_id'],)).fetchone()
    assert ledger_org[0] == 33
    assert read_comp_balance(conn, T, E, as_of='2026-05-01') == 60


# ---------------------------------------------------------------------------
# 冲销
# ---------------------------------------------------------------------------

def test_reverse_comp_time_writes_reverse_and_deducts(conn):
    from datetime import date
    rid = _make_request(conn, comp_type='COMP_TIME', planned_minutes=120)
    confirmed = confirm_overtime(conn, T, rid)
    assert read_comp_balance(conn, T, E) == 120

    r = reverse_overtime(conn, T, confirmed['record_id'], remark='排班调整')
    assert r['status'] == RECORD_REVERSED
    assert r['comp_time_ledger_id'] is not None
    assert read_comp_balance(conn, T, E) == 0

    status = conn.execute(
        'SELECT status FROM overtime_records WHERE id=?',
        (confirmed['record_id'],)).fetchone()[0]
    assert status == RECORD_REVERSED

    rows = _ledger_rows(conn)
    assert rows[0] == ('EARN', 120, '2026-01-10', 'OVERTIME',
                       confirmed['record_id'])
    assert rows[1] == ('REVERSE', 120, date.today().isoformat(),
                       'OVERTIME', confirmed['record_id'])
    remark = conn.execute(
        'SELECT remark FROM comp_time_ledgers WHERE id=?',
        (r['comp_time_ledger_id'],)).fetchone()[0]
    assert remark == '排班调整'


def test_reverse_pay_does_not_write_ledger(conn):
    rid = _make_request(conn, comp_type='PAY', planned_minutes=60)
    confirmed = confirm_overtime(conn, T, rid)
    r = reverse_overtime(conn, T, confirmed['record_id'])
    assert r['comp_time_ledger_id'] is None
    assert _ledger_rows(conn) == []


def test_reverse_twice_rejected(conn):
    rid = _make_request(conn, comp_type='PAY')
    confirmed = confirm_overtime(conn, T, rid)
    reverse_overtime(conn, T, confirmed['record_id'])
    with pytest.raises(ValueError) as exc:
        reverse_overtime(conn, T, confirmed['record_id'])
    assert 'OVERTIME_ALREADY_REVERSED' in str(exc.value)


def test_reverse_missing_record(conn):
    with pytest.raises(ValueError) as exc:
        reverse_overtime(conn, T, 9999)
    assert 'OVERTIME_RECORD_NOT_FOUND' in str(exc.value)


# ---------------------------------------------------------------------------
# 已认定时长统计
# ---------------------------------------------------------------------------

def test_read_approved_ot_minutes_only_confirmed(conn):
    r1 = _make_request(conn, comp_type='PAY', ot_type='WEEKDAY',
                       planned_minutes=60, work_date='2026-03-02')
    r2 = _make_request(conn, comp_type='PAY', ot_type='REST_DAY',
                       planned_minutes=90, work_date='2026-03-08')
    r3 = _make_request(conn, comp_type='PAY', ot_type='WEEKDAY',
                       planned_minutes=30, work_date='2026-03-01')
    c1 = confirm_overtime(conn, T, r1)
    confirm_overtime(conn, T, r2)
    confirm_overtime(conn, T, r3)
    # 冲销一条后应被排除
    reverse_overtime(conn, T, c1['record_id'])

    assert read_approved_ot_minutes(
        conn, T, E, '2026-03-01', '2026-03-31') == 120
    assert read_approved_ot_minutes(
        conn, T, E, '2026-03-01', '2026-03-31', ot_type='REST_DAY') == 90
    assert read_approved_ot_minutes(
        conn, T, E, '2026-03-01', '2026-03-31', ot_type='WEEKDAY') == 30
    # 区间外不计
    assert read_approved_ot_minutes(
        conn, T, E, '2026-03-05', '2026-03-31') == 90


# ---------------------------------------------------------------------------
# AC27：忽略申请 ot_type，按日历派生日类型映射；倍率优先级
# ---------------------------------------------------------------------------

def test_confirm_ignores_request_ot_type(conn):
    # 申请写 REST_DAY，但日历例外日为 statutory_holiday → 落库 HOLIDAY / 3.0
    rid = _make_request(conn, ot_type='REST_DAY', planned_minutes=60,
                        work_date='2026-06-01',
                        calendar_day_type='statutory_holiday')
    r = confirm_overtime(conn, T, rid)
    assert r['rate'] == 3.0
    row = conn.execute(
        'SELECT ot_type, rate FROM overtime_records WHERE id=?',
        (r['record_id'],)).fetchone()
    assert row == ('HOLIDAY', 3.0)


def test_calendar_day_ot_rate_overrides_work_time_system(conn):
    rid = _make_request(conn, ot_type='HOLIDAY', planned_minutes=60,
                        work_date='2026-06-02',
                        calendar_day_type='statutory_holiday')
    conn.execute(
        "UPDATE calendar_days SET ot_rate=2.5 "
        "WHERE calendar_id=1 AND date='2026-06-02'")
    r = confirm_overtime(conn, T, rid)
    assert r['rate'] == 2.5


def test_work_time_system_ot_rates_used(conn):
    rid = _make_request(conn, ot_type='WEEKDAY', planned_minutes=60,
                        work_date='2026-06-03')
    conn.execute(
        "UPDATE attendance_work_time_systems SET ot_rates=? WHERE id=1",
        (json.dumps({'WEEKDAY': 1.8}),))
    r = confirm_overtime(conn, T, rid)
    assert r['rate'] == 1.8


def test_period_closed_blocks_confirm(conn):
    rid = _make_request(conn, ot_type='REST_DAY', planned_minutes=60,
                        work_date='2026-06-04')
    conn.execute(
        "INSERT INTO attendance_period_summaries "
        "(employee_id, period_start, period_end, status) "
        "VALUES (?, '2026-06-01', '2026-06-30', 'CLOSED')", (E,))
    with pytest.raises(ValueError) as exc:
        confirm_overtime(conn, T, rid)
    assert 'PAYROLL_PERIOD_CLOSED' in str(exc.value)
    assert conn.execute('SELECT COUNT(*) FROM overtime_records').fetchone()[0] == 0

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
