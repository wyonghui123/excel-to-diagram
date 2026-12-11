# -*- coding: utf-8 -*-
"""[S6] 考勤审批重算失败可见 + 审批留痕（P1-1/P1-2）。

规格: docs/specs/spec-reversal-exception-hardening-2026-12-11.md §P1-1 / §P1-2
范围:
  · 重算失败 → 按单据入队 1 条 ATTENDANCE_RECALC_FAILED（不阻断审批推进）；
  · 不同单据同一失败不合并（doc_type/doc_id 去重维度）；
  · 审批成功写 audit_logs（申诉与补签两个入口）。
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

T = 1
E = 100
E2 = 200
GROUP = 1
RULE = 1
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
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    approver_id INTEGER,
    decided_at DATETIME,
    decision_note VARCHAR(500),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE attendance_makeup_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    group_id INTEGER,
    work_date DATE NOT NULL,
    punch_type VARCHAR(16) NOT NULL,
    requested_punch_time DATETIME NOT NULL,
    duration_minutes INTEGER NOT NULL DEFAULT 0,
    reason VARCHAR(500),
    evidence_document_id INTEGER,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    approver_id INTEGER,
    decided_at DATETIME,
    decision_note VARCHAR(500),
    punch_record_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE attendance_punch_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    punch_time DATETIME NOT NULL,
    punch_type VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
    method VARCHAR(16) NOT NULL DEFAULT 'MANUAL',
    group_id INTEGER,
    location_lat DECIMAL(9, 6),
    location_lng DECIMAL(9, 6),
    wifi_bssid VARCHAR(64),
    device_id VARCHAR(64),
    device_fingerprint VARCHAR(128),
    ip_address VARCHAR(64),
    is_mock_location BOOLEAN NOT NULL DEFAULT 0,
    source VARCHAR(16) NOT NULL DEFAULT 'API',
    external_id VARCHAR(128),
    client_uuid VARCHAR(64),
    is_offline BOOLEAN NOT NULL DEFAULT 0,
    synced_at DATETIME,
    photo_document_id INTEGER,
    consent_id INTEGER,
    raw_payload TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'VALID',
    origin_type VARCHAR(32),
    origin_id INTEGER,
    org_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX uq_attendance_punch_record_source_external
    ON attendance_punch_records (tenant_id, source, external_id);
CREATE UNIQUE INDEX uq_attendance_punch_record_client_uuid
    ON attendance_punch_records (tenant_id, client_uuid);
CREATE UNIQUE INDEX uq_attendance_punch_record_origin
    ON attendance_punch_records (tenant_id, origin_type, origin_id);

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

CREATE TABLE attendance_punch_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    methods TEXT,
    makeup_max_days_after INTEGER NOT NULL DEFAULT 0,
    makeup_max_times_per_month INTEGER NOT NULL DEFAULT 0,
    makeup_max_minutes INTEGER NOT NULL DEFAULT 0,
    makeup_escalate_after INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE attendance_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    planned_start DATETIME,
    planned_end DATETIME,
    break_minutes INTEGER DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'PUBLISHED'
);

CREATE TABLE attendance_period_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    status VARCHAR(16) NOT NULL
);

CREATE TABLE hu_exceptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER,
    hu_id INTEGER,
    hu_txn_id INTEGER,
    error_code VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'high',
    stage VARCHAR(64) NOT NULL,
    payload TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    last_error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    resolved_at DATETIME,
    resolved_by VARCHAR(64),
    doc_type VARCHAR(64),
    doc_id INTEGER
);
"""


@pytest.fixture
def conn():
    from meta.tests.shared.db_schema import create_audit_logs

    c = sqlite3.connect(':memory:')
    c.executescript(_SCHEMA)
    create_audit_logs(c)
    c.execute(
        "INSERT INTO attendance_punch_rules (id, methods, makeup_max_days_after, "
        "makeup_max_times_per_month, makeup_max_minutes, makeup_escalate_after) "
        "VALUES (?, '[\"GPS\",\"WIFI\"]', 7, 3, 0, 0)", (RULE,))
    c.execute("INSERT INTO attendance_groups (id, punch_rule_id) VALUES (?, ?)",
              (GROUP, RULE))
    c.execute(
        "INSERT INTO attendance_group_members (group_id, employee_id, effective_from) "
        "VALUES (?, ?, '2020-01-01 00:00:00')", (GROUP, E))
    c.execute(
        "INSERT INTO attendance_group_members (group_id, employee_id, effective_from) "
        "VALUES (?, ?, '2020-01-01 00:00:00')", (GROUP, E2))
    yield c
    c.close()


from meta.services import attendance_exception_appeal_service as appeal_svc  # noqa: E402
from meta.services import attendance_makeup_service as makeup_svc  # noqa: E402


def _make_appeal(conn, *, employee_id=E, status='SUBMITTED'):
    cur = conn.execute(
        'INSERT INTO attendance_exception_appeals '
        '(tenant_id, employee_id, group_id, work_date, exception_type, status) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (T, employee_id, GROUP, WORK_DATE, 'LATE', status),
    )
    return cur.lastrowid


def _make_makeup(conn, *, employee_id=E, status='SUBMITTED'):
    cur = conn.execute(
        'INSERT INTO attendance_makeup_requests '
        '(tenant_id, employee_id, group_id, work_date, punch_type, '
        ' requested_punch_time, duration_minutes, reason, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (T, employee_id, GROUP, WORK_DATE, 'IN',
         '2026-12-09 09:20:00', 0, '忘记打卡', status),
    )
    return cur.lastrowid


def _fake_recalc(errors):
    def _inner(conn_, tenant_id, employee_ids, date_from, date_to, **kwargs):
        return {'employee_count': len(employee_ids), 'day_count': 1,
                'processed': 0, 'failed': len(errors),
                'skipped': 0, 'results': [], 'errors': list(errors)}

    return _inner


def _queued(conn):
    return conn.execute(
        'SELECT error_code, stage, doc_type, doc_id, severity, status '
        'FROM hu_exceptions ORDER BY id').fetchall()


def _audits(conn):
    return conn.execute(
        'SELECT object_type, object_id, action FROM audit_logs ORDER BY id'
    ).fetchall()


# ---------------------------------------------------------------------------
# P1-1 重算失败入队
# ---------------------------------------------------------------------------

def test_appeal_recalc_failure_enqueues_once(conn, monkeypatch):
    appeal_id = _make_appeal(conn)
    monkeypatch.setattr(appeal_svc, 'recalculate_range', _fake_recalc([
        {'employee_id': E, 'work_date': WORK_DATE, 'error': 'boom'},
    ]))

    result = appeal_svc.approve_appeal(conn, T, appeal_id, approver_id=501)

    assert result['new_status'] == 'APPROVED'
    assert result['recalculated'] is True
    rows = _queued(conn)
    assert len(rows) == 1
    code, stage, doc_type, doc_id, severity, status = rows[0]
    assert (code, stage, doc_type, doc_id) == (
        'ATTENDANCE_RECALC_FAILED', 'attendance_recalc',
        'attendance_exception_appeal', appeal_id)
    assert (severity, status) == ('medium', 'pending')


def test_different_documents_not_merged(conn, monkeypatch):
    first = _make_appeal(conn)
    second = _make_appeal(conn, employee_id=E2)
    monkeypatch.setattr(appeal_svc, 'recalculate_range', _fake_recalc([
        {'employee_id': E, 'work_date': WORK_DATE, 'error': 'boom'},
    ]))

    appeal_svc.approve_appeal(conn, T, first, approver_id=501)
    appeal_svc.approve_appeal(conn, T, second, approver_id=501)

    rows = _queued(conn)
    assert len(rows) == 2
    assert {row[3] for row in rows} == {first, second}


def test_makeup_recalc_failure_enqueues(conn, monkeypatch):
    conn.execute(
        "INSERT INTO attendance_schedules (employee_id, work_date, planned_start, planned_end) "
        "VALUES (?, ?, '2026-12-09 09:00:00', '2026-12-09 18:00:00')", (E, WORK_DATE))
    request_id = _make_makeup(conn)
    monkeypatch.setattr(makeup_svc, 'recalculate_range', _fake_recalc([
        {'employee_id': E, 'work_date': WORK_DATE, 'error': 'boom'},
    ]))

    result = makeup_svc.approve_makeup_request(
        conn, T, request_id, approver_id=501)

    assert result['new_status'] == 'APPROVED'
    rows = _queued(conn)
    assert len(rows) == 1
    assert rows[0][0] == 'ATTENDANCE_RECALC_FAILED'
    assert (rows[0][2], rows[0][3]) == ('attendance_makeup_request', request_id)


# ---------------------------------------------------------------------------
# P1-2 审批留痕
# ---------------------------------------------------------------------------

def test_appeal_approve_writes_audit(conn, monkeypatch):
    appeal_id = _make_appeal(conn)
    monkeypatch.setattr(appeal_svc, 'recalculate_range', _fake_recalc([]))

    appeal_svc.approve_appeal(conn, T, appeal_id, approver_id=501)

    audits = _audits(conn)
    assert audits == [('attendance_exception_appeals', appeal_id, 'approve')]


def test_makeup_approve_writes_audit(conn, monkeypatch):
    conn.execute(
        "INSERT INTO attendance_schedules (employee_id, work_date, planned_start, planned_end) "
        "VALUES (?, ?, '2026-12-09 09:00:00', '2026-12-09 18:00:00')", (E, WORK_DATE))
    request_id = _make_makeup(conn)
    monkeypatch.setattr(makeup_svc, 'recalculate_range', _fake_recalc([]))

    makeup_svc.approve_makeup_request(conn, T, request_id, approver_id=501)

    audits = _audits(conn)
    assert audits == [('attendance_makeup_request', request_id, 'approve')]