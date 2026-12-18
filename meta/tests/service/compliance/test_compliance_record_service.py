# ALLOW_RAW_SQL: 构造合规事实最小表，验证评估 / 派生状态 / 写入
# -*- coding: utf-8 -*-
"""HCM 合规子域（M3-3a）单元测试：事实记录 + 准入评估。

依据: docs/specs/spec-hcm-compliance-subdomain-2026-12-09.md
      §4 评估语义 / §5 派生状态 / §8 测试 1-12、17、18

口径:
  · 合规是事实记录；expired 只由 effective_status 读时派生，不落库。
  · evaluate_compliance 是准入阻断唯一入口，staffing_gate 只做合并。
  · reasons 只含结论码与最小上下文，不泄露报告 / 限制说明。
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

from meta.core.contracts.hcm_downstream import (
    PAYROLL_EVENTS,
    PERMISSION_EVENTS,
    SCHEDULING_EVENTS,
    staffing_gate,
    validate_event_payload,
)
from meta.core.event_names import (
    COMPLIANCE_BACKGROUND_CHECK_COMPLETED,
    COMPLIANCE_HEALTH_EXAM_COMPLETED,
    COMPLIANCE_PERMIT_EXPIRED,
    COMPLIANCE_PERMIT_ISSUED,
    COMPLIANCE_PERMIT_REVOKED,
)
from meta.core.event_outbox import OUTBOX_DDL
from meta.services import compliance_record_service as compliance

_COMPLIANCE_SCHEMA = """
CREATE TABLE compliance_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    compliance_type TEXT NOT NULL,
    default_validity_months INTEGER,
    is_evidence_required INTEGER DEFAULT 0,
    is_legally_required INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE compliance_requirements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    compliance_code TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id INTEGER NOT NULL,
    is_mandatory INTEGER DEFAULT 1,
    is_restriction_allowed INTEGER DEFAULT 0,
    is_conditional_allowed INTEGER DEFAULT 1,
    is_valid_required INTEGER DEFAULT 1,
    effective_start_date TEXT NOT NULL,
    effective_end_date TEXT,
    effective_sequence INTEGER DEFAULT 1,
    reason_code TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE background_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    compliance_code TEXT NOT NULL,
    provider TEXT,
    status TEXT DEFAULT 'requested',
    result TEXT,
    conditions TEXT,
    requested_at TEXT,
    completed_at TEXT,
    valid_until TEXT,
    document_id INTEGER,
    process_instance_id INTEGER,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE occupational_health_exams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    exam_type TEXT NOT NULL,
    exam_date TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    fitness TEXT NOT NULL,
    restriction_note TEXT,
    institution TEXT,
    is_occupational_disease INTEGER DEFAULT 0,
    document_id INTEGER,
    process_instance_id INTEGER,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE occupational_health_exam_factors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    factor_code TEXT NOT NULL,
    result TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE safety_permits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    compliance_code TEXT NOT NULL,
    permit_no TEXT,
    scope_type TEXT NOT NULL,
    scope_id INTEGER NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    revoked_at TEXT,
    revoked_reason TEXT,
    suspended_at TEXT,
    resumed_at TEXT,
    document_id INTEGER,
    process_instance_id INTEGER,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE org_hierarchy (
    ancestor_id INTEGER NOT NULL,
    descendant_id INTEGER NOT NULL,
    effective_start_date TEXT NOT NULL,
    effective_end_date TEXT
);
"""

_QUALIFICATION_SCHEMA = """
CREATE TABLE qualification_defs (
    code TEXT PRIMARY KEY,
    name TEXT,
    is_legally_required INTEGER DEFAULT 0,
    level_model TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE qualification_requirements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qualification_code TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id INTEGER NOT NULL,
    is_mandatory INTEGER DEFAULT 1,
    min_level INTEGER,
    is_require_valid INTEGER DEFAULT 1,
    effective_start_date TEXT NOT NULL,
    effective_end_date TEXT
);
CREATE TABLE qualification_holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    qualification_code TEXT NOT NULL,
    status TEXT DEFAULT 'valid',
    expiry_date TEXT,
    level TEXT,
    verification_status TEXT DEFAULT 'not_verified',
    issue_date TEXT
);
"""

_PERSON = 7
_SCOPE = ('position', 5)
_AS_OF = '2026-12-01'


def _conn(*schemas):
    conn = _p2_mem_conn()
    for schema in schemas:
        conn.executescript(schema)
    return conn


def _conn_with_outbox():
    conn = _conn(_COMPLIANCE_SCHEMA)
    conn.executescript(OUTBOX_DDL)
    return conn


def _outbox_rows(conn):
    cursor = conn.execute(
        'SELECT event_name, source_app, entity, entity_id, payload '
        'FROM event_outbox ORDER BY id')
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _seed_def(conn, code='BG_BASIC', compliance_type='background'):
    conn.execute(
        'INSERT INTO compliance_defs (code, name, compliance_type) '
        'VALUES (?, ?, ?)', (code, code, compliance_type))


def _seed_requirement(conn, code='BG_BASIC', scope_type='position',
                      scope_id=5, start='2024-01-01', end=None, **overrides):
    values = {
        'is_mandatory': 1,
        'is_restriction_allowed': 0,
        'is_conditional_allowed': 1,
        'is_valid_required': 1,
    }
    values.update(overrides)
    conn.execute(
        'INSERT INTO compliance_requirements (compliance_code, scope_type, '
        'scope_id, is_mandatory, is_restriction_allowed, '
        'is_conditional_allowed, is_valid_required, effective_start_date, '
        'effective_end_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (code, scope_type, scope_id, values['is_mandatory'],
         values['is_restriction_allowed'], values['is_conditional_allowed'],
         values['is_valid_required'], start, end))


def _seed_background(conn, *, result='pass', completed_at='2026-06-01',
                     valid_until=None, status='completed', code='BG_BASIC',
                     holder=_PERSON):
    conn.execute(
        'INSERT INTO background_checks (holder_party_id, compliance_code, '
        'status, result, completed_at, valid_until) VALUES (?, ?, ?, ?, ?, ?)',
        (holder, code, status, result, completed_at, valid_until))


def _seed_exam(conn, *, fitness='fit', exam_date='2026-01-01',
               valid_until='2027-01-01', factors=None, holder=_PERSON,
               is_occupational_disease=0):
    cursor = conn.execute(
        'INSERT INTO occupational_health_exams (holder_party_id, exam_type, '
        'exam_date, valid_until, fitness, is_occupational_disease) '
        "VALUES (?, 'periodic', ?, ?, ?, ?)",
        (holder, exam_date, valid_until, fitness, is_occupational_disease))
    for factor_code, result in (factors or []):
        conn.execute(
            'INSERT INTO occupational_health_exam_factors (exam_id, '
            'factor_code, result) VALUES (?, ?, ?)',
            (cursor.lastrowid, factor_code, result))
    return cursor.lastrowid


def _seed_permit(conn, *, scope_type='site', scope_id=99,
                 valid_from='2026-01-01', valid_to='2027-01-01',
                 revoked_at=None, suspended_at=None, resumed_at=None,
                 code='HOT_WORK', holder=_PERSON):
    cursor = conn.execute(
        'INSERT INTO safety_permits (holder_party_id, compliance_code, '
        'scope_type, scope_id, valid_from, valid_to, revoked_at, '
        'suspended_at, resumed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (holder, code, scope_type, scope_id, valid_from, valid_to,
         revoked_at, suspended_at, resumed_at))
    return cursor.lastrowid


def _evaluate(conn, as_of=_AS_OF, scope_type=None, scope_id=None):
    scope_type = scope_type or _SCOPE[0]
    scope_id = _SCOPE[1] if scope_id is None else scope_id
    return compliance.evaluate_compliance(conn, _PERSON, scope_type, scope_id,
                                          as_of)


def _codes(result):
    return [item['code'] for item in result['reasons']]


# ── 1-2 无要求 / 表缺失 ────────────────────────────────────────────────────

def test_no_requirements_allows():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        assert _evaluate(conn) == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


def test_missing_tables_degrade_to_allow():
    conn = _p2_mem_conn()
    try:
        assert _evaluate(conn) == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


# ── 3-9 背景调查 ───────────────────────────────────────────────────────────

def test_background_missing_blocks_and_hides_private_fields():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        result = _evaluate(conn)
        assert result['allowed'] is False
        assert _codes(result) == ['BACKGROUND_CHECK_MISSING']
        reason = result['reasons'][0]
        assert reason['domain'] == 'compliance'
        assert reason['compliance_code'] == 'BG_BASIC'
        assert reason['requirement_type'] == 'background'
        assert reason['blocking'] is True
        assert set(reason) == {'code', 'domain', 'compliance_code',
                               'requirement_type', 'message', 'blocking',
                               'mandatory'}
        assert 'document_id' not in str(reason)
        assert 'restriction_note' not in str(reason)
    finally:
        conn.close()


def test_background_failed_blocks():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        _seed_background(conn, result='fail')
        result = _evaluate(conn)
        assert result['allowed'] is False
        assert _codes(result) == ['BACKGROUND_CHECK_FAILED']
    finally:
        conn.close()


def test_background_conditional_respects_requirement():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn, is_conditional_allowed=1)
        _seed_background(conn, result='conditional')
        allowed = _evaluate(conn)
        assert allowed['allowed'] is True
        assert _codes(allowed) == ['BACKGROUND_CHECK_CONDITIONAL']
        assert allowed['reasons'][0]['blocking'] is False

        conn.execute('UPDATE compliance_requirements '
                     'SET is_conditional_allowed = 0')
        blocked = _evaluate(conn)
        assert blocked['allowed'] is False
        assert blocked['reasons'][0]['blocking'] is True
    finally:
        conn.close()


def test_background_expired_respects_valid_required():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn, is_valid_required=1)
        _seed_background(conn, valid_until='2025-12-31')
        blocked = _evaluate(conn)
        assert blocked['allowed'] is False
        assert _codes(blocked) == ['BACKGROUND_CHECK_EXPIRED']

        conn.execute('UPDATE compliance_requirements SET is_valid_required = 0')
        allowed = _evaluate(conn)
        assert allowed['allowed'] is True
        assert allowed['reasons'][0]['blocking'] is False
    finally:
        conn.close()


def test_background_passed_allows():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        _seed_background(conn, result='pass')
        assert _evaluate(conn) == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


def test_non_mandatory_missing_does_not_block():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn, is_mandatory=0)
        result = _evaluate(conn)
        assert result['allowed'] is True
        assert _codes(result) == ['BACKGROUND_CHECK_MISSING']
        assert result['reasons'][0]['blocking'] is False
        assert result['reasons'][0]['mandatory'] is False
    finally:
        conn.close()


# ── 10-13 职业健康检查 ─────────────────────────────────────────────────────

def _health_setup(conn, **requirement):
    _seed_def(conn, 'NOISE', 'health_factor')
    _seed_requirement(conn, 'NOISE', **requirement)


def test_health_unfit_blocks():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _health_setup(conn)
        _seed_exam(conn, fitness='unfit', factors=[('NOISE', None)])
        result = _evaluate(conn)
        assert result['allowed'] is False
        assert _codes(result) == ['HEALTH_UNFIT']
    finally:
        conn.close()


def test_health_restricted_respects_allow_restriction():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _health_setup(conn, is_restriction_allowed=0)
        _seed_exam(conn, fitness='fit_with_restriction',
                   factors=[('NOISE', None)])
        blocked = _evaluate(conn)
        assert blocked['allowed'] is False
        assert _codes(blocked) == ['HEALTH_RESTRICTED']

        conn.execute('UPDATE compliance_requirements '
                     'SET is_restriction_allowed = 1')
        allowed = _evaluate(conn)
        assert allowed['allowed'] is True
        assert allowed['reasons'][0]['blocking'] is False
    finally:
        conn.close()


def test_health_missing_factor_reports_missing():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _health_setup(conn)
        _seed_exam(conn, fitness='fit', factors=[('DUST', None)])
        result = _evaluate(conn)
        assert result['allowed'] is False
        assert _codes(result) == ['HEALTH_EXAM_MISSING']
    finally:
        conn.close()


def test_health_expired_reports_expired():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _health_setup(conn)
        _seed_exam(conn, exam_date='2024-01-01', valid_until='2025-01-01',
                   factors=[('NOISE', None)])
        result = _evaluate(conn)
        assert result['allowed'] is False
        assert _codes(result) == ['HEALTH_EXPIRED']
    finally:
        conn.close()


# ── 14-16 安全作业许可 ─────────────────────────────────────────────────────

def _permit_setup(conn, **requirement):
    _seed_def(conn, 'HOT_WORK', 'permit')
    _seed_requirement(conn, 'HOT_WORK', scope_type='site', scope_id=99,
                      **requirement)


def test_permit_missing_blocks():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _permit_setup(conn)
        result = _evaluate(conn, scope_type='site', scope_id=99)
        assert result['allowed'] is False
        assert _codes(result) == ['SAFETY_PERMIT_MISSING']
    finally:
        conn.close()


def test_permit_active_allows_only_matching_scope():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _permit_setup(conn)
        _seed_permit(conn, scope_type='site', scope_id=88)
        assert _codes(_evaluate(conn, scope_type='site', scope_id=99)) == \
            ['SAFETY_PERMIT_MISSING']

        _seed_permit(conn, scope_type='site', scope_id=99)
        result = _evaluate(conn, scope_type='site', scope_id=99)
        assert result == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


def test_permit_expired_revoked_suspended():
    cases = [
        ({'valid_from': '2024-01-01', 'valid_to': '2025-01-01'},
         'SAFETY_PERMIT_EXPIRED'),
        ({'revoked_at': '2026-06-01'}, 'SAFETY_PERMIT_REVOKED'),
        ({'suspended_at': '2026-06-01'}, 'SAFETY_PERMIT_SUSPENDED'),
        ({'suspended_at': '2026-06-01', 'resumed_at': '2026-07-01'}, None),
    ]
    for overrides, expected in cases:
        conn = _conn(_COMPLIANCE_SCHEMA)
        try:
            _permit_setup(conn)
            _seed_permit(conn, scope_type='site', scope_id=99, **overrides)
            result = _evaluate(conn, scope_type='site', scope_id=99)
            if expected is None:
                assert result['allowed'] is True, overrides
            else:
                assert _codes(result) == [expected], overrides
                assert result['allowed'] is False
        finally:
            conn.close()


def test_org_unit_permit_covers_descendant_via_hierarchy():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn, 'WORK_AT_HEIGHT', 'permit')
        _seed_requirement(conn, 'WORK_AT_HEIGHT', scope_type='org_unit',
                          scope_id=110)
        _seed_permit(conn, code='WORK_AT_HEIGHT', scope_type='org_unit',
                     scope_id=100)
        assert _codes(_evaluate(conn, scope_type='org_unit',
                                scope_id=110)) == ['SAFETY_PERMIT_MISSING']

        conn.execute(
            "INSERT INTO org_hierarchy (ancestor_id, descendant_id, "
            "effective_start_date) VALUES (100, 110, '2024-01-01')")
        assert _evaluate(conn, scope_type='org_unit',
                         scope_id=110) == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


# ── 18 派生状态不落库 ─────────────────────────────────────────────────────

def test_effective_status_derives_expired_without_writing():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_background(conn, result='pass', valid_until='2025-12-31')
        record = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM background_checks', [],
            'background_checks')
        assert compliance.effective_status(
            'background', record, '2025-12-01') == 'completed'
        assert compliance.effective_status(
            'background', record, '2026-06-01') == 'expired'
        assert record['status'] == 'completed'
    finally:
        conn.close()


def test_effective_status_for_permit_and_health():
    record = {'valid_from': '2026-01-01', 'valid_to': '2027-01-01'}
    assert compliance.effective_status('permit', record, '2025-12-01') == \
        'planned'
    assert compliance.effective_status('permit', record, '2026-06-01') == \
        'active'
    assert compliance.effective_status('permit', record, '2027-01-01') == \
        'expired'
    assert compliance.effective_status(
        'health', {'exam_date': '2026-01-01', 'valid_until': '2026-12-31'},
        '2025-12-01') == 'planned'
    assert compliance.effective_status(
        'health', {'exam_date': '2026-01-01', 'valid_until': '2026-12-31'},
        '2027-01-01') == 'expired'


# ── 17 闸门合并 ───────────────────────────────────────────────────────────

def test_staffing_gate_merges_compliance_reasons():
    conn = _conn(_QUALIFICATION_SCHEMA, _COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        result = staffing_gate(conn, _PERSON, _SCOPE[0], _SCOPE[1], _AS_OF)
        assert result['allowed'] is False
        assert [item['domain'] for item in result['reasons']] == ['compliance']
        assert result['reasons'][0]['code'] == 'BACKGROUND_CHECK_MISSING'

        _seed_background(conn, result='pass')
        allowed = staffing_gate(conn, _PERSON, _SCOPE[0], _SCOPE[1], _AS_OF)
        assert allowed == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


# ── 写入函数（不 commit） ───────────────────────────────────────────────────

def test_request_and_complete_background_check_roundtrip():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        check_id = compliance.request_background_check(
            conn, _PERSON, 'BG_BASIC', provider='vendor-a',
            requested_at=_AS_OF)
        row = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM background_checks WHERE id = ?', [check_id],
            'background_checks')
        assert row['status'] == 'requested'
        assert row['result'] is None

        compliance.complete_background_check(
            conn, check_id, 'pass', completed_at='2026-06-01',
            valid_until='2027-06-01', document_id=9001)
        row = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM background_checks WHERE id = ?', [check_id],
            'background_checks')
        assert row['status'] == 'completed'
        assert row['result'] == 'pass'
        assert row['document_id'] == 9001

        _seed_requirement(conn)
        assert _evaluate(conn) == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


def test_request_background_check_rejects_wrong_def_type():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn, 'HOT_WORK', 'permit')
        with pytest.raises(compliance.ComplianceRecordError) as exc:
            compliance.request_background_check(conn, _PERSON, 'HOT_WORK')
        assert exc.value.code == 'compliance_def_type_mismatch'
    finally:
        conn.close()


def test_record_health_exam_writes_header_and_factors():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn, 'NOISE', 'health_factor')
        result = compliance.record_health_exam(
            conn, _PERSON, 'periodic', '2026-01-01', '2027-01-01', 'fit',
            factors=[{'factor_code': 'NOISE'}], institution='hospital-a')
        assert result['exam_id'] and len(result['factor_ids']) == 1
        head = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM occupational_health_exams WHERE id = ?',
            [result['exam_id']], 'occupational_health_exams')
        assert head['fitness'] == 'fit'
        assert head['institution'] == 'hospital-a'

        with pytest.raises(compliance.ComplianceRecordError) as exc:
            compliance.record_health_exam(
                conn, _PERSON, 'periodic', '2026-01-01', '2027-01-01', 'fit',
                is_occupational_disease=True)
        assert exc.value.code == 'compliance_health_disease_requires_restriction'
    finally:
        conn.close()


def test_issue_suspend_resume_revoke_permit():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn, 'HOT_WORK', 'permit')
        permit_id = compliance.issue_safety_permit(
            conn, _PERSON, 'HOT_WORK', 'site', 99, '2026-01-01', '2027-01-01')
        record = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM safety_permits WHERE id = ?', [permit_id],
            'safety_permits')
        assert record['scope_type'] == 'site'

        compliance.suspend_safety_permit(conn, permit_id, '2026-03-01')
        record = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM safety_permits WHERE id = ?', [permit_id],
            'safety_permits')
        assert record['suspended_at'] == '2026-03-01'

        compliance.resume_safety_permit(conn, permit_id, '2026-04-01')
        record = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM safety_permits WHERE id = ?', [permit_id],
            'safety_permits')
        assert record['resumed_at'] == '2026-04-01'

        compliance.revoke_safety_permit(conn, permit_id, '2026-05-01', 'audit')
        record = compliance._tenant_scoped_one(
            conn, 'SELECT * FROM safety_permits WHERE id = ?', [permit_id],
            'safety_permits')
        assert record['revoked_at'] == '2026-05-01'
        assert record['revoked_reason'] == 'audit'

        with pytest.raises(compliance.ComplianceRecordError) as exc:
            compliance.issue_safety_permit(
                conn, _PERSON, 'HOT_WORK', 'site', 99, '2027-01-01',
                '2026-01-01')
        assert exc.value.code == 'compliance_permit_date_invalid'
    finally:
        conn.close()


# ── 13 as_of 历史回放 ──────────────────────────────────────────────────────

def test_background_as_of_replay_ignores_later_records():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        _seed_background(conn, result='pass', completed_at='2026-12-05',
                         valid_until='2027-12-05')

        before = _evaluate(conn, as_of='2026-12-01')
        assert before['allowed'] is False
        assert _codes(before) == ['BACKGROUND_CHECK_MISSING']

        after = _evaluate(conn, as_of='2026-12-05')
        assert after == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


# ── 14 外部人员与内部员工同表 ──────────────────────────────────────────────

def test_external_party_uses_same_fact_tables():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        _seed_background(conn, result='pass', holder=9001)

        internal = _evaluate(conn)
        assert _codes(internal) == ['BACKGROUND_CHECK_MISSING']

        external = compliance.evaluate_compliance(
            conn, 9001, _SCOPE[0], _SCOPE[1], _AS_OF)
        assert external == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


# ── 16 状态变更写 outbox 事件 ──────────────────────────────────────────────

def test_compliance_events_subscribed_only_by_scheduling():
    events = {
        COMPLIANCE_BACKGROUND_CHECK_COMPLETED,
        COMPLIANCE_HEALTH_EXAM_COMPLETED,
        COMPLIANCE_PERMIT_ISSUED,
        COMPLIANCE_PERMIT_REVOKED,
        COMPLIANCE_PERMIT_EXPIRED,
    }
    assert events <= set(SCHEDULING_EVENTS)
    assert not events & set(PAYROLL_EVENTS)
    assert not events & set(PERMISSION_EVENTS)


def test_complete_background_check_emits_outbox_event():
    conn = _conn_with_outbox()
    try:
        _seed_def(conn)
        check_id = compliance.request_background_check(
            conn, _PERSON, 'BG_BASIC', requested_at=_AS_OF)
        compliance.complete_background_check(
            conn, check_id, 'pass', completed_at='2026-06-01',
            valid_until='2027-06-01')

        rows = _outbox_rows(conn)
        assert len(rows) == 1
        row = rows[0]
        assert row['event_name'] == COMPLIANCE_BACKGROUND_CHECK_COMPLETED
        assert row['source_app'] == 'platform'
        assert row['entity'] == 'background_check'
        assert row['entity_id'] == check_id
        payload = json.loads(row['payload'])
        assert validate_event_payload(row['event_name'], payload) is True
        assert payload['person_id'] == _PERSON
        assert payload['check_id'] == check_id
        assert payload['result'] == 'pass'
        assert payload['completed_at'] == '2026-06-01'
        assert payload['valid_until'] == '2027-06-01'
    finally:
        conn.close()


def test_record_health_exam_emits_outbox_event():
    conn = _conn_with_outbox()
    try:
        _seed_def(conn, 'NOISE', 'health_factor')
        result = compliance.record_health_exam(
            conn, _PERSON, 'periodic', '2026-01-01', '2027-01-01', 'fit',
            factors=[{'factor_code': 'NOISE'}])

        rows = _outbox_rows(conn)
        assert len(rows) == 1
        assert rows[0]['event_name'] == COMPLIANCE_HEALTH_EXAM_COMPLETED
        payload = json.loads(rows[0]['payload'])
        assert validate_event_payload(rows[0]['event_name'], payload) is True
        assert payload['exam_id'] == result['exam_id']
        assert payload['exam_type'] == 'periodic'
        assert payload['fitness'] == 'fit'
        assert payload['valid_until'] == '2027-01-01'
    finally:
        conn.close()


def test_issue_and_revoke_permit_emit_outbox_events():
    conn = _conn_with_outbox()
    try:
        _seed_def(conn, 'HOT_WORK', 'permit')
        permit_id = compliance.issue_safety_permit(
            conn, _PERSON, 'HOT_WORK', 'site', 99, '2026-01-01', '2027-01-01')
        compliance.revoke_safety_permit(conn, permit_id, '2026-05-01', 'audit')

        rows = _outbox_rows(conn)
        assert [row['event_name'] for row in rows] == [
            COMPLIANCE_PERMIT_ISSUED, COMPLIANCE_PERMIT_REVOKED]
        for row in rows:
            assert row['entity'] == 'safety_permit'
            assert row['entity_id'] == permit_id
            assert validate_event_payload(
                row['event_name'], json.loads(row['payload'])) is True

        issued = json.loads(rows[0]['payload'])
        assert issued['scope_type'] == 'site'
        assert issued['scope_id'] == 99
        assert issued['valid_to'] == '2027-01-01'
        revoked = json.loads(rows[1]['payload'])
        assert revoked['revoked_at'] == '2026-05-01'
        assert revoked['reason_code'] == 'audit'
    finally:
        conn.close()


# ── 报告文件走 person_documents（事实表只存 document_id） ─────────────────

def test_report_stored_via_person_document_reference():
    conn = _conn(_COMPLIANCE_SCHEMA)
    conn.executescript(
        'CREATE TABLE person_documents ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER, '
        'document_ref TEXT, document_no TEXT);')
    try:
        conn.execute(
            'INSERT INTO person_documents (id, person_id, document_ref) '
            "VALUES (9001, ?, 'doc://bg/9001')", (_PERSON,))
        _seed_def(conn)
        check_id = compliance.request_background_check(
            conn, _PERSON, 'BG_BASIC', requested_at=_AS_OF)
        compliance.complete_background_check(
            conn, check_id, 'pass', completed_at='2026-06-01',
            document_id=9001)

        link = conn.execute(
            'SELECT b.document_id, d.document_ref FROM background_checks b '
            'JOIN person_documents d ON d.id = b.document_id '
            'WHERE b.id = ?', [check_id]).fetchone()
        assert link == (9001, 'doc://bg/9001')

        columns = [row[1] for row in
                   conn.execute('PRAGMA table_info(background_checks)')]
        assert 'report_ref' not in columns
        assert 'evidence_ref' not in columns
    finally:
        conn.close()


# ── 到期扫描（只读，90 天预警 / 30 天催办） ───────────────────────────────

def test_scan_expiring_returns_three_domains_and_is_read_only():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_background(conn, result='pass', completed_at='2025-06-01',
                         valid_until='2026-12-20')
        _seed_exam(conn, exam_date='2025-06-01', valid_until='2026-12-15')
        _seed_permit(conn, valid_from='2026-01-01', valid_to='2026-12-10')
        _seed_permit(conn, valid_from='2026-01-01', valid_to='2026-12-05',
                     revoked_at='2026-06-01')

        snapshot = conn.execute(
            'SELECT COUNT(*) FROM background_checks').fetchone()[0]
        result = compliance.scan_expiring(conn, as_of=_AS_OF, within_days=30)

        assert result['as_of'] == _AS_OF
        assert result['within_days'] == 30
        assert len(result['background_checks']) == 1
        assert result['background_checks'][0]['days_left'] == 19
        assert result['background_checks'][0]['stage'] == 'due'
        assert 'document_id' not in result['background_checks'][0]
        assert result['occupational_health_exams'][0]['days_left'] == 14
        assert len(result['safety_permits']) == 1
        assert result['safety_permits'][0]['days_left'] == 9
        assert conn.execute(
            'SELECT COUNT(*) FROM background_checks').fetchone()[0] == snapshot
    finally:
        conn.close()


def test_scan_expiring_warning_window_beyond_thirty_days():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_background(conn, result='pass', completed_at='2025-06-01',
                         valid_until='2027-01-20')
        assert compliance.scan_expiring(
            conn, as_of=_AS_OF, within_days=30)['background_checks'] == []

        item = compliance.scan_expiring(
            conn, as_of=_AS_OF, within_days=90)['background_checks'][0]
        assert item['days_left'] == 50
        assert item['stage'] == 'warning'
    finally:
        conn.close()


# ── M3-3c 外部人员覆盖与合规总览 ──────────────────────────────────────────

def test_external_worker_uses_same_evaluation():
    conn = _conn(_COMPLIANCE_SCHEMA)
    conn.executescript(
        'CREATE TABLE external_workers (id INTEGER PRIMARY KEY, '
        'person_id INTEGER, external_worker_no TEXT);')
    try:
        _seed_def(conn)
        _seed_requirement(conn)
        _seed_background(conn, result='pass', holder=9001)
        conn.execute(
            "INSERT INTO external_workers (id, person_id, external_worker_no) "
            "VALUES (501, 9001, 'EW-501')")

        allowed = compliance.evaluate_external_worker_compliance(
            conn, 501, _SCOPE[0], _SCOPE[1], _AS_OF)
        assert allowed == {'allowed': True, 'reasons': []}

        with pytest.raises(compliance.ComplianceRecordError) as exc:
            compliance.evaluate_external_worker_compliance(
                conn, 999, _SCOPE[0], _SCOPE[1], _AS_OF)
        assert exc.value.code == 'compliance_external_worker_not_found'
    finally:
        conn.close()


def test_compliance_overview_derives_status_and_hides_private_fields():
    conn = _conn(_COMPLIANCE_SCHEMA)
    try:
        _seed_background(conn, result='pass', completed_at='2025-06-01',
                         valid_until='2026-06-01')
        _seed_exam(conn, fitness='fit_with_restriction',
                   exam_date='2025-01-01', valid_until='2027-01-01')
        _seed_permit(conn, valid_from='2026-01-01', valid_to='2027-01-01')

        overview = compliance.compliance_overview(
            conn, _PERSON, as_of=_AS_OF)

        assert overview['person_id'] == _PERSON
        assert overview['as_of'] == _AS_OF
        assert overview['background_checks'][0]['status'] == 'expired'
        assert overview['occupational_health_exams'][0]['status'] == 'valid'
        assert overview['occupational_health_exams'][0]['fitness'] == \
            'fit_with_restriction'
        assert overview['safety_permits'][0]['status'] == 'active'
        assert 'document_id' not in overview['background_checks'][0]
        assert 'restriction_note' not in \
            overview['occupational_health_exams'][0]
    finally:
        conn.close()