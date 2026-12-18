# ALLOW_RAW_SQL: 构造资质 / 技能 / 雇佣任职最小表，验证下游契约
# -*- coding: utf-8 -*-
"""HCM 下游契约（M3-5）单元测试：排班 / 薪酬 / 权限中心。

依据: docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md
      §5 事件契约 / §8 M3-5

口径:
  · 排班: staffing_gate 合并资质与技能，强制技能缺失必须阻断上岗。
  · 薪酬: payroll_snapshot 按 as_of 输出有效雇佣 / 任职只读快照。
  · 权限中心: 订阅事件声明 + payload 最小字段契约。
  · 事件部分用真实 hire / transfer / terminate 流程产出，逐条校验 payload。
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
    EVENT_PAYLOAD_FIELDS,
    PAYROLL_EVENTS,
    PERMISSION_EVENTS,
    SCHEDULING_EVENTS,
    HcmContractError,
    payroll_snapshot,
    staffing_gate,
    validate_event_payload,
)
from meta.core.event_names import (
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
    EMPLOYEE_HIRED,
    EMPLOYEE_TERMINATED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYMENT_ENDED,
    is_known_event,
)
from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm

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

_SKILL_SCHEMA = """
CREATE TABLE skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'trade',
    parent_id INTEGER,
    requires_certification INTEGER NOT NULL DEFAULT 0,
    default_validity_months INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
);
CREATE TABLE person_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    acquired_date TEXT NOT NULL,
    expiry_date TEXT,
    status TEXT NOT NULL DEFAULT 'unverified',
    verification_status TEXT NOT NULL DEFAULT 'not_verified',
    verification_source TEXT,
    verified_at TEXT,
    verified_by INTEGER,
    next_review_date TEXT,
    source TEXT NOT NULL DEFAULT 'self_report',
    evidence_ref TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (holder_party_id, skill_id, acquired_date)
);
CREATE TABLE skill_requirements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id INTEGER NOT NULL,
    min_level INTEGER,
    is_mandatory INTEGER DEFAULT 1,
    is_require_valid INTEGER DEFAULT 1,
    effective_start_date TEXT NOT NULL,
    effective_end_date TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (skill_id, scope_type, scope_id, effective_start_date)
);
"""

_PAYROLL_SCHEMA = """
CREATE TABLE employment (
    id INTEGER PRIMARY KEY,
    person_id INTEGER,
    employee_id INTEGER,
    legal_entity_id INTEGER,
    employment_type TEXT,
    service_start_date TEXT,
    service_end_date TEXT,
    status TEXT
);
CREATE TABLE assignment (
    id INTEGER PRIMARY KEY,
    employment_id INTEGER,
    position_id INTEGER,
    org_unit_id INTEGER,
    assignment_type TEXT,
    is_primary INTEGER,
    fte REAL,
    probation_status TEXT,
    status TEXT,
    effective_start_date TEXT,
    effective_end_date TEXT
);
"""


def _conn_with(*schemas):
    conn = _p2_mem_conn()
    for schema in schemas:
        conn.executescript(schema)
    return conn


def _seed_skill(conn, *, skill_id=1, mandatory=True, min_level=3):
    conn.execute(
        "INSERT INTO skills (id, code, name, category) VALUES (?, 'weld', '焊接', 'trade')",
        (skill_id,))
    conn.execute(
        'INSERT INTO skill_requirements (skill_id, scope_type, scope_id, '
        'min_level, is_mandatory, effective_start_date) VALUES (?, ?, ?, ?, ?, ?)',
        (skill_id, 'position', 5, min_level, 1 if mandatory else 0, '2024-01-01'))


def _seed_person_skill(conn, *, level=4, status='valid', expiry=None,
                       acquired='2024-01-01', holder=7, skill_id=1):
    conn.execute(
        'INSERT INTO person_skills (holder_party_id, skill_id, level, '
        'acquired_date, expiry_date, status) VALUES (?, ?, ?, ?, ?, ?)',
        (holder, skill_id, level, acquired, expiry, status))


# ── 事件契约 ────────────────────────────────────────────────────────────────

def test_contract_events_are_registered():
    for event_name in EVENT_PAYLOAD_FIELDS:
        assert is_known_event(event_name), event_name
    for event_name in (SCHEDULING_EVENTS + PAYROLL_EVENTS + PERMISSION_EVENTS):
        assert is_known_event(event_name), event_name
        assert event_name in EVENT_PAYLOAD_FIELDS


def test_validate_event_payload_accepts_minimal_fields():
    payload = {'person_id': 1001, 'employee_id': 1, 'employment_id': 2,
               'assignment_id': 3, 'legal_entity_id': 1, 'org_unit_id': 10,
               'position_id': None, 'effective_date': '2026-12-01'}
    assert validate_event_payload(EMPLOYEE_HIRED, payload) is True


def test_validate_event_payload_rejects_missing_field():
    with pytest.raises(HcmContractError) as exc:
        validate_event_payload(ASSIGNMENT_CREATED, {'assignment_id': 3})
    assert exc.value.code == 'hcm_event_payload_missing'
    assert 'effective_date' in str(exc.value)


def test_validate_event_payload_rejects_unknown_event():
    with pytest.raises(HcmContractError) as exc:
        validate_event_payload('not.an.event', {})
    assert exc.value.code == 'hcm_event_unknown'


# ── 排班闸门：资质 + 技能 ────────────────────────────────────────────────────

def test_staffing_gate_allows_without_requirements():
    conn = _conn_with(_QUALIFICATION_SCHEMA, _SKILL_SCHEMA)
    try:
        result = staffing_gate(conn, 7, 'position', 5, '2026-12-01')
        assert result == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


def test_staffing_gate_blocks_missing_mandatory_skill():
    conn = _conn_with(_QUALIFICATION_SCHEMA, _SKILL_SCHEMA)
    try:
        _seed_skill(conn, mandatory=True, min_level=3)
        result = staffing_gate(conn, 7, 'position', 5, '2026-12-01')
        assert result['allowed'] is False
        codes = {(item['code'], item['domain']) for item in result['reasons']}
        assert ('skill_missing', 'skill') in codes
    finally:
        conn.close()


def test_staffing_gate_allows_when_mandatory_skill_held():
    conn = _conn_with(_QUALIFICATION_SCHEMA, _SKILL_SCHEMA)
    try:
        _seed_skill(conn, mandatory=True, min_level=3)
        _seed_person_skill(conn, level=4)
        result = staffing_gate(conn, 7, 'position', 5, '2026-12-01')
        assert result['allowed'] is True
        assert result['reasons'] == []
    finally:
        conn.close()


def test_staffing_gate_blocks_insufficient_skill_level():
    conn = _conn_with(_QUALIFICATION_SCHEMA, _SKILL_SCHEMA)
    try:
        _seed_skill(conn, mandatory=True, min_level=4)
        _seed_person_skill(conn, level=2)
        result = staffing_gate(conn, 7, 'position', 5, '2026-12-01')
        assert result['allowed'] is False
        codes = {item['code'] for item in result['reasons']}
        assert 'skill_level_insufficient' in codes
    finally:
        conn.close()


def test_staffing_gate_keeps_qualification_blocking():
    conn = _conn_with(_QUALIFICATION_SCHEMA, _SKILL_SCHEMA)
    try:
        conn.execute(
            'INSERT INTO qualification_requirements (qualification_code, '
            'scope_type, scope_id, is_mandatory, effective_start_date) '
            "VALUES ('FORKLIFT', 'position', 5, 1, '2024-01-01')")
        result = staffing_gate(conn, 7, 'position', 5, '2026-12-01')
        assert result['allowed'] is False
        codes = {(item['code'], item['domain']) for item in result['reasons']}
        assert ('QUALIFICATION_MISSING', 'qualification') in codes
    finally:
        conn.close()


def test_staffing_gate_skips_skill_when_tables_absent():
    conn = _conn_with(_QUALIFICATION_SCHEMA)
    try:
        result = staffing_gate(conn, 7, 'position', 5, '2026-12-01')
        assert result == {'allowed': True, 'reasons': []}
    finally:
        conn.close()


# ── 薪酬只读快照 ────────────────────────────────────────────────────────────

def _payroll_conn():
    conn = _conn_with(_PAYROLL_SCHEMA)
    conn.execute(
        "INSERT INTO employment VALUES (1, 1001, 11, 100, 'full_time', "
        "'2024-01-01', NULL, 'active')")
    conn.execute(
        "INSERT INTO employment VALUES (2, 1002, 12, 200, 'full_time', "
        "'2023-01-01', '2024-06-30', 'ended')")
    conn.execute(
        "INSERT INTO assignment VALUES (1, 1, 100, 10, 'primary', 1, 1.0, "
        "'passed', 'active', '2024-01-01', NULL)")
    conn.execute(
        "INSERT INTO assignment VALUES (2, 1, 101, 11, 'secondary', 0, 0.5, "
        "'none', 'active', '2024-03-01', '2024-12-31')")
    conn.execute(
        "INSERT INTO assignment VALUES (3, 2, 200, 20, 'primary', 1, 1.0, "
        "'none', 'ended', '2023-01-01', '2024-06-30')")
    return conn


def test_payroll_snapshot_filters_by_as_of_window():
    conn = _payroll_conn()
    try:
        snapshot = payroll_snapshot(conn, as_of='2024-08-01')
        assert snapshot['as_of'] == '2024-08-01'
        employments = snapshot['employments']
        assert [row['id'] for row in employments] == [1]
        assert [item['id'] for item in employments[0]['assignments']] == [1, 2]
    finally:
        conn.close()


def test_payroll_snapshot_filters_legal_entity():
    conn = _payroll_conn()
    try:
        snapshot = payroll_snapshot(
            conn, as_of='2024-08-01', legal_entity_id=200)
        assert snapshot['employments'] == []
    finally:
        conn.close()


# ── 真实流程事件 payload 自证 ────────────────────────────────────────────────

def _outbox_payloads(conn):
    rows = conn.execute(
        'SELECT event_name, payload FROM event_outbox ORDER BY id').fetchall()
    return [(name, json.loads(payload)) for name, payload in rows]


def test_f19_resource_assignment_attribution_not_double_written():
    """验收 64 / F19：resource 成本归属与 assignment 人事组织各写各的，双向不回写。"""
    conn = hcm.connect()
    try:
        hcm.create_lifecycle_schema(conn, with_tenant=True)
        hcm.seed_lifecycle_base(conn)
        lifecycle.hire(
            conn, person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-12-01', actor='hr')
        conn.execute(
            'CREATE TABLE resources (id INTEGER PRIMARY KEY, '
            'org_id INTEGER, cost_center_id INTEGER)')
        conn.execute(
            'INSERT INTO resources (id, org_id, cost_center_id) '
            'VALUES (1, 10, 100)')
        assignment_id = conn.execute(
            'SELECT MIN(id) FROM assignment').fetchone()[0]
        org_unit_before = conn.execute(
            'SELECT org_unit_id FROM assignment WHERE id = ?',
            (assignment_id,)).fetchone()[0]

        # 更新 resource 成本中心 → assignment 人事组织不变
        conn.execute(
            'UPDATE resources SET cost_center_id = 101 WHERE id = 1')
        self_org_unit = conn.execute(
            'SELECT org_unit_id FROM assignment WHERE id = ?',
            (assignment_id,)).fetchone()[0]
        assert self_org_unit == org_unit_before

        # 更新 assignment 人事组织 → resource 归属不变
        conn.execute(
            'UPDATE assignment SET org_unit_id = 20 WHERE id = ?',
            (assignment_id,))
        resource = conn.execute(
            'SELECT org_id, cost_center_id FROM resources WHERE id = 1'
        ).fetchone()
        assert resource == (10, 101)
    finally:
        hcm.close(conn)


def test_hire_transfer_terminate_emit_contract_payloads():
    conn = hcm.connect()
    try:
        hcm.create_lifecycle_schema(conn, with_tenant=True)
        hcm.seed_lifecycle_base(conn)
        hcm.add_org_position(conn, org_unit_id=20, position_id=200)

        life = lifecycle.hire(
            conn, person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-12-01', actor='hr')
        lifecycle.transfer(
            conn, person_id=1001, to_org_unit_id=20, to_position_id=200,
            effective_date='2026-12-10', actor='hr')
        lifecycle.terminate(
            conn, person_id=1001, last_working_date='2026-12-20',
            termination_type='resignation', reason_code='personal',
            actor='hr')

        events = _outbox_payloads(conn)
        names = [name for name, _payload in events]
        for expected in (EMPLOYEE_HIRED, EMPLOYEE_TRANSFERRED,
                         ASSIGNMENT_CREATED, ASSIGNMENT_ENDED,
                         EMPLOYMENT_ENDED, EMPLOYEE_TERMINATED):
            assert expected in names, expected

        for name, payload in events:
            if name in EVENT_PAYLOAD_FIELDS:
                validate_event_payload(name, payload)
    finally:
        hcm.close(conn)

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
