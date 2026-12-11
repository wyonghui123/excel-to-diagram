# -*- coding: utf-8 -*-
"""[S4] HCM 假勤账户体系：absence_calc_service 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.4 / K3 / K10
范围:
  · 余额读时 SUM 派生（不建可写余额表）
  · 六类事件追加（GRANT/USE/EXPIRE/ADJUST/REVERSE/ENCASH）
  · USE 余额不足拒绝
  · 审批回调 absence_request APPROVED → ledger.USE
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    is_paid INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    UNIQUE (tenant_id, code)
);

CREATE TABLE absence_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    absence_type_id INTEGER NOT NULL,
    ceiling REAL,
    negative_limit REAL NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, code)
);

CREATE TABLE absence_ledgers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    plan_id INTEGER NOT NULL,
    event_type VARCHAR(24) NOT NULL,
    quantity REAL NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    effective_date DATE,
    expire_date DATE,
    source_type VARCHAR(24) NOT NULL DEFAULT 'MANUAL',
    source_id INTEGER NOT NULL DEFAULT 0,
    remark VARCHAR(256),
    org_id INTEGER
);

CREATE TABLE absence_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    absence_type_id INTEGER NOT NULL,
    total_quantity REAL NOT NULL DEFAULT 0,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    request_status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    approver_id INTEGER,
    approved_at DATETIME
);

CREATE TABLE absence_request_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    request_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    quantity REAL NOT NULL DEFAULT 1
);
"""


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
    c.executescript(_SCHEMA)
    c.execute("""INSERT INTO absence_types (tenant_id, code, name, unit)
                 VALUES (1, 'ANNUAL', '年假', 'DAY')""")
    c.execute("""INSERT INTO absence_plans (tenant_id, code, name, absence_type_id)
                 VALUES (1, 'PLAN-ANNUAL', '年假账户', 1)""")
    c.commit()
    yield c
    c.close()


from meta.services.absence_calc_service import (  # noqa: E402
    read_balance,
    append_event,
    on_request_approved,
    grant_accrual,
    EVENT_GRANT, EVENT_USE, EVENT_EXPIRE,
)

T = 1  # tenant_id
P = 1  # plan_id
E = 100  # employee_id


# ---------------------------------------------------------------------------
# 余额读时派生
# ---------------------------------------------------------------------------

def test_balance_zero_initially(conn):
    assert read_balance(conn, T, E, P) == 0.0


def test_grant_increases_balance(conn):
    append_event(conn, T, E, P, EVENT_GRANT, 5.0)
    assert read_balance(conn, T, E, P) == 5.0
    append_event(conn, T, E, P, EVENT_GRANT, 10.0)
    assert read_balance(conn, T, E, P) == 15.0


def test_use_decreases_balance(conn):
    append_event(conn, T, E, P, EVENT_GRANT, 10.0)
    append_event(conn, T, E, P, EVENT_USE, 3.0, source_type='REQUEST', source_id=42)
    assert read_balance(conn, T, E, P) == 7.0


def test_expire_decreases_balance(conn):
    append_event(conn, T, E, P, EVENT_GRANT, 5.0)
    append_event(conn, T, E, P, EVENT_EXPIRE, 2.0)
    assert read_balance(conn, T, E, P) == 3.0


def test_balance_per_plan_isolation(conn):
    # 多 plan 隔离
    conn.execute("""INSERT INTO absence_plans (tenant_id, code, name, absence_type_id)
                    VALUES (1, 'PLAN-ANNUAL-2', '年假2', 1)""")
    append_event(conn, T, E, P, EVENT_GRANT, 10.0)
    append_event(conn, T, E, 2, EVENT_GRANT, 20.0)
    assert read_balance(conn, T, E, P) == 10.0
    assert read_balance(conn, T, E, 2) == 20.0


def test_balance_per_employee_isolation(conn):
    append_event(conn, T, E, P, EVENT_GRANT, 10.0)
    append_event(conn, T, 200, P, EVENT_GRANT, 20.0)
    assert read_balance(conn, T, E, P) == 10.0
    assert read_balance(conn, T, 200, P) == 20.0


# ---------------------------------------------------------------------------
# 余额不足拒绝
# ---------------------------------------------------------------------------

def test_use_rejected_when_insufficient(conn):
    with pytest.raises(ValueError) as exc:
        append_event(conn, T, E, P, EVENT_USE, 5.0)  # 余额 0 → 拒绝
    assert 'INSUFFICIENT_BALANCE' in str(exc.value)
    # 半余额也拒绝超额
    append_event(conn, T, E, P, EVENT_GRANT, 3.0)
    with pytest.raises(ValueError) as exc:
        append_event(conn, T, E, P, EVENT_USE, 5.0)
    assert 'INSUFFICIENT_BALANCE' in str(exc.value)
    # 精确余额刚好够
    append_event(conn, T, E, P, EVENT_USE, 3.0)
    assert read_balance(conn, T, E, P) == 0.0


def test_negative_limit_allows_overdraft_within_floor(conn):
    # R-LEV-5：允许负余额至 plan.negative_limit
    plan_id = conn.execute(
        "INSERT INTO absence_plans (tenant_id, code, name, absence_type_id, negative_limit) "
        "VALUES (1, 'PLAN-NEG', '可透支', 1, 2)").lastrowid
    conn.commit()
    append_event(conn, T, E, plan_id, EVENT_USE, 2.0)
    assert read_balance(conn, T, E, plan_id) == -2.0
    with pytest.raises(ValueError) as exc:
        append_event(conn, T, E, plan_id, EVENT_USE, 0.5)
    assert 'INSUFFICIENT_BALANCE' in str(exc.value)


def test_ceiling_blocks_grant_over_limit(conn):
    plan_id = conn.execute(
        "INSERT INTO absence_plans (tenant_id, code, name, absence_type_id, ceiling) "
        "VALUES (1, 'PLAN-CAP', '封顶', 1, 5)").lastrowid
    conn.commit()
    append_event(conn, T, E, plan_id, EVENT_GRANT, 3.0)
    with pytest.raises(ValueError) as exc:
        append_event(conn, T, E, plan_id, EVENT_GRANT, 3.0)
    assert 'BALANCE_CEILING_EXCEEDED' in str(exc.value)


def test_grant_always_succeeds(conn):
    # GRANT 是 + 事件，无余额门禁（未设 ceiling）
    r = append_event(conn, T, E, P, EVENT_GRANT, 999.0)
    assert r['balance_after'] == 999.0


# ---------------------------------------------------------------------------
# 审批回调
# ---------------------------------------------------------------------------

def test_on_request_approved_writes_use(conn):
    # 先 grant
    grant_accrual(conn, T, E, P, 10.0)
    # 插入一个 APPROVED 的 absence_request（对应 absence_type_id=1 → plan absence_type_id=1 匹配）
    # total_quantity 故意写脏值 1.0，应以明细 Σ=2.5 重算覆盖（S22 / AC29）
    conn.execute("""INSERT INTO absence_requests
        (tenant_id, employee_id, absence_type_id, total_quantity, unit,
         request_status, approver_id, approved_at)
        VALUES (1, 100, 1, 1.0, 'DAY', 'APPROVED', 50, datetime('now'))""")
    conn.execute("""INSERT INTO absence_request_days
        (tenant_id, request_id, work_date, quantity)
        VALUES (1, 1, '2026-12-01', 2.5)""")
    conn.commit()
    r = on_request_approved(conn, T, request_id=1)
    assert r['ledger_id'] is not None
    assert r['balance_after'] == 7.5  # 10 - 2.5
    assert r['total_quantity'] == 2.5
    # total_quantity 已按明细回填
    row = conn.execute(
        'SELECT total_quantity FROM absence_requests WHERE id=1').fetchone()
    assert row[0] == 2.5
    # ledger 行 source_type/source_id 正确
    row = conn.execute(
        'SELECT event_type, source_type, source_id FROM absence_ledgers '
        'WHERE id=?', (r['ledger_id'],)).fetchone()
    assert row == ('USE', 'REQUEST', 1)


def test_on_request_approved_unit_mismatch_rejected(conn):
    grant_accrual(conn, T, E, P, 10.0)
    # absence_type.unit=DAY，申请单位写 HOUR → 拒绝
    conn.execute("""INSERT INTO absence_requests
        (tenant_id, employee_id, absence_type_id, total_quantity, unit,
         request_status, approver_id, approved_at)
        VALUES (1, 100, 1, 2.0, 'HOUR', 'APPROVED', 50, datetime('now'))""")
    conn.execute("""INSERT INTO absence_request_days
        (tenant_id, request_id, work_date, quantity)
        VALUES (1, 1, '2026-12-01', 2.0)""")
    conn.commit()
    with pytest.raises(ValueError) as exc:
        on_request_approved(conn, T, request_id=1)
    assert 'ABSENCE_UNIT_MISMATCH' in str(exc.value)


def test_on_request_approved_missing_plan_rejected(conn):
    # absence_type_id=2 无对应 absence_plan
    conn.execute("""INSERT INTO absence_types (tenant_id, code, name, unit)
                    VALUES (1, 'COMP', '调休', 'HOUR')""")
    conn.execute("""INSERT INTO absence_requests
        (tenant_id, employee_id, absence_type_id, total_quantity, unit,
         request_status, approver_id, approved_at)
        VALUES (1, 100, 2, 1.0, 'HOUR', 'APPROVED', 50, datetime('now'))""")
    conn.execute("""INSERT INTO absence_request_days
        (tenant_id, request_id, work_date, quantity)
        VALUES (1, 1, '2026-12-01', 1.0)""")
    conn.commit()
    with pytest.raises(ValueError) as exc:
        on_request_approved(conn, T, request_id=1)
    assert 'ABSENCE_PLAN_MISSING' in str(exc.value)


# ---------------------------------------------------------------------------
# append_event 返回结构
# ---------------------------------------------------------------------------

def test_append_returns_balance_after(conn):
    r = append_event(conn, T, E, P, EVENT_GRANT, 5.0)
    assert 'ledger_id' in r and r['ledger_id'] is not None
    assert r['balance_after'] == 5.0


def test_invalid_event_type_rejected(conn):
    with pytest.raises(ValueError):
        append_event(conn, T, E, P, 'UNKNOWN_XYZ', 5.0)