# -*- coding: utf-8 -*-
"""[S5] HCM 考勤：attendance_exception_appeal_service 单元测试（申诉 P4）。

范围:
  · submit（考勤组快照 + 关账保护 + 同类型在途去重 + 幂等 + 非法异常类型）
  · approve（CAS → 同事务触发日结果重算 + 关账保护 + 幂等不重复重算）
  · reject / cancel（CAS 与 APPROVED 不可取消）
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

T = 1
E = 100
GROUP = 1
WORK_DATE = '2026-12-09'

_SCHEMA = """
CREATE TABLE attendance_exception_appeals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    group_id INTEGER,
    work_date DATE NOT NULL,
    exception_type VARCHAR(16) NOT NULL,
    reason VARCHAR(500),
    evidence_document_id INTEGER,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    approver_id INTEGER,
    decided_at DATETIME,
    decision_note VARCHAR(500),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    punch_rule_id INTEGER,
    work_time_system_id INTEGER,
    calendar_id INTEGER
);

CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME
);

CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    status VARCHAR(16) NOT NULL
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO attendance_groups (id) VALUES (?)", (GROUP,))
    c.execute(
        "INSERT INTO attendance_group_members (group_id, employee_id, effective_from) "
        "VALUES (?, ?, '2020-01-01 00:00:00')", (GROUP, E))
    yield c
    c.close()


@pytest.fixture
def recalc_calls(monkeypatch):
    """拦截重算：申诉服务只负责触发，日结果由计算器唯一产出。"""
    calls = []

    def _fake(conn, tenant_id, employee_ids, date_from, date_to, **kwargs):
        calls.append((tenant_id, tuple(employee_ids), date_from, date_to))
        return {'employee_count': len(employee_ids), 'day_count': 1,
                'processed': 1, 'failed': 0, 'skipped': 0, 'results': []}

    monkeypatch.setattr(svc, 'recalculate_range', _fake)
    return calls


from meta.services import attendance_exception_appeal_service as svc  # noqa: E402
from meta.services.attendance_exception_appeal_service import (  # noqa: E402
    STATUS_APPROVED,
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    approve_appeal,
    cancel_appeal,
    reject_appeal,
    submit_appeal,
)


def _make_appeal(conn, *, status=STATUS_DRAFT, exception_type='LATE',
                 work_date=WORK_DATE, employee_id=E, group_id=None, tenant_id=T,
                 reason='地铁故障'):
    cur = conn.execute(
        'INSERT INTO attendance_exception_appeals '
        '(tenant_id, employee_id, group_id, work_date, exception_type, reason, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, employee_id, group_id, work_date, exception_type, reason, status),
    )
    return cur.lastrowid


def _status(conn, appeal_id):
    return conn.execute(
        'SELECT status FROM attendance_exception_appeals WHERE id=?', (appeal_id,)
    ).fetchone()[0]


def _close_period(conn, employee_id=E, work_date=WORK_DATE):
    conn.execute(
        "INSERT INTO attendance_period_summaries "
        "(employee_id, period_start, period_end, status) VALUES (?, '2026-12-01', '2026-12-31', 'CLOSED')",
        (employee_id,),
    )


# ---------------------------------------------------------------------------
# submit
# ---------------------------------------------------------------------------

def test_submit_ok_snapshots_group(conn):
    appeal_id = _make_appeal(conn)

    r = submit_appeal(conn, T, appeal_id)

    assert r['new_status'] == STATUS_SUBMITTED
    assert r['already_applied'] is False
    assert r['group_id'] == GROUP
    assert _status(conn, appeal_id) == STATUS_SUBMITTED
    row = conn.execute(
        'SELECT group_id FROM attendance_exception_appeals WHERE id=?', (appeal_id,)
    ).fetchone()
    assert row[0] == GROUP


def test_submit_idempotent(conn):
    appeal_id = _make_appeal(conn)
    submit_appeal(conn, T, appeal_id)

    r = submit_appeal(conn, T, appeal_id)

    assert r['already_applied'] is True
    assert r['new_status'] == STATUS_SUBMITTED


@pytest.mark.parametrize('status', [STATUS_REJECTED, STATUS_APPROVED, STATUS_CANCELLED])
def test_submit_rejects_invalid_state(conn, status):
    appeal_id = _make_appeal(conn, status=status)

    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T, appeal_id)
    assert 'APPEAL_STATE_INVALID' in str(exc.value)


def test_submit_rejects_duplicate_same_type(conn):
    _make_appeal(conn, status=STATUS_SUBMITTED)
    appeal_id = _make_appeal(conn)

    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T, appeal_id)
    assert 'APPEAL_DUPLICATE_EXCEPTION' in str(exc.value)


def test_submit_allows_different_exception_type(conn):
    _make_appeal(conn, status=STATUS_SUBMITTED, exception_type='LATE')
    appeal_id = _make_appeal(conn, exception_type='EARLY')

    r = submit_appeal(conn, T, appeal_id)

    assert r['new_status'] == STATUS_SUBMITTED
    assert r['exception_type'] == 'EARLY'


def test_submit_rejects_closed_period(conn):
    _close_period(conn)
    appeal_id = _make_appeal(conn)

    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T, appeal_id)
    assert 'APPEAL_PERIOD_CLOSED' in str(exc.value)
    assert _status(conn, appeal_id) == STATUS_DRAFT


def test_submit_requires_group_snapshot(conn):
    conn.execute('DELETE FROM attendance_group_members')
    appeal_id = _make_appeal(conn)

    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T, appeal_id)
    assert 'ATTENDANCE_GROUP_MISSING' in str(exc.value)


def test_submit_rejects_unknown_exception_type(conn):
    appeal_id = _make_appeal(conn, exception_type='ABSENT')

    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T, appeal_id)
    assert 'APPEAL_TYPE_INVALID' in str(exc.value)


def test_submit_missing_appeal(conn):
    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T, 9999)
    assert 'APPEAL_NOT_FOUND' in str(exc.value)


def test_submit_is_tenant_scoped(conn):
    appeal_id = _make_appeal(conn)

    with pytest.raises(ValueError) as exc:
        submit_appeal(conn, T + 1, appeal_id)
    assert 'APPEAL_NOT_FOUND' in str(exc.value)


# ---------------------------------------------------------------------------
# approve
# ---------------------------------------------------------------------------

def test_approve_recalculates(conn, recalc_calls):
    appeal_id = _make_appeal(conn, status=STATUS_SUBMITTED)
    conn.execute('UPDATE attendance_exception_appeals SET group_id=? WHERE id=?',
                 (GROUP, appeal_id))

    r = approve_appeal(conn, T, appeal_id, approver_id=9, comment='同意')

    assert r['new_status'] == STATUS_APPROVED
    assert r['already_applied'] is False
    assert r['recalculated'] is True
    assert r['exception_type'] == 'LATE'
    assert recalc_calls == [(T, (E,), WORK_DATE, WORK_DATE)]
    row = conn.execute(
        'SELECT status, approver_id, decision_note FROM attendance_exception_appeals '
        'WHERE id=?', (appeal_id,)).fetchone()
    assert row[0] == STATUS_APPROVED
    assert row[1] == 9
    assert row[2] == '同意'


def test_approve_idempotent_does_not_recalc(conn, recalc_calls):
    appeal_id = _make_appeal(conn, status=STATUS_SUBMITTED)
    approve_appeal(conn, T, appeal_id)

    r = approve_appeal(conn, T, appeal_id)

    assert r['already_applied'] is True
    assert r['new_status'] == STATUS_APPROVED
    assert r['recalculated'] is False
    assert len(recalc_calls) == 1


def test_approve_rejects_non_submitted(conn, recalc_calls):
    appeal_id = _make_appeal(conn, status=STATUS_DRAFT)

    with pytest.raises(ValueError) as exc:
        approve_appeal(conn, T, appeal_id)
    assert 'APPEAL_STATE_INVALID' in str(exc.value)
    assert recalc_calls == []


def test_approve_rejects_closed_period(conn, recalc_calls):
    appeal_id = _make_appeal(conn, status=STATUS_SUBMITTED)
    _close_period(conn)

    with pytest.raises(ValueError) as exc:
        approve_appeal(conn, T, appeal_id)
    assert 'APPEAL_PERIOD_CLOSED' in str(exc.value)
    assert _status(conn, appeal_id) == STATUS_SUBMITTED
    assert recalc_calls == []


# ---------------------------------------------------------------------------
# reject / cancel
# ---------------------------------------------------------------------------

def test_reject_ok_and_idempotent(conn):
    appeal_id = _make_appeal(conn, status=STATUS_SUBMITTED)

    r = reject_appeal(conn, T, appeal_id, approver_id=9, comment='证据不足')
    again = reject_appeal(conn, T, appeal_id, approver_id=9)

    assert r['new_status'] == STATUS_REJECTED
    assert again['already_applied'] is True
    assert _status(conn, appeal_id) == STATUS_REJECTED


def test_reject_rejects_non_submitted(conn):
    appeal_id = _make_appeal(conn, status=STATUS_DRAFT)

    with pytest.raises(ValueError) as exc:
        reject_appeal(conn, T, appeal_id)
    assert 'APPEAL_STATE_INVALID' in str(exc.value)


def test_cancel_ok_and_idempotent(conn):
    appeal_id = _make_appeal(conn, status=STATUS_SUBMITTED)

    r = cancel_appeal(conn, T, appeal_id)
    again = cancel_appeal(conn, T, appeal_id)

    assert r['new_status'] == STATUS_CANCELLED
    assert again['already_applied'] is True
    assert _status(conn, appeal_id) == STATUS_CANCELLED


def test_cancel_forbidden_after_approved(conn):
    appeal_id = _make_appeal(conn, status=STATUS_APPROVED)

    with pytest.raises(ValueError) as exc:
        cancel_appeal(conn, T, appeal_id)
    assert 'APPEAL_CANCEL_FORBIDDEN' in str(exc.value)
    assert _status(conn, appeal_id) == STATUS_APPROVED


def test_cancel_rejects_draft(conn):
    appeal_id = _make_appeal(conn, status=STATUS_DRAFT)

    with pytest.raises(ValueError) as exc:
        cancel_appeal(conn, T, appeal_id)
    assert 'APPEAL_STATE_INVALID' in str(exc.value)