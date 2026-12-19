# -*- coding: utf-8 -*-
"""[P1] HCM 审批回调：attendance_approval_service 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §12.8 S19 / R-LEV-6 / R-LEV-7
范围:
  · 请假审批：submitted → approved 写投影 + ledger.USE；重复审批幂等
  · 请假驳回：submitted → rejected，不写余额；重复驳回幂等
  · 加班审批：submitted → approved 后委托加班认定；重复审批不重复认定
  · 非法状态 / 跨租户 / 不存在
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
    name VARCHAR(128) NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY'
);

CREATE TABLE absence_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    absence_type_id INTEGER NOT NULL,
    ceiling REAL,
    negative_limit REAL NOT NULL DEFAULT 0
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
    reason_id INTEGER,
    plan_id INTEGER,
    start_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    approver_id INTEGER,
    approved_at DATETIME,
    updated_at DATETIME
);

CREATE TABLE absence_request_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    request_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    quantity REAL NOT NULL DEFAULT 1
);

CREATE TABLE overtime_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    planned_minutes INTEGER NOT NULL,
    ot_type VARCHAR(16) NOT NULL DEFAULT 'WEEKDAY',
    comp_type VARCHAR(16) NOT NULL DEFAULT 'PAY',
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    updated_at DATETIME
);

CREATE TABLE overtime_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL DEFAULT 0,
    request_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'CONFIRMED'
);
"""

T = 1
E = 100


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO absence_types (tenant_id, name, unit) VALUES (1, '年假', 'DAY')")
    c.execute("INSERT INTO absence_plans (tenant_id, code, absence_type_id) VALUES (1, 'PLAN-ANNUAL', 1)")
    # 预置余额（读时 SUM 派生），避免 USE 触发 INSUFFICIENT_BALANCE
    c.execute(
        'INSERT INTO absence_ledgers (tenant_id, employee_id, plan_id, '
        "event_type, quantity, source_type) VALUES (1, 100, 1, 'GRANT', 10, 'MANUAL')")
    # H11：授予行即批号，审批扣减按批核销
    c.execute('UPDATE absence_ledgers SET batch_id=id')
    c.commit()
    yield c
    c.close()


def _insert_absence_request(conn, status='submitted', tenant_id=T,
                            employee_id=E, quantity=2.0):
    cur = conn.execute(
        'INSERT INTO absence_requests (tenant_id, employee_id, absence_type_id, '
        'total_quantity, unit, status) VALUES (?, ?, 1, ?, \'DAY\', ?)',
        (tenant_id, employee_id, quantity, status),
    )
    request_id = cur.lastrowid
    for day in range(int(quantity)):
        conn.execute(
            'INSERT INTO absence_request_days (tenant_id, request_id, work_date, quantity) '
            'VALUES (?, ?, ?, 1)',
            (tenant_id, request_id, '2026-12-{0:02d}'.format(day + 1)),
        )
    return request_id


def _insert_overtime_request(conn, status='submitted', tenant_id=T):
    cur = conn.execute(
        'INSERT INTO overtime_requests (tenant_id, employee_id, work_date, '
        'planned_minutes, status) VALUES (?, ?, ?, 120, ?)',
        (tenant_id, E, '2026-12-01', status),
    )
    return cur.lastrowid


from meta.services import attendance_approval_service as svc  # noqa: E402


# ---------------------------------------------------------------------------
# 请假审批
# ---------------------------------------------------------------------------

def test_approve_absence_request_writes_projection_and_ledger(conn):
    request_id = _insert_absence_request(conn)

    result = svc.approve_absence_request(conn, T, request_id, approver_id=9)

    assert result['new_status'] == 'approved'
    assert result['already_applied'] is False
    assert result['total_quantity'] == 2.0
    row = conn.execute(
        'SELECT status, approver_id, approved_at FROM absence_requests WHERE id=?',
        (request_id,)).fetchone()
    assert row[0] == 'approved'
    assert row[1] == 9
    assert row[2]
    ledger = conn.execute(
        "SELECT event_type, quantity, source_type, source_id FROM absence_ledgers "
        "WHERE tenant_id=? AND source_id=? AND event_type='USE'",
        (T, request_id)).fetchall()
    assert ledger == [('USE', 2.0, 'REQUEST', request_id)]


def test_approve_absence_request_is_idempotent(conn):
    request_id = _insert_absence_request(conn)
    first = svc.approve_absence_request(conn, T, request_id)
    second = svc.approve_absence_request(conn, T, request_id)

    assert first['already_applied'] is False
    assert second['already_applied'] is True
    count = conn.execute(
        "SELECT COUNT(*) FROM absence_ledgers WHERE source_id=? AND event_type='USE'",
        (request_id,)).fetchone()[0]
    assert count == 1


def test_reject_absence_request_does_not_write_ledger(conn):
    request_id = _insert_absence_request(conn)

    result = svc.reject_absence_request(conn, T, request_id, approver_id=9)
    again = svc.reject_absence_request(conn, T, request_id)

    assert result['new_status'] == 'rejected'
    assert result['already_applied'] is False
    assert again['already_applied'] is True
    status = conn.execute(
        'SELECT status, approver_id FROM absence_requests WHERE id=?',
        (request_id,)).fetchone()
    assert status[0] == 'rejected'
    assert status[1] == 9
    assert conn.execute(
        "SELECT COUNT(*) FROM absence_ledgers WHERE event_type='USE'"
    ).fetchone()[0] == 0


def test_absence_request_invalid_state_rejected(conn):
    request_id = _insert_absence_request(conn, status='draft')
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_STATE_INVALID'):
        svc.approve_absence_request(conn, T, request_id)


def test_absence_request_not_found(conn):
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_NOT_FOUND'):
        svc.approve_absence_request(conn, T, 999)


def test_absence_request_tenant_isolation(conn):
    request_id = _insert_absence_request(conn, tenant_id=2)
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_NOT_FOUND'):
        svc.approve_absence_request(conn, T, request_id)


# ---------------------------------------------------------------------------
# 加班审批
# ---------------------------------------------------------------------------

def test_approve_overtime_request_cas_then_confirm(conn, monkeypatch):
    request_id = _insert_overtime_request(conn)
    calls = []

    def fake_confirm(c, tenant_id, rid, approved_minutes=None, source='REQUEST'):
        calls.append((tenant_id, rid, approved_minutes, source))
        return {'record_id': 77, 'rate': 1.5, 'comp_time_ledger_id': None}

    monkeypatch.setattr(svc, 'confirm_overtime', fake_confirm)

    result = svc.approve_overtime_request(conn, T, request_id, approved_minutes=90)

    assert result == {
        'request_id': request_id,
        'new_status': 'approved',
        'already_applied': False,
        'record_id': 77,
        'rate': 1.5,
        'comp_time_ledger_id': None,
    }
    assert calls == [(T, request_id, 90, 'REQUEST')]
    status = conn.execute(
        'SELECT status FROM overtime_requests WHERE id=?', (request_id,)).fetchone()[0]
    assert status == 'approved'


def test_approve_overtime_request_is_idempotent(conn, monkeypatch):
    request_id = _insert_overtime_request(conn, status='approved')
    calls = []
    monkeypatch.setattr(
        svc, 'confirm_overtime',
        lambda *args, **kwargs: calls.append(args) or {})

    result = svc.approve_overtime_request(conn, T, request_id)

    assert result['already_applied'] is True
    assert calls == []


def test_reject_overtime_request(conn):
    request_id = _insert_overtime_request(conn)

    result = svc.reject_overtime_request(conn, T, request_id)
    again = svc.reject_overtime_request(conn, T, request_id)

    assert result['already_applied'] is False
    assert again['already_applied'] is True
    status = conn.execute(
        'SELECT status FROM overtime_requests WHERE id=?', (request_id,)).fetchone()[0]
    assert status == 'rejected'


def test_overtime_invalid_state_rejected(conn):
    request_id = _insert_overtime_request(conn, status='draft')
    with pytest.raises(ValueError, match='OVERTIME_REQUEST_STATE_INVALID'):
        svc.reject_overtime_request(conn, T, request_id)


def test_overtime_not_found(conn):
    with pytest.raises(ValueError, match='OVERTIME_REQUEST_NOT_FOUND'):
        svc.reject_overtime_request(conn, T, 999)


# ---------------------------------------------------------------------------
# 提交（draft → submitted）
# ---------------------------------------------------------------------------

def test_submit_absence_request_transitions_draft(conn):
    request_id = _insert_absence_request(conn, status='draft')

    result = svc.submit_absence_request(conn, T, request_id)
    again = svc.submit_absence_request(conn, T, request_id)

    assert result == {
        'request_id': request_id,
        'new_status': 'submitted',
        'already_applied': False,
    }
    assert again['already_applied'] is True
    status = conn.execute(
        'SELECT status FROM absence_requests WHERE id=?', (request_id,)).fetchone()[0]
    assert status == 'submitted'


def test_submit_absence_request_rejects_non_draft(conn):
    request_id = _insert_absence_request(conn, status='approved')
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_STATE_INVALID'):
        svc.submit_absence_request(conn, T, request_id)


def test_submit_absence_request_not_found(conn):
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_NOT_FOUND'):
        svc.submit_absence_request(conn, T, 999)


def test_submit_overtime_request_transitions_draft(conn):
    request_id = _insert_overtime_request(conn, status='draft')

    result = svc.submit_overtime_request(conn, T, request_id)
    again = svc.submit_overtime_request(conn, T, request_id)

    assert result['new_status'] == 'submitted'
    assert result['already_applied'] is False
    assert again['already_applied'] is True
    status = conn.execute(
        'SELECT status FROM overtime_requests WHERE id=?', (request_id,)).fetchone()[0]
    assert status == 'submitted'


def test_submit_overtime_request_rejects_non_draft(conn):
    request_id = _insert_overtime_request(conn, status='approved')
    with pytest.raises(ValueError, match='OVERTIME_REQUEST_STATE_INVALID'):
        svc.submit_overtime_request(conn, T, request_id)


# ---------------------------------------------------------------------------
# handler 适配层：审批平台信封（data.new_status / 失败码）
# ---------------------------------------------------------------------------

@pytest.fixture
def handler_env(conn, monkeypatch):
    """把 handler 的事务与租户上下文替换为内存库（免平台单例）。"""
    monkeypatch.setattr(svc, '_run_in_transaction', lambda work: work(conn))
    monkeypatch.setattr(svc, '_tenant_id', lambda: T)
    return conn


def test_absence_submit_handler_envelope(handler_env):
    request_id = _insert_absence_request(handler_env, status='draft')

    result = svc.absence_request_submit_handler(
        {'id': request_id, 'absence_request_id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'submitted'
    assert result['data']['request_id'] == request_id


def test_absence_submit_handler_uses_id_key_fallback(handler_env):
    request_id = _insert_absence_request(handler_env, status='draft')

    result = svc.absence_request_submit_handler({'absence_request_id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'submitted'


def test_absence_approve_handler_passes_approver(handler_env, monkeypatch):
    request_id = _insert_absence_request(handler_env)
    monkeypatch.setattr(svc, '_approver_employee_id', lambda c, t: 9)

    result = svc.absence_request_approve_handler({'id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'approved'
    assert result['data']['ledger_id']
    approver = handler_env.execute(
        'SELECT approver_id FROM absence_requests WHERE id=?',
        (request_id,)).fetchone()[0]
    assert approver == 9


def test_absence_reject_handler_envelope(handler_env):
    request_id = _insert_absence_request(handler_env)

    result = svc.absence_request_reject_handler({'id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'rejected'


def test_overtime_submit_handler_envelope(handler_env):
    request_id = _insert_overtime_request(handler_env, status='draft')

    result = svc.overtime_request_submit_handler({'id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'submitted'


def test_overtime_approve_handler_envelope(handler_env, monkeypatch):
    request_id = _insert_overtime_request(handler_env)
    monkeypatch.setattr(
        svc, 'confirm_overtime',
        lambda *args, **kwargs: {'record_id': 77, 'rate': 1.5,
                                 'comp_time_ledger_id': None})

    result = svc.overtime_request_approve_handler({'id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'approved'
    assert result['data']['record_id'] == 77


def test_overtime_reject_handler_envelope(handler_env):
    request_id = _insert_overtime_request(handler_env)

    result = svc.overtime_request_reject_handler({'id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'rejected'


def test_handler_failure_envelope_keeps_business_code(handler_env):
    request_id = _insert_absence_request(handler_env, status='draft')

    result = svc.absence_request_approve_handler({'id': request_id})

    assert result['success'] is False
    assert result['code'] == 'ABSENCE_REQUEST_STATE_INVALID'


def test_handler_missing_record_id(handler_env):
    result = svc.absence_request_submit_handler({})

    assert result['success'] is False
    assert result['code'] == 'REQUEST_ID_REQUIRED'


# ---------------------------------------------------------------------------
# 取消（submitted / approved → cancelled）
# ---------------------------------------------------------------------------

from meta.services.absence_calc_service import read_balance  # noqa: E402


def _use_ledger_count(conn, request_id):
    return conn.execute(
        "SELECT COUNT(*) FROM absence_ledgers WHERE source_type='REQUEST' "
        "AND source_id=? AND event_type='REVERSE'", (request_id,)).fetchone()[0]


def test_cancel_submitted_absence_closes_without_ledger(conn):
    request_id = _insert_absence_request(conn)

    result = svc.cancel_absence_request(conn, T, request_id)

    assert result == {
        'request_id': request_id,
        'new_status': 'cancelled',
        'already_applied': False,
    }
    assert conn.execute(
        'SELECT status FROM absence_requests WHERE id=?', (request_id,)).fetchone()[0] == 'cancelled'
    assert _use_ledger_count(conn, request_id) == 0


def test_cancel_approved_absence_reverses_balance(conn):
    request_id = _insert_absence_request(conn)
    svc.approve_absence_request(conn, T, request_id)
    assert read_balance(conn, T, E, 1) == 8.0

    result = svc.cancel_absence_request(conn, T, request_id)

    assert result['new_status'] == 'cancelled'
    assert result['already_applied'] is False
    assert result['reversed'] is True
    assert result['ledger_id']
    assert read_balance(conn, T, E, 1) == 10.0
    row = conn.execute(
        "SELECT event_type, quantity FROM absence_ledgers "
        "WHERE source_type='REQUEST' AND source_id=? AND event_type='REVERSE'",
        (request_id,)).fetchone()
    assert row == ('REVERSE', -2.0)


def test_cancel_absence_is_idempotent(conn):
    request_id = _insert_absence_request(conn)
    svc.approve_absence_request(conn, T, request_id)

    first = svc.cancel_absence_request(conn, T, request_id)
    second = svc.cancel_absence_request(conn, T, request_id)

    assert first['already_applied'] is False
    assert second['already_applied'] is True
    assert _use_ledger_count(conn, request_id) == 1
    assert read_balance(conn, T, E, 1) == 10.0


@pytest.mark.parametrize('status', ['draft', 'rejected'])
def test_cancel_absence_rejects_other_states(conn, status):
    request_id = _insert_absence_request(conn, status=status)
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_STATE_INVALID'):
        svc.cancel_absence_request(conn, T, request_id)


def test_cancel_absence_not_found(conn):
    with pytest.raises(ValueError, match='ABSENCE_REQUEST_NOT_FOUND'):
        svc.cancel_absence_request(conn, T, 999)


def test_cancel_submitted_overtime_closes_without_reversal(conn, monkeypatch):
    request_id = _insert_overtime_request(conn)
    calls = []
    monkeypatch.setattr(svc, 'reverse_overtime',
                        lambda *args, **kwargs: calls.append(args) or {})

    result = svc.cancel_overtime_request(conn, T, request_id)

    assert result['new_status'] == 'cancelled'
    assert result['already_applied'] is False
    assert calls == []
    assert conn.execute(
        'SELECT status FROM overtime_requests WHERE id=?', (request_id,)).fetchone()[0] == 'cancelled'


def test_cancel_approved_overtime_reverses_record(conn, monkeypatch):
    request_id = _insert_overtime_request(conn, status='approved')
    conn.execute(
        "INSERT INTO overtime_records (tenant_id, employee_id, request_id, status) "
        "VALUES (?, ?, ?, 'CONFIRMED')", (T, E, request_id))
    conn.commit()
    calls = []

    def fake_reverse(c, tenant_id, record_id, remark=None):
        calls.append((tenant_id, record_id, remark))
        return {'record_id': record_id, 'comp_time_ledger_id': 88}

    monkeypatch.setattr(svc, 'reverse_overtime', fake_reverse)

    result = svc.cancel_overtime_request(conn, T, request_id)
    again = svc.cancel_overtime_request(conn, T, request_id)

    assert result['new_status'] == 'cancelled'
    assert result['reversed'] is True
    assert result['record_id'] is not None
    assert result['comp_time_ledger_id'] == 88
    assert calls[0][0] == T
    assert 'cancelled' in (calls[0][2] or '')
    assert len(calls) == 1
    assert again['already_applied'] is True


def test_absence_cancel_handler_envelope(handler_env):
    request_id = _insert_absence_request(handler_env, status='approved')

    result = svc.absence_request_cancel_handler({'id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'cancelled'
    assert result['data']['request_id'] == request_id


def test_overtime_cancel_handler_envelope(handler_env):
    request_id = _insert_overtime_request(handler_env)

    result = svc.overtime_request_cancel_handler(
        {'overtime_request_id': request_id})

    assert result['success'] is True
    assert result['data']['new_status'] == 'cancelled'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
