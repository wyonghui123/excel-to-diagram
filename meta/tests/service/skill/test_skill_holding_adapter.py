# -*- coding: utf-8 -*-
"""方案 A：资源技能持有适配层 / 匹配分流 / 写入守卫 单元测试。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §3.3 / §6.8 / AC13 / AC14 / AC16
口径: 内存 SQLite 真 SQL，验证人员类资源读 person_skills、非人员资源读
      resource_capabilities、unresolved 走 legacy 回退、守卫 409。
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

from meta.services import skill_holding_adapter as adapter
from meta.services.resource_capability_guard import (
    ResourceCapabilityGuardError,
    validate_resource_capability_write,
)
from meta.services.resource_matching_service import (
    match_resources,
    validate_assignment,
)

_SCHEMA = """
CREATE TABLE parties (
    id INTEGER PRIMARY KEY, party_type TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE person_profiles (
    id INTEGER PRIMARY KEY, party_id INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE resources (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT,
    resource_kind TEXT DEFAULT 'person',
    resource_role TEXT, org_id INTEGER, location_id INTEGER,
    cost_center_id INTEGER,
    person_ref INTEGER, party_id INTEGER, external_worker_id INTEGER,
    capacity_uom_id INTEGER, capacity_per_day REAL,
    capacity_units REAL DEFAULT 1, utilization_pct REAL DEFAULT 100,
    calendar_id INTEGER, timezone TEXT,
    is_active INTEGER DEFAULT 1, valid_from TEXT, valid_to TEXT,
    tenant_id INTEGER DEFAULT 1);
CREATE TABLE resource_capabilities (
    id INTEGER PRIMARY KEY, resource_id INTEGER, skill_id INTEGER,
    level INTEGER, valid_from TEXT, valid_to TEXT, certification_ref TEXT,
    verified_at TEXT, verified_by INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE person_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL, holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL, level INTEGER NOT NULL DEFAULT 1,
    acquired_date TEXT NOT NULL, expiry_date TEXT,
    status TEXT NOT NULL DEFAULT 'valid',
    verification_status TEXT NOT NULL DEFAULT 'verified',
    evidence_ref TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE resource_group_members (
    id INTEGER PRIMARY KEY, group_id INTEGER, resource_id INTEGER,
    valid_from TEXT, valid_to TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE work_order_operations (
    id INTEGER PRIMARY KEY, work_order_id INTEGER, resource_group_id INTEGER,
    required_skill_id INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE resource_assignments (
    id INTEGER PRIMARY KEY, work_order_operation_id INTEGER,
    resource_id INTEGER, planned_start TEXT, planned_end TEXT,
    planned_qty REAL, status TEXT DEFAULT 'planned', tenant_id INTEGER DEFAULT 1);
CREATE TABLE resource_availabilities (
    id INTEGER PRIMARY KEY, resource_id INTEGER, availability_type TEXT,
    start_at TEXT, end_at TEXT, reason TEXT, tenant_id INTEGER DEFAULT 1);
"""


def _connect():
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    conn.executescript("""
        INSERT INTO parties (id, party_type) VALUES (100, 'person');
        INSERT INTO parties (id, party_type) VALUES (101, 'person');
        INSERT INTO parties (id, party_type) VALUES (201, 'organization');
        INSERT INTO person_profiles (id, party_id) VALUES (10, 100);
        INSERT INTO person_profiles (id, party_id) VALUES (11, 101);
    """)
    return conn


def _insert(conn, table, **values):
    columns = ', '.join(values.keys())
    placeholders = ', '.join('?' for _ in values)
    return conn.execute(
        'INSERT INTO {0} ({1}) VALUES ({2})'.format(table, columns, placeholders),
        tuple(values.values())).lastrowid


def test_person_resource_matches_by_person_skills_not_capability():
    conn = _connect()
    # 人员资源 1：person_ref=10 → party 100，person_skills 4 级（证书 cert1）
    _insert(conn, 'resources', id=1, code='P1', resource_kind='person',
            person_ref=10)
    _insert(conn, 'person_skills', holder_party_id=100, skill_id=5, level=4,
            acquired_date='2026-01-01', verification_status='verified',
            evidence_ref='cert1')
    # 遗留人员能力行（等级 2）不应影响结果
    _insert(conn, 'resource_capabilities', resource_id=1, skill_id=5, level=2,
            valid_from='2026-01-01')
    # 人员资源 2：可解析 party 101，但只有遗留能力行、无 person_skills → 不命中
    _insert(conn, 'resources', id=2, code='P2', resource_kind='person',
            person_ref=11)
    _insert(conn, 'resource_capabilities', resource_id=2, skill_id=5, level=5,
            valid_from='2026-01-01')
    # 人员资源 3：person_skills 已过期 → 不命中
    _insert(conn, 'resources', id=3, code='P3', resource_kind='person',
            person_ref=11)
    _insert(conn, 'person_skills', holder_party_id=101, skill_id=5, level=5,
            acquired_date='2025-01-01', expiry_date='2026-06-01')
    # 非人员资源 4：machine 走 resource_capabilities
    _insert(conn, 'resources', id=4, code='M1', resource_kind='machine')
    _insert(conn, 'resource_capabilities', resource_id=4, skill_id=5, level=3,
            valid_from='2026-01-01')
    # 人员资源 5：未解析到 party → legacy 回退读 resource_capabilities
    _insert(conn, 'resources', id=5, code='P5', resource_kind='person')
    _insert(conn, 'resource_capabilities', resource_id=5, skill_id=5, level=1,
            valid_from='2026-01-01')

    matched = match_resources(conn, skill_id=5, as_of='2026-11-01')
    assert [(row['resource_id'], row['level']) for row in matched] == [
        (1, 4), (4, 3), (5, 1)]

    filtered = match_resources(conn, skill_id=5, min_level=3,
                               as_of='2026-11-01')
    assert [row['resource_id'] for row in filtered] == [1, 4]

    # 适配层解析结果
    holdings = adapter.list_resource_skill_holdings(conn, 1, as_of='2026-11-01')
    assert holdings[0]['source'] == 'person_skill'
    assert holdings[0]['level'] == 4
    assert adapter.get_resource_skill_level(conn, 1, 5, '2026-11-01') == 4
    assert adapter.list_resource_skill_holdings(
        conn, 5, as_of='2026-11-01')[0]['resolution'] == 'legacy_fallback'
    assert adapter.list_resource_skill_holdings(
        conn, 4, as_of='2026-11-01')[0]['resolution'] == 'resource_capability'


def test_external_resource_with_person_party_reads_person_skills():
    conn = _connect()
    _insert(conn, 'resources', id=6, code='E1', resource_kind='external',
            party_id=100)
    _insert(conn, 'person_skills', holder_party_id=100, skill_id=7, level=3,
            acquired_date='2026-02-01')
    _insert(conn, 'resource_capabilities', resource_id=6, skill_id=7, level=5,
            valid_from='2026-01-01')
    assert adapter.get_resource_skill_level(conn, 6, 7, '2026-11-01') == 3
    # 外部资源指向非 person party → unresolved → legacy 回退
    _insert(conn, 'resources', id=7, code='E2', resource_kind='external',
            party_id=201)
    _insert(conn, 'resource_capabilities', resource_id=7, skill_id=7, level=2,
            valid_from='2026-01-01')
    holdings = adapter.list_resource_skill_holdings(conn, 7, as_of='2026-11-01')
    assert holdings[0]['resolution'] == 'legacy_fallback'
    assert holdings[0]['level'] == 2


def test_validate_assignment_skips_idle_skill_warning_by_person_skills():
    conn = _connect()
    _insert(conn, 'resources', id=1, code='P1', resource_kind='person',
            person_ref=10)
    _insert(conn, 'resources', id=4, code='M1', resource_kind='machine')
    _insert(conn, 'person_skills', holder_party_id=100, skill_id=5, level=3,
            acquired_date='2026-01-01')
    _insert(conn, 'resource_capabilities', resource_id=4, skill_id=5, level=2,
            valid_from='2026-01-01')
    _insert(conn, 'work_order_operations', id=200, work_order_id=1,
            required_skill_id=5)
    _insert(conn, 'work_order_operations', id=201, work_order_id=1,
            required_skill_id=6)

    ok_person = validate_assignment(conn, 200, 1, '2026-11-03 09:00:00',
                                    '2026-11-03 12:00:00')
    assert ok_person['warnings'] == []
    missing = validate_assignment(conn, 201, 1, '2026-11-03 09:00:00',
                                  '2026-11-03 12:00:00')
    assert missing['warnings'] == ['SKILL_NOT_VERIFIED']
    ok_machine = validate_assignment(conn, 200, 4, '2026-11-03 09:00:00',
                                     '2026-11-03 12:00:00')
    assert ok_machine['warnings'] == []


def test_resource_capability_guard_blocks_person_resources():
    conn = _connect()
    _insert(conn, 'resources', id=1, code='P1', resource_kind='person',
            person_ref=10)
    _insert(conn, 'resources', id=4, code='M1', resource_kind='machine')
    _insert(conn, 'resources', id=5, code='P5', resource_kind='person')
    _insert(conn, 'resources', id=6, code='E1', resource_kind='external',
            party_id=101)
    for resource_id in (1, 6):
        with pytest.raises(ResourceCapabilityGuardError) as exc:
            validate_resource_capability_write(conn, {'resource_id': resource_id})
        assert exc.value.code == 'resource_capability_person_moved'
        assert exc.value.http_status == 409
    # 非人员资源与未解析人员资源放行（兼容遗留/回填前）
    validate_resource_capability_write(conn, {'resource_id': 4})
    validate_resource_capability_write(conn, {'resource_id': 5})
    validate_resource_capability_write(conn, {})


def test_resource_capability_interceptor_raises_409_business_code():
    from types import SimpleNamespace
    from meta.services.resource_capability_guard import (
        ResourceCapabilityGuardInterceptor,
        ResourceCapabilityGuardViolation,
    )
    conn = _connect()
    _insert(conn, 'resources', id=1, code='P1', resource_kind='person',
            person_ref=10)
    interceptor = ResourceCapabilityGuardInterceptor()
    context = SimpleNamespace(
        meta_object=SimpleNamespace(id='resource_capability'),
        action='crud_create',
        params={'resource_id': 1},
        old_data=None,
        data_source=conn,
    )
    assert interceptor.should_execute(context) is True
    with pytest.raises(ResourceCapabilityGuardViolation) as exc:
        interceptor.before_action(context)
    assert exc.value.code == 'resource_capability_person_moved'
    assert exc.value.status_code == 409
    context.action = 'crud_delete'
    assert interceptor.should_execute(context) is False

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
