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
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL, name VARCHAR(128) NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    is_paid INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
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
    batch_id INTEGER NOT NULL DEFAULT 0,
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
    c = _p2_mem_conn()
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
    consume_balance,
    open_batches,
    on_request_approved,
    on_request_cancelled,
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


# ---------------------------------------------------------------------------
# H11 批号核销：GRANT 即批号 / FEFO / 跨批拆行 / LIFO 回补
# ---------------------------------------------------------------------------

def _insert_request(conn, quantity, unit='DAY'):
    cur = conn.execute("""INSERT INTO absence_requests
        (tenant_id, employee_id, absence_type_id, total_quantity, unit,
         request_status, approver_id, approved_at)
        VALUES (1, 100, 1, ?, ?, 'APPROVED', 50, datetime('now'))""",
                       (quantity, unit))
    request_id = cur.lastrowid
    conn.execute("""INSERT INTO absence_request_days
        (tenant_id, request_id, work_date, quantity)
        VALUES (1, ?, '2026-12-01', ?)""", (request_id, quantity))
    conn.commit()
    return request_id


def test_grant_row_is_its_own_batch(conn):
    """同日同员工/计划两次授予：批号=自身 id，幂等键不互撞。"""
    first = grant_accrual(conn, T, E, P, 5.0, effective_date='2026-01-01')
    second = grant_accrual(conn, T, E, P, 5.0, effective_date='2026-01-01')

    assert first['batch_id'] == first['ledger_id']
    assert second['batch_id'] == second['ledger_id']
    assert second['ledger_id'] == first['ledger_id'] + 1
    assert read_balance(conn, T, E, P) == 10.0


def test_consume_fefo_prefers_nearest_expiry(conn):
    """FEFO：先核销到期日最近的批次，跨批自动拆多行。"""
    early = grant_accrual(conn, T, E, P, 5.0,
                          effective_date='2026-01-01', expire_date='2026-06-30')
    late = grant_accrual(conn, T, E, P, 5.0,
                         effective_date='2026-02-01', expire_date='2026-12-31')

    result = consume_balance(conn, T, E, P, 7.0, source_type='REQUEST',
                             source_id=1, effective_date='2026-03-01')

    assert result['chunks'] == [(early['batch_id'], 5.0), (late['batch_id'], 2.0)]
    assert result['total_quantity'] == 7.0
    rows = conn.execute(
        'SELECT batch_id, quantity FROM absence_ledgers WHERE event_type=? '
        'ORDER BY id', (EVENT_USE,)).fetchall()
    assert rows == [(early['batch_id'], 5.0), (late['batch_id'], 2.0)]
    assert read_balance(conn, T, E, P) == 3.0
    # 早到期批次已核销完，只剩后到期批次 3
    assert open_batches(conn, T, E, P, '2026-03-01') == [(late['batch_id'], 3.0)]


def test_consume_exhausts_expiring_batch_before_open_ended(conn):
    """无到期日批次排在最后核销。"""
    open_ended = grant_accrual(conn, T, E, P, 5.0, effective_date='2025-01-01')
    expiring = grant_accrual(conn, T, E, P, 5.0,
                             effective_date='2025-02-01', expire_date='2026-12-31')

    result = consume_balance(conn, T, E, P, 6.0, source_type='REQUEST',
                             source_id=1, effective_date='2026-03-01')

    assert result['chunks'] == [(expiring['batch_id'], 5.0),
                                (open_ended['batch_id'], 1.0)]


def test_on_request_approved_is_idempotent(conn):
    """同一申请重复审批：不重复扣减，返回原 USE 行。"""
    grant_accrual(conn, T, E, P, 10.0, effective_date='2026-01-01')
    request_id = _insert_request(conn, 2.5)

    first = on_request_approved(conn, T, request_id=request_id)
    second = on_request_approved(conn, T, request_id=request_id)

    assert second['already_applied'] is True
    assert second['ledger_ids'] == first['ledger_ids']
    assert read_balance(conn, T, E, P) == 7.5
    assert conn.execute(
        'SELECT COUNT(*) FROM absence_ledgers WHERE event_type=?',
        (EVENT_USE,)).fetchone()[0] == 1


def test_on_request_cancelled_reverses_batches_lifo(conn):
    """取消申请：按 USE 批次 LIFO 回补，逐批写 REVERSE，可重复执行收敛。"""
    early = grant_accrual(conn, T, E, P, 5.0,
                          effective_date='2026-01-01', expire_date='2026-06-30')
    late = grant_accrual(conn, T, E, P, 5.0,
                         effective_date='2026-02-01', expire_date='2026-12-31')
    request_id = _insert_request(conn, 7.0)
    on_request_approved(conn, T, request_id=request_id)
    assert read_balance(conn, T, E, P) == 3.0

    result = on_request_cancelled(conn, T, request_id=request_id)

    assert result['reversed'] is True
    assert result['quantity'] == 7.0
    rows = conn.execute(
        "SELECT batch_id, quantity FROM absence_ledgers WHERE event_type='REVERSE' "
        'ORDER BY id').fetchall()
    # LIFO：后核销的后到期批 2 先回补，再回补早到期批 5；回补量为负
    assert rows == [(late['batch_id'], -2.0), (early['batch_id'], -5.0)]
    assert read_balance(conn, T, E, P) == 10.0

    again = on_request_cancelled(conn, T, request_id=request_id)
    assert again['reversed'] is False
    assert read_balance(conn, T, E, P) == 10.0

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
