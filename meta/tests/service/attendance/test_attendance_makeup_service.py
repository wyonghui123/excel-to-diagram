# -*- coding: utf-8 -*-
"""[S5] HCM 考勤：attendance_makeup_service 单元测试（补签 P3）。

范围:
  · duration_minutes 单点计算（IN / OUT / 无排班 / 非法类型）
  · 可追溯窗口 check_makeup_window
  · 月度限额 evaluate_makeup_quota（次数 / 分钟 / 在途计入 / 升级 / 自身排除）
  · submit（快照 + 窗口 + 限额 fail-fast + 幂等 + 同类型在途去重）
  · approve（落人工打卡 origin_type/origin_id + 回填 + 触发重算 + 幂等）
  · reject / cancel（CAS 与 approved 不可取消）
"""
import os
from datetime import date, datetime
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
RULE = 1
WORK_DATE = '2026-12-09'

_SCHEMA = """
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
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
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
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    c.execute(
        "INSERT INTO attendance_punch_rules (id, methods, makeup_max_days_after, "
        "makeup_max_times_per_month, makeup_max_minutes, makeup_escalate_after) "
        "VALUES (?, '[\"GPS\",\"WIFI\"]', 7, 3, 0, 0)", (RULE,))
    c.execute("INSERT INTO attendance_groups (id, punch_rule_id) VALUES (?, ?)",
              (GROUP, RULE))
    c.execute(
        "INSERT INTO attendance_group_members (group_id, employee_id, effective_from) "
        "VALUES (?, ?, '2020-01-01 00:00:00')", (GROUP, E))
    yield c
    c.close()


from meta.services import attendance_makeup_service as svc  # noqa: E402


def _rule_update(conn, **kwargs):
    sets = ', '.join('%s=?' % key for key in kwargs)
    conn.execute('UPDATE attendance_punch_rules SET %s WHERE id=?' % sets,
                 tuple(kwargs.values()) + (RULE,))


def _make_request(conn, *, work_date=WORK_DATE, punch_type='IN',
                  requested_punch_time='2026-12-09 09:20:00',
                  status='draft', employee_id=E, group_id=None,
                  duration_minutes=0):
    cur = conn.execute(
        'INSERT INTO attendance_makeup_requests '
        '(tenant_id, employee_id, group_id, work_date, punch_type, '
        ' requested_punch_time, duration_minutes, reason, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (T, employee_id, group_id, work_date, punch_type,
         requested_punch_time, duration_minutes, '忘记打卡', status))
    return cur.lastrowid


def _status(conn, request_id):
    return conn.execute(
        'SELECT status FROM attendance_makeup_requests WHERE id=?', (request_id,)
    ).fetchone()[0]


def _punch_rows(conn):
    return conn.execute(
        'SELECT punch_time, punch_type, method, source, group_id, status, '
        '       origin_type, origin_id FROM attendance_punch_records ORDER BY id'
    ).fetchall()


# ---------------------------------------------------------------------------
# duration 单点计算
# ---------------------------------------------------------------------------

def test_duration_in_uses_planned_start(conn):
    conn.execute(
        "INSERT INTO attendance_schedules (employee_id, work_date, planned_start, planned_end) "
        "VALUES (?, ?, '2026-12-09 09:00:00', '2026-12-09 18:00:00')", (E, WORK_DATE))
    assert svc.compute_duration_minutes(
        conn, T, E, WORK_DATE, 'IN', '2026-12-09 09:20:00') == 20


def test_duration_out_uses_planned_end(conn):
    conn.execute(
        "INSERT INTO attendance_schedules (employee_id, work_date, planned_start, planned_end) "
        "VALUES (?, ?, '2026-12-09 09:00:00', '2026-12-09 18:00:00')", (E, WORK_DATE))
    assert svc.compute_duration_minutes(
        conn, T, E, WORK_DATE, 'OUT', '2026-12-09 17:30:00') == 30
    # 早于计划下班 → 偏差为负，按下限 0 记
    assert svc.compute_duration_minutes(
        conn, T, E, WORK_DATE, 'OUT', '2026-12-09 18:30:00') == 0


def test_duration_without_schedule_is_zero(conn):
    assert svc.compute_duration_minutes(
        conn, T, E, WORK_DATE, 'IN', '2026-12-09 09:20:00') == 0


def test_duration_invalid_punch_type(conn):
    with pytest.raises(ValueError) as exc:
        svc.compute_duration_minutes(conn, T, E, WORK_DATE, 'UNKNOWN', '2026-12-09 09:20:00')
    assert 'MAKEUP_PUNCH_TYPE_INVALID' in str(exc.value)


# ---------------------------------------------------------------------------
# 可追溯窗口
# ---------------------------------------------------------------------------

def test_window_within_limit():
    svc.check_makeup_window('2026-12-05', 7, today=date(2026, 12, 11))


def test_window_exceeded():
    with pytest.raises(ValueError) as exc:
        svc.check_makeup_window('2026-12-01', 7, today=date(2026, 12, 11))
    assert 'MAKEUP_WINDOW_EXCEEDED' in str(exc.value)


def test_window_disabled_when_zero():
    svc.check_makeup_window('2020-01-01', 0, today=date(2026, 12, 11))


# ---------------------------------------------------------------------------
# 月度限额
# ---------------------------------------------------------------------------

def test_quota_times_limit_blocks(conn):
    _rule_update(conn, makeup_max_times_per_month=2)
    _make_request(conn, status='submitted')
    _make_request(conn, status='approved')
    quota = svc.evaluate_makeup_quota(conn, T, E, WORK_DATE, 0)
    assert quota['allowed'] is False
    assert quota['escalated'] is False
    assert quota['usage']['count'] == 2
    assert any('TIMES' in r for r in quota['reasons'])


def test_quota_times_limit_escalates(conn):
    _rule_update(conn, makeup_max_times_per_month=1, makeup_escalate_after=1)
    _make_request(conn, status='submitted')
    quota = svc.evaluate_makeup_quota(conn, T, E, WORK_DATE, 0)
    assert quota['allowed'] is True
    assert quota['escalated'] is True


def test_quota_minutes_limit(conn):
    _rule_update(conn, makeup_max_times_per_month=0, makeup_max_minutes=60)
    _make_request(conn, status='approved', duration_minutes=40)
    quota = svc.evaluate_makeup_quota(conn, T, E, WORK_DATE, 30)
    assert quota['allowed'] is False
    assert any('MINUTES' in r for r in quota['reasons'])


def test_quota_ignores_closed_statuses_and_other_months(conn):
    _rule_update(conn, makeup_max_times_per_month=1)
    _make_request(conn, status='rejected')
    _make_request(conn, status='cancelled')
    _make_request(conn, work_date='2026-11-09', status='approved')
    quota = svc.evaluate_makeup_quota(conn, T, E, WORK_DATE, 0)
    assert quota['allowed'] is True
    assert quota['usage']['count'] == 0


def test_quota_excludes_self(conn):
    _rule_update(conn, makeup_max_times_per_month=1)
    request_id = _make_request(conn, status='submitted')
    quota = svc.evaluate_makeup_quota(
        conn, T, E, WORK_DATE, 0, exclude_request_id=request_id)
    assert quota['allowed'] is True


def test_quota_requires_active_rule(conn):
    conn.execute("UPDATE attendance_punch_rules SET status='inactive' WHERE id=?", (RULE,))
    with pytest.raises(ValueError) as exc:
        svc.evaluate_makeup_quota(conn, T, E, WORK_DATE, 0)
    assert 'MAKEUP_RULE_MISSING' in str(exc.value)


# ---------------------------------------------------------------------------
# submit
# ---------------------------------------------------------------------------

def test_submit_snapshots_group_duration_and_status(conn):
    conn.execute(
        "INSERT INTO attendance_schedules (employee_id, work_date, planned_start, planned_end) "
        "VALUES (?, ?, '2026-12-09 09:00:00', '2026-12-09 18:00:00')", (E, WORK_DATE))
    request_id = _make_request(conn)
    result = svc.submit_makeup_request(conn, T, request_id, today=date(2026, 12, 11))
    assert result['already_applied'] is False
    assert result['duration_minutes'] == 20
    row = conn.execute(
        'SELECT status, group_id, duration_minutes FROM attendance_makeup_requests '
        'WHERE id=?', (request_id,)).fetchone()
    assert row == ('submitted', GROUP, 20)


def test_submit_blocks_on_window(conn):
    _rule_update(conn, makeup_max_days_after=3)
    request_id = _make_request(conn)
    with pytest.raises(ValueError) as exc:
        svc.submit_makeup_request(conn, T, request_id, today=date(2026, 12, 20))
    assert 'MAKEUP_WINDOW_EXCEEDED' in str(exc.value)
    assert _status(conn, request_id) == 'draft'


def test_submit_blocks_on_quota(conn):
    _rule_update(conn, makeup_max_times_per_month=1)
    _make_request(conn, status='submitted')
    request_id = _make_request(conn, punch_type='OUT',
                               requested_punch_time='2026-12-09 18:10:00')
    with pytest.raises(ValueError) as exc:
        svc.submit_makeup_request(conn, T, request_id, today=date(2026, 12, 11))
    assert 'MAKEUP_LIMIT_EXCEEDED' in str(exc.value)
    assert _status(conn, request_id) == 'draft'


def test_submit_duplicate_active_request(conn):
    existing = _make_request(conn, status='submitted')
    request_id = _make_request(conn)
    with pytest.raises(ValueError) as exc:
        svc.submit_makeup_request(conn, T, request_id, today=date(2026, 12, 11))
    assert 'MAKEUP_DUPLICATE_REQUEST' in str(exc.value)
    assert existing != request_id


def test_submit_idempotent(conn):
    request_id = _make_request(conn, status='submitted')
    result = svc.submit_makeup_request(conn, T, request_id)
    assert result['already_applied'] is True
    assert result['new_status'] == 'submitted'


# ---------------------------------------------------------------------------
# approve / reject / cancel
# ---------------------------------------------------------------------------

def test_approve_writes_punch_and_recalculates(conn, monkeypatch):
    conn.execute(
        "INSERT INTO attendance_schedules (employee_id, work_date, planned_start, planned_end) "
        "VALUES (?, ?, '2026-12-09 09:00:00', '2026-12-09 18:00:00')", (E, WORK_DATE))
    request_id = _make_request(
        conn, group_id=GROUP, duration_minutes=20, status='submitted')

    calls = []

    def _fake_recalc(conn_, tenant_id, employee_ids, date_from, date_to, **kwargs):
        calls.append((tenant_id, employee_ids, str(date_from), str(date_to)))
        return {'processed': 1, 'failed': 0}

    monkeypatch.setattr(svc, 'recalculate_range', _fake_recalc)

    result = svc.approve_makeup_request(conn, T, request_id, approver_id=501, comment='同意')
    assert result['new_status'] == 'approved'
    assert result['recalculated'] is True
    assert result['punch_record_id']

    rows = _punch_rows(conn)
    assert len(rows) == 1
    punch_time, punch_type, method, source, group_id, status, origin_type, origin_id = rows[0]
    assert punch_time == '2026-12-09 09:20:00'
    assert (punch_type, method, source, group_id, status) == ('IN', 'MANUAL', 'MANUAL', GROUP, 'VALID')
    assert (origin_type, origin_id) == ('MAKEUP_REQUEST', request_id)

    stored = conn.execute(
        'SELECT punch_record_id, approver_id, decided_at FROM attendance_makeup_requests '
        'WHERE id=?', (request_id,)).fetchone()
    assert stored[0] == result['punch_record_id']
    assert stored[1] == 501
    assert stored[2]
    assert calls == [(T, [E], WORK_DATE, WORK_DATE)]


def test_approve_idempotent(conn, monkeypatch):
    request_id = _make_request(conn, group_id=GROUP, status='submitted')
    monkeypatch.setattr(svc, 'recalculate_range',
                        lambda *a, **k: {'processed': 1, 'failed': 0})
    first = svc.approve_makeup_request(conn, T, request_id)
    second = svc.approve_makeup_request(conn, T, request_id)
    assert first['already_applied'] is False
    assert second['already_applied'] is True
    assert second['punch_record_id'] == first['punch_record_id']
    assert len(_punch_rows(conn)) == 1


def test_approve_rechecks_quota(conn, monkeypatch):
    # 本月已有 1 张 approved（限额事后收紧到 1 次），审批复查须拦住第 2 张
    _make_request(conn, work_date='2026-12-08', punch_type='OUT', status='approved')
    _rule_update(conn, makeup_max_times_per_month=1)
    request_id = _make_request(conn, group_id=GROUP, status='submitted')
    monkeypatch.setattr(svc, 'recalculate_range',
                        lambda *a, **k: {'processed': 1, 'failed': 0})
    with pytest.raises(ValueError) as exc:
        svc.approve_makeup_request(conn, T, request_id)
    assert 'MAKEUP_LIMIT_EXCEEDED' in str(exc.value)
    assert _punch_rows(conn) == []


def test_reject_does_not_write_punch(conn):
    request_id = _make_request(conn, status='submitted')
    result = svc.reject_makeup_request(conn, T, request_id, approver_id=501, comment='不可')
    assert result['new_status'] == 'rejected'
    assert _status(conn, request_id) == 'rejected'
    assert _punch_rows(conn) == []


def test_cancel_submitted(conn):
    request_id = _make_request(conn, status='submitted')
    result = svc.cancel_makeup_request(conn, T, request_id)
    assert result['new_status'] == 'cancelled'
    assert _status(conn, request_id) == 'cancelled'


def test_cancel_approved_forbidden(conn):
    request_id = _make_request(conn, status='approved')
    with pytest.raises(ValueError) as exc:
        svc.cancel_makeup_request(conn, T, request_id)
    assert 'MAKEUP_CANCEL_FORBIDDEN' in str(exc.value)


def test_cancel_idempotent(conn):
    request_id = _make_request(conn, status='cancelled')
    result = svc.cancel_makeup_request(conn, T, request_id)
    assert result['already_applied'] is True

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
