# -*- coding: utf-8 -*-
"""员工自助门户只读服务测试（T3a）

覆盖: 身份解析 403/403/409/正常、profile_snapshot SQL 预算、L2/L3 分级、租户隔离。
"""
# ALLOW_RAW_SQL: 本测试用隔离临时库直接建表与造数，验证服务层只读 SQL 的作用域与条数。
# ALLOW_SQLITE_SYNTAX: 批230 双后端化：自助服务测试使用隔离临时 SQLite 库，PG 下模块级 skip

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta

import pytest
from meta.tests import test_db_support as _b230_tds

from meta.services import compliance_record_service
from meta.services.employee_self_service_service import (
    SelfServiceError,
    cancel_request,
    fulfill_request,
    list_catalog,
    list_qualifications,
    profile_snapshot,
    resolve_self_context,
    submit_request,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b230_tds.current_backend() != 'sqlite',
        reason='批230: 自助服务测试使用隔离临时 SQLite 库，PG 下模块级 skip'),
]

_SCHEMA = (
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        party_id INTEGER,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE person_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        party_id INTEGER NOT NULL,
        mobile VARCHAR(32),
        email VARCHAR(200),
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_no VARCHAR(200) NOT NULL,
        name VARCHAR(200) NOT NULL,
        person_profile_id INTEGER NOT NULL,
        user_id INTEGER,
        org_id INTEGER NOT NULL,
        location_id INTEGER,
        position VARCHAR(200),
        job_grade VARCHAR(200),
        employment_type VARCHAR(32),
        status VARCHAR(16) NOT NULL DEFAULT 'active',
        hire_date DATE,
        termination_date DATE,
        manager_employee_id INTEGER,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE assignment (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employment_id INTEGER NOT NULL,
        org_unit_id INTEGER NOT NULL,
        manager_employee_id INTEGER,
        location_id INTEGER,
        assignment_type VARCHAR(32) NOT NULL DEFAULT 'primary',
        is_primary INTEGER NOT NULL DEFAULT 0,
        status VARCHAR(16) NOT NULL DEFAULT 'planned',
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE person_contacts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        contact_type VARCHAR(32) NOT NULL,
        value VARCHAR(512) NOT NULL,
        country_code VARCHAR(8),
        is_primary INTEGER DEFAULT 0,
        is_verified INTEGER DEFAULT 0,
        effective_start_date DATETIME NOT NULL,
        effective_end_date DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE dependents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        dependent_person_id INTEGER,
        full_name VARCHAR(200) NOT NULL,
        relationship_code VARCHAR(32),
        birth_date DATETIME,
        gender_code VARCHAR(16),
        nationality_code VARCHAR(3),
        is_tax_dependent INTEGER DEFAULT 0,
        is_benefit_eligible INTEGER DEFAULT 0,
        effective_start_date DATETIME NOT NULL,
        effective_end_date DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE person_identifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        id_type VARCHAR(32) NOT NULL,
        id_number_encrypted TEXT NOT NULL,
        id_number_hash VARCHAR(64) NOT NULL,
        id_number_last4 VARCHAR(8),
        issuing_country VARCHAR(3) NOT NULL,
        issue_date DATETIME NOT NULL,
        expiry_date DATETIME,
        status VARCHAR(16) DEFAULT 'active',
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE qualification_holdings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        holder_party_id INTEGER NOT NULL,
        holder_ref_id INTEGER,
        qualification_code VARCHAR(64) NOT NULL,
        certificate_no VARCHAR(128),
        level VARCHAR(32),
        issue_date DATETIME NOT NULL,
        expiry_date DATETIME,
        status VARCHAR(16) DEFAULT 'unverified',
        verification_status VARCHAR(16) DEFAULT 'not_verified',
        verification_source VARCHAR(16),
        verified_at DATETIME,
        verified_by INTEGER,
        next_review_date DATETIME,
        source VARCHAR(16),
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
)

_COMPLIANCE_STUB = {
    'background_checks': [],
    'occupational_health_exams': [],
    'safety_permits': [],
}


class CountingConnection(sqlite3.Connection):
    """记录 execute 调用的连接（用于 SQL 条数断言）。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.queries = []

    def execute(self, sql, params=()):
        self.queries.append(sql)
        return super().execute(sql, params)


@pytest.fixture()
def db(tmp_path):
    conn = sqlite3.connect(
        str(tmp_path / 'self_service.db'), factory=CountingConnection)
    for ddl in _SCHEMA:
        conn.execute(ddl)
    conn.commit()
    yield conn
    conn.close()


def _seed_employee(conn, *, user_id=1, party_id=101, tenant_id=1,
                   org_id=9, primary_count=1, employee_status='active',
                   termination_date=None):
    conn.execute(
        'INSERT INTO users (id, party_id, tenant_id) VALUES (?, ?, ?)',
        (user_id, party_id, tenant_id))
    conn.execute(
        'INSERT INTO person_profiles (id, party_id, mobile, email, tenant_id) '
        'VALUES (?, ?, ?, ?, ?)',
        (11, party_id, '13800001234', 'me@example.com', tenant_id))
    conn.execute(
        """
        INSERT INTO employees (
            id, employee_no, name, person_profile_id, user_id, org_id,
            location_id, position, job_grade, employment_type, status,
            hire_date, termination_date, manager_employee_id, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (21, 'E0001', '张三', 11, user_id, org_id, 5, '工程师', 'P5',
         'full_time', employee_status, '2020-01-01', termination_date, 99,
         tenant_id))
    for seq in range(primary_count):
        conn.execute(
            """
            INSERT INTO assignment (
                id, employment_id, org_unit_id, location_id, assignment_type,
                is_primary, status, tenant_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (31 + seq, 21, 7, 5, 'primary', 1, 'active', tenant_id))
    conn.commit()


def _seed_profile_rows(conn, party_id=101, tenant_id=1, id_offset=0):
    conn.execute(
        """
        INSERT INTO person_contacts (
            id, person_id, contact_type, value, is_primary, is_verified,
            effective_start_date, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (1 + id_offset, party_id, 'mobile', '13900002222', 1, 1,
         '2024-01-01', tenant_id))
    conn.execute(
        """
        INSERT INTO person_contacts (
            id, person_id, contact_type, value, is_primary, is_verified,
            effective_start_date, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (5 + id_offset, party_id, 'email', 'me@example.com', 0, 1,
         '2024-01-01', tenant_id))
    conn.execute(
        """
        INSERT INTO dependents (
            id, person_id, full_name, relationship_code, birth_date,
            gender_code, effective_start_date, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (2 + id_offset, party_id, '张小明', 'child', '2015-06-01', 'M',
         '2024-01-01', tenant_id))
    conn.execute(
        """
        INSERT INTO person_identifications (
            id, person_id, id_type, id_number_encrypted, id_number_hash,
            id_number_last4, issuing_country, issue_date, status, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (3 + id_offset, party_id, 'national_id', 'cipher', 'hash', '1234',
         'CHN', '2010-01-01', 'active', tenant_id))
    conn.execute(
        """
        INSERT INTO qualification_holdings (
            id, holder_party_id, qualification_code, certificate_no, level,
            issue_date, status, verification_status, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (4 + id_offset, party_id, 'PMP', 'CERT-5678', 'senior', '2022-01-01',
         'valid', 'verified', tenant_id))
    conn.commit()


def test_resolve_without_party_returns_403(db):
    db.execute('INSERT INTO users (id, party_id, tenant_id) VALUES (1, NULL, 1)')
    db.commit()

    with pytest.raises(SelfServiceError) as exc:
        resolve_self_context(db, 1)
    assert exc.value.code == 'SELF_NO_PARTY'
    assert exc.value.status_code == 403


def test_resolve_without_active_employment_returns_403(db):
    _seed_employee(db, employee_status='terminated')

    with pytest.raises(SelfServiceError) as exc:
        resolve_self_context(db, 1)
    assert exc.value.code == 'SELF_NOT_EMPLOYED'
    assert exc.value.status_code == 403


def test_resolve_ambiguous_primary_assignment_returns_409(db):
    _seed_employee(db, primary_count=2)

    with pytest.raises(SelfServiceError) as exc:
        resolve_self_context(db, 1)
    assert exc.value.code == 'SELF_ASSIGNMENT_AMBIGUOUS'
    assert exc.value.status_code == 409


def test_resolve_success_builds_context(db):
    _seed_employee(db)

    ctx = resolve_self_context(db, 1)
    assert ctx.party_id == 101
    assert ctx.employee_id == 21
    assert ctx.employment_id == 21
    assert ctx.primary_assignment_id == 31
    assert ctx.org_unit_id == 7
    assert ctx.legal_entity_id == 9
    assert ctx.employee_no == 'E0001'
    assert ctx.name == '张三'


def test_profile_snapshot_sql_budget_and_compliance_reuse(db, monkeypatch):
    _seed_employee(db)
    _seed_profile_rows(db)
    calls = []

    def fake_overview(conn, party_id):
        calls.append(party_id)
        return dict(_COMPLIANCE_STUB)

    monkeypatch.setattr(compliance_record_service, 'compliance_overview',
                        fake_overview)
    ctx = resolve_self_context(db, 1)

    # 预热租户列探针缓存，避免 PRAGMA 计入查询条数
    profile_snapshot(db, ctx)
    db.queries.clear()
    snapshot = profile_snapshot(db, ctx)

    assert len(db.queries) <= 7
    assert calls == [101, 101]
    assert snapshot['compliance_overview'] == _COMPLIANCE_STUB


def test_profile_snapshot_masks_l2_and_hides_l3(db, monkeypatch):
    _seed_employee(db)
    _seed_profile_rows(db)
    monkeypatch.setattr(compliance_record_service, 'compliance_overview',
                        lambda conn, party_id: dict(_COMPLIANCE_STUB))
    ctx = resolve_self_context(db, 1)

    snapshot = profile_snapshot(db, ctx)

    # L1: 本人联系方式明文；profile.mobile/email 从 person_contacts 派生（D-SS-2）
    assert snapshot['contacts'][0]['value'] == '13900002222'
    assert snapshot['profile']['mobile'] == '13900002222'
    assert snapshot['profile']['email'] == 'me@example.com'

    # L2: 证件号只给末四位派生键，原密文/哈希/明文不出现
    identification = snapshot['identifications'][0]
    assert identification['id_number_masked'] == '****1234'
    assert 'id_number_last4' not in identification
    assert 'id_number_encrypted' not in identification
    assert 'id_number_hash' not in identification

    # L2: 资质证照编号末四位
    assert snapshot['qualifications'][0]['certificate_no'] == '****5678'

    # L3: 家庭成员姓名 / 出生日期整列不返回
    dependent = snapshot['dependents'][0]
    assert 'full_name' not in dependent
    assert 'birth_date' not in dependent
    assert dependent['relationship_code'] == 'child'


def test_profile_snapshot_isolated_by_tenant(db, monkeypatch):
    _seed_employee(db, tenant_id=1)
    _seed_profile_rows(db, tenant_id=1)
    _seed_profile_rows(db, tenant_id=2, id_offset=100)
    monkeypatch.setattr(compliance_record_service, 'compliance_overview',
                        lambda conn, party_id: dict(_COMPLIANCE_STUB))
    ctx = resolve_self_context(db, 1)

    snapshot = profile_snapshot(db, ctx)

    assert len(snapshot['contacts']) == 2
    assert len(snapshot['dependents']) == 1
    assert len(snapshot['identifications']) == 1
    assert len(snapshot['qualifications']) == 1


# ---------------------------------------------------------------------------
# T3b: 提交 / 撤销 / 履约
# ---------------------------------------------------------------------------

from datetime import date, timedelta  # noqa: E402

_REQUEST_SCHEMA = (
    """
    CREATE TABLE orgs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(50) NOT NULL,
        name VARCHAR(200),
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE service_catalog_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(200) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'draft',
        default_priority VARCHAR(16) DEFAULT 'medium',
        default_provider_org_id INTEGER,
        requires_approval INTEGER NOT NULL DEFAULT 0,
        approval_policy TEXT,
        payload_schema TEXT,
        description TEXT,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE self_service_request_payloads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_line_id INTEGER NOT NULL UNIQUE,
        payload_json TEXT NOT NULL,
        schema_version INTEGER NOT NULL DEFAULT 1,
        result_ref VARCHAR(64),
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE enum_values (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        enum_type_id VARCHAR(64) NOT NULL,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(200),
        sort_order INTEGER DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE service_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_no VARCHAR(50),
        title VARCHAR(300) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'draft',
        priority VARCHAR(16) DEFAULT 'medium',
        requester_org_id INTEGER NOT NULL,
        provider_org_id INTEGER NOT NULL,
        requester_party_id INTEGER,
        need_date DATETIME,
        description TEXT,
        closed_at DATETIME,
        created_at DATETIME,
        updated_at DATETIME,
        version INTEGER DEFAULT 0,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE service_request_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id INTEGER NOT NULL,
        line_no INTEGER NOT NULL DEFAULT 1,
        line_type VARCHAR(16) DEFAULT 'service',
        catalog_item_id INTEGER,
        description TEXT,
        status VARCHAR(16) DEFAULT 'open',
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE person_change_request_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_line_id INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        target_object VARCHAR(32) NOT NULL,
        target_id INTEGER,
        change_action VARCHAR(16) NOT NULL,
        field_name VARCHAR(64),
        new_value TEXT,
        base_version INTEGER,
        apply_status VARCHAR(16) NOT NULL DEFAULT 'pending',
        applied_at DATETIME,
        remark TEXT,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type VARCHAR(32) NOT NULL,
        doc_ref_type VARCHAR(64),
        doc_ref_id VARCHAR(64),
        status VARCHAR(16) NOT NULL DEFAULT 'waiting_approval',
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE person_documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        document_type_code VARCHAR(64) NOT NULL,
        document_no VARCHAR(100),
        issue_date DATETIME,
        expiry_date DATETIME,
        issuing_authority VARCHAR(200),
        document_ref VARCHAR(500) NOT NULL,
        status VARCHAR(16) DEFAULT 'active',
        approval_instance_id INTEGER,
        is_sensitive INTEGER DEFAULT 0,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        verify_code VARCHAR(32),
        template_code VARCHAR(64),
        source_request_id INTEGER,
        issued_for_purpose VARCHAR(64)
    )
    """,
    """
    CREATE UNIQUE INDEX uk_person_document_verify_code
    ON person_documents (verify_code)
    """,
    """
    CREATE UNIQUE INDEX uidx_person_document_source_request
    ON person_documents (source_request_id)
    """,
    """
    CREATE TABLE person_document_types (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(100) NOT NULL DEFAULT '',
        category VARCHAR(32) NOT NULL DEFAULT 'certificate',
        number_prefix VARCHAR(16) NOT NULL DEFAULT '',
        validity_months INTEGER,
        template_code VARCHAR(64),
        is_self_service INTEGER NOT NULL DEFAULT 1,
        status VARCHAR(16) NOT NULL DEFAULT 'active',
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE qualification_defs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(200) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'active',
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE qualification_evidences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        holding_id INTEGER NOT NULL,
        evidence_type VARCHAR(16) NOT NULL,
        document_ref VARCHAR(512) NOT NULL,
        captured_at DATETIME,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
)


class ConnAdapter:
    """最小数据源桩：让 T3b 写路径跑在隔离临时库上。"""

    def __init__(self, conn):
        self._conn = conn
        self._depth = 0
        self._columns = {}

    def _cols(self, table):
        if table not in self._columns:
            rows = self.execute('PRAGMA table_info("%s")' % table).fetchall()
            self._columns[table] = {row[1] for row in rows}
        return self._columns[table]

    def query(self, sql, params=None):
        cur = self._conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cur.description or [])]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self._conn.execute(sql, tuple(params or ()))

    def insert(self, table, data):
        data = dict(data)
        if 'tenant_id' in self._cols(table) and 'tenant_id' not in data:
            data['tenant_id'] = 1
        columns = list(data)
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        return self._conn.execute(
            sql, [data[name] for name in columns]).lastrowid

    def update(self, table, id_value, data):
        data = dict(data)
        assignments = ', '.join('%s = ?' % name for name in data)
        self._conn.execute(
            'UPDATE %s SET %s WHERE id = ?' % (table, assignments),
            [data[name] for name in data] + [id_value])
        return True

    @contextmanager
    def transaction(self):
        name = 'sp_%d' % self._depth
        self._conn.execute('SAVEPOINT %s' % name)
        self._depth += 1
        try:
            yield self
        except Exception:
            self._depth -= 1
            self._conn.execute('ROLLBACK TO %s' % name)
            self._conn.execute('RELEASE %s' % name)
            raise
        self._depth -= 1
        self._conn.execute('RELEASE %s' % name)


@pytest.fixture()
def request_env(tmp_path, monkeypatch):
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta.migrations import v274__print_platform as v274
    from meta.migrations import v321__print_template_field_set as v321
    from meta.services import attachment_storage
    from meta.services import print_repository as print_repo
    from meta.services.approval_task_service import ApprovalTaskService
    from meta.services.certificate_templates import ensure_default_templates

    if not registry._initialized:
        register_from_directory(get_yaml_schema_dir())

    db_path = tmp_path / 'request.db'
    # [P1-T13] 证明模板真源 = print_templates（平台迁移建表）
    assert v274.migrate(db_path) is True
    # v321 补 field_set 列（v274 建表后 template 行含该列）
    assert v321.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    for ddl in _SCHEMA + _REQUEST_SCHEMA:
        conn.execute(ddl)
    conn.commit()
    _seed_employee(conn)
    monkeypatch.setattr(
        ApprovalTaskService, 'create_task',
        lambda self, *args, **kwargs: 'task-1')
    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(tmp_path / 'uploads'))
    attachment_storage.reset()
    ds = ConnAdapter(conn)
    ctx = resolve_self_context(conn, 1)
    print_repo.init_print_repository(ds)
    # 首装种子：draft → publish（幂等，重复调用不新增）
    ensure_default_templates(ds)
    yield ds, conn, ctx
    print_repo.init_print_repository(None)
    conn.close()


def _seed_catalog(conn, *, code, name='服务目录项', requires_approval=0,
                  provider_org_id=55, status='active', tenant_id=1,
                  payload_schema=None):
    conn.execute(
        """
        INSERT INTO service_catalog_items (
            code, name, status, default_priority, default_provider_org_id,
            requires_approval, payload_schema, tenant_id
        ) VALUES (?, ?, ?, 'medium', ?, ?, ?, ?)
        """,
        (code, name, status, provider_org_id, requires_approval,
         payload_schema, tenant_id))
    conn.commit()


def _seed_enum_values(conn, enum_type_id, codes):
    for order, code in enumerate(codes):
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            'is_active) VALUES (?, ?, ?, ?, 1)',
            (enum_type_id, code, code, order))
    conn.commit()


def _seed_document_type(conn, code, *, status='active', is_self_service=1,
                        tenant_id=1, name=None, number_prefix='DOC',
                        validity_months=12, template_code='default'):
    conn.execute(
        """
        INSERT INTO person_document_types (
            code, name, category, number_prefix, validity_months,
            template_code, is_self_service, status, tenant_id
        ) VALUES (?, ?, 'certificate', ?, ?, ?, ?, ?, ?)
        """,
        (code, name or code, number_prefix, validity_months, template_code,
         is_self_service, status, tenant_id))
    conn.commit()


def _create_contact_change(value='13700001111'):
    return [{
        'target_object': 'person_contact',
        'change_action': 'create',
        'new_value': {
            'contact_type': 'mobile',
            'value': value,
            'is_primary': True,
        },
    }]


def test_submit_without_approval_fulfills_atomically(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=0)

    result = submit_request(
        ds, ctx, 'HR_PROFILE_CHANGE', {'changes': _create_contact_change()})

    assert result['status'] == 'completed'
    assert result['request_no'].startswith('SR')
    request = conn.execute(
        'SELECT status FROM service_requests WHERE id = ?',
        (result['request_id'],)).fetchone()
    assert request[0] == 'completed'
    contact = conn.execute(
        'SELECT value, is_verified FROM person_contacts WHERE person_id = 101'
    ).fetchone()
    assert contact[0] == '13700001111'
    assert contact[1] == 0
    detail = conn.execute(
        'SELECT apply_status, applied_at FROM person_change_request_lines'
    ).fetchone()
    assert detail[0] == 'applied'
    assert detail[1]


def test_submit_with_approval_creates_task_and_waits(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=1)

    result = submit_request(
        ds, ctx, 'HR_PROFILE_CHANGE', {'changes': _create_contact_change()})

    assert result['status'] == 'submitted'
    assert result['approval_task_id'] == 'task-1'
    assert conn.execute(
        'SELECT COUNT(*) FROM person_contacts WHERE person_id = 101'
    ).fetchone()[0] == 0
    assert conn.execute(
        'SELECT apply_status FROM person_change_request_lines'
    ).fetchone()[0] == 'pending'


def test_submit_rejects_field_outside_whitelist(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=0)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_PROFILE_CHANGE', {
            'changes': [{
                'target_object': 'person_contact',
                'change_action': 'update',
                'target_id': 1,
                'field_name': 'id',
                'new_value': 2,
            }],
        })
    assert exc.value.code == 'SELF_FIELD_NOT_ALLOWED'
    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0


def test_submit_rejects_target_not_owned(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=0)
    conn.execute(
        """
        INSERT INTO person_contacts (
            id, person_id, contact_type, value, effective_start_date, tenant_id
        ) VALUES (1, 999, 'mobile', '13900000000', '2024-01-01', 1)
        """)
    conn.commit()

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_PROFILE_CHANGE', {
            'changes': [{
                'target_object': 'person_contact',
                'change_action': 'update',
                'target_id': 1,
                'field_name': 'value',
                'new_value': '13800000000',
            }],
        })
    assert exc.value.code == 'SELF_CHANGE_TARGET_NOT_FOUND'
    assert exc.value.status_code == 404


def test_update_change_ends_old_row_and_inserts_new(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=0)
    conn.execute(
        """
        INSERT INTO person_contacts (
            id, person_id, contact_type, value, is_primary, is_verified,
            effective_start_date, tenant_id
        ) VALUES (1, 101, 'mobile', '13900002222', 1, 1, '2024-01-01', 1)
        """)
    conn.commit()

    result = submit_request(ds, ctx, 'HR_PROFILE_CHANGE', {
        'changes': [{
            'target_object': 'person_contact',
            'change_action': 'update',
            'target_id': 1,
            'field_name': 'value',
            'new_value': '13700001111',
        }],
    })

    assert result['status'] == 'completed'
    rows = conn.execute(
        """
        SELECT value, effective_start_date, effective_end_date, is_verified
        FROM person_contacts WHERE person_id = 101 ORDER BY id
        """).fetchall()
    assert len(rows) == 2
    assert rows[0][0] == '13900002222'
    assert rows[0][2] == (date.today() - timedelta(days=1)).isoformat()
    assert rows[1][0] == '13700001111'
    assert rows[1][3] == 0


def test_cancel_submitted_request_closes_pending_task(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=1)
    submitted = submit_request(
        ds, ctx, 'HR_PROFILE_CHANGE', {'changes': _create_contact_change()})
    conn.execute(
        """
        INSERT INTO tasks (type, doc_ref_type, doc_ref_id, status, tenant_id)
        VALUES ('approval', 'service_request', ?, 'waiting_approval', 1)
        """, (str(submitted['request_id']),))
    conn.commit()

    result = cancel_request(ds, ctx, submitted['request_id'])

    assert result['status'] == 'cancelled'
    assert conn.execute(
        'SELECT status FROM service_requests WHERE id = ?',
        (submitted['request_id'],)).fetchone()[0] == 'cancelled'
    assert conn.execute(
        'SELECT status FROM tasks').fetchone()[0] == 'cancelled'


def test_fulfill_is_idempotent_when_completed(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=0)
    submitted = submit_request(
        ds, ctx, 'HR_PROFILE_CHANGE', {'changes': _create_contact_change()})

    again = fulfill_request(ds, submitted['request_id'])

    assert again['already_completed'] is True
    assert again['target_rows_written'] == 0
    assert conn.execute(
        'SELECT COUNT(*) FROM person_contacts WHERE person_id = 101'
    ).fetchone()[0] == 1


def test_submit_isolated_by_tenant(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', tenant_id=2)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(
            ds, ctx, 'HR_PROFILE_CHANGE', {'changes': _create_contact_change()})
    assert exc.value.code == 'SELF_CATALOG_NOT_FOUND'
    assert exc.value.status_code == 404


def test_employment_certificate_submits_without_writing_document(request_env):
    """证明类只落申请，不直接写 person_documents（履约归 T8 管线）。"""
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_EMPLOYMENT_CERT', requires_approval=1)
    _seed_document_type(conn, 'employment_certificate')

    result = submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {})

    assert result['status'] == 'submitted'
    assert conn.execute(
        'SELECT COUNT(*) FROM person_documents').fetchone()[0] == 0


def test_submit_unknown_catalog_returns_503_handler_missing(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='IT_EQUIPMENT', requires_approval=0)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'IT_EQUIPMENT', {})
    assert exc.value.code == 'SELF_HANDLER_MISSING'
    assert exc.value.status_code == 503


def test_submit_catalog_unavailable_when_document_type_closed(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_EMPLOYMENT_CERT', requires_approval=1)
    _seed_document_type(conn, 'employment_certificate', is_self_service=0)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {})
    assert exc.value.code == 'SELF_CATALOG_UNAVAILABLE'
    assert exc.value.status_code == 422


def test_list_catalog_marks_availability_without_silent_filtering(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_PROFILE_CHANGE', requires_approval=0)
    _seed_catalog(conn, code='HR_EMPLOYMENT_CERT', requires_approval=1)
    _seed_catalog(conn, code='IT_EQUIPMENT', requires_approval=0)
    _seed_document_type(conn, 'employment_certificate')

    items = {item['code']: item['available'] for item in list_catalog(ds, ctx)}

    assert items == {
        'HR_PROFILE_CHANGE': True,
        'HR_EMPLOYMENT_CERT': True,
        'IT_EQUIPMENT': False,
    }


# ---------------------------------------------------------------------------
# T6: 提交链路接入 payload_schema（K20）
# ---------------------------------------------------------------------------

_CERT_SCHEMA = {
    'version': 1,
    'fields': [
        {'key': 'purpose', 'type': 'enum', 'required': True,
         'enum_type': 'cert_purpose', 'allow_other': True,
         'other_key': 'purpose_note'},
        {'key': 'recipient', 'type': 'string', 'max_length': 128},
        {'key': 'language', 'type': 'enum', 'enum': ['zh', 'en'],
         'default': 'zh'},
    ],
}


def _cert_env(conn, payload_schema=None, **document_type):
    _seed_enum_values(conn, 'cert_purpose', ['employment', 'visa', 'other'])
    _seed_catalog(conn, code='HR_EMPLOYMENT_CERT', requires_approval=1,
                  payload_schema=json.dumps(payload_schema or _CERT_SCHEMA))
    _seed_document_type(conn, 'employment_certificate', **document_type)


def test_list_catalog_exposes_payload_schema(request_env):
    ds, conn, ctx = request_env
    _cert_env(conn)

    item = {i['code']: i for i in list_catalog(ds, ctx)}['HR_EMPLOYMENT_CERT']

    assert item['payload_schema'] == _CERT_SCHEMA


def test_submit_rejects_payload_violating_schema(request_env):
    ds, conn, ctx = request_env
    _cert_env(conn)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {})

    assert exc.value.code == 'SELF_PURPOSE_INVALID'
    assert exc.value.status_code == 422
    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0


def test_submit_rejects_enum_value_outside_resolver(request_env):
    ds, conn, ctx = request_env
    _cert_env(conn)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {'purpose': 'bogus'})

    assert exc.value.code == 'SELF_PURPOSE_INVALID'
    assert exc.value.status_code == 422


def test_submit_persists_normalized_payload(request_env):
    ds, conn, ctx = request_env
    _cert_env(conn)

    result = submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {
        'purpose': 'employment', 'recipient': ' 某银行 ', 'unknown': 'drop'})

    assert result['status'] == 'submitted'
    row = conn.execute(
        """
        SELECT p.payload_json, p.schema_version, p.result_ref
        FROM self_service_request_payloads p
        JOIN service_request_lines l ON l.id = p.request_line_id
        WHERE l.request_id = ?
        """, (result['request_id'],)).fetchone()
    assert row is not None
    assert json.loads(row[0]) == {
        'language': 'zh', 'purpose': 'employment', 'recipient': '某银行'}
    assert row[1] == 1
    assert row[2] is None


# ---------------------------------------------------------------------------
# T7: 离职上下文与目录准入（P1-K11）
# ---------------------------------------------------------------------------

_EXIT_SCHEMA = {
    'version': 1,
    'fields': [
        {'key': 'purpose', 'type': 'string', 'required': True},
        {'key': 'language', 'type': 'enum', 'enum': ['zh', 'en'],
         'default': 'zh'},
    ],
}


def _make_terminated(conn, days_ago=30):
    terminated_on = (date.today() - timedelta(days=days_ago)).isoformat()
    conn.execute(
        "UPDATE employees SET status = 'terminated', termination_date = ?",
        (terminated_on,))
    conn.commit()
    return terminated_on


def _seed_exit_catalog(conn):
    _seed_catalog(conn, code='HR_EXIT_CERT', name='离职证明',
                  requires_approval=1,
                  payload_schema=json.dumps(_EXIT_SCHEMA))
    _seed_document_type(conn, 'exit_certificate')


def test_resolve_terminated_requires_opt_in(request_env):
    _ds, conn, _ctx = request_env
    terminated_on = _make_terminated(conn)

    with pytest.raises(SelfServiceError) as exc:
        resolve_self_context(conn, 1)
    assert exc.value.code == 'SELF_NOT_EMPLOYED'

    ctx = resolve_self_context(conn, 1, allow_terminated=True)
    assert ctx.employment_status == 'terminated'
    assert ctx.termination_date == terminated_on


def test_resolve_terminated_falls_back_to_ended_assignment(request_env):
    _ds, conn, _ctx = request_env
    _make_terminated(conn)
    conn.execute("UPDATE assignment SET status = 'ended'")
    conn.commit()

    ctx = resolve_self_context(conn, 1, allow_terminated=True)

    assert ctx.primary_assignment_id == 31


def test_terminated_catalog_only_exit_cert_available(request_env):
    ds, conn, _ctx = request_env
    _cert_env(conn)
    _seed_exit_catalog(conn)
    _make_terminated(conn)
    ctx = resolve_self_context(conn, 1, allow_terminated=True)

    items = {i['code']: i['available'] for i in list_catalog(ds, ctx)}

    assert items['HR_EXIT_CERT'] is True
    assert items['HR_EMPLOYMENT_CERT'] is False


def test_terminated_submit_other_catalog_rejected(request_env):
    ds, conn, _ctx = request_env
    _cert_env(conn)
    _make_terminated(conn)
    ctx = resolve_self_context(conn, 1, allow_terminated=True)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {'purpose': 'employment'})

    assert exc.value.code == 'SELF_EXIT_ONLY_CERT'
    assert exc.value.status_code == 422


def test_terminated_exit_cert_submit_accepts(request_env):
    ds, conn, _ctx = request_env
    _seed_exit_catalog(conn)
    _make_terminated(conn)
    ctx = resolve_self_context(conn, 1, allow_terminated=True)

    result = submit_request(
        ds, ctx, 'HR_EXIT_CERT', {'purpose': 'job hunting'})

    assert result['status'] == 'submitted'
    row = conn.execute(
        """
        SELECT payload_json FROM self_service_request_payloads p
        JOIN service_request_lines l ON l.id = p.request_line_id
        WHERE l.request_id = ?
        """, (result['request_id'],)).fetchone()
    assert json.loads(row[0]) == {'language': 'zh', 'purpose': 'job hunting'}


def test_exit_cert_rejected_for_active_employee(request_env):
    ds, conn, ctx = request_env
    _seed_exit_catalog(conn)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EXIT_CERT', {'purpose': 'job hunting'})

    assert exc.value.code == 'SELF_EXIT_REQUIRES_TERMINATED'
    assert exc.value.status_code == 422


def test_exit_window_exceeded(request_env):
    ds, conn, _ctx = request_env
    _seed_exit_catalog(conn)
    _make_terminated(conn, days_ago=500)
    ctx = resolve_self_context(conn, 1, allow_terminated=True)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EXIT_CERT', {'purpose': 'job hunting'})

    assert exc.value.code == 'SELF_EXIT_WINDOW_EXCEEDED'
    assert exc.value.status_code == 422


def test_exit_window_zero_closes_submit(request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess

    ds, conn, _ctx = request_env
    _seed_exit_catalog(conn)
    _make_terminated(conn)
    ctx = resolve_self_context(conn, 1, allow_terminated=True)
    monkeypatch.setattr(ess, '_exit_window_days', lambda _ds: 0)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_EXIT_CERT', {'purpose': 'job hunting'})

    assert exc.value.code == 'SELF_EXIT_WINDOW_CLOSED'
    assert exc.value.status_code == 422


# ---------------------------------------------------------------------------
# T8: 证明履约 _fulfill_certificate（§4.4 / K7 / K18 / K21 / K23）
# ---------------------------------------------------------------------------

def _seed_org(conn, org_id=9, name='某某科技有限公司', code='ORG9'):
    conn.execute(
        'INSERT INTO orgs (id, code, name, tenant_id) VALUES (?, ?, ?, 1)',
        (org_id, code, name))
    conn.commit()


def _approve_request(conn, request_id, status='approved'):
    conn.execute('UPDATE service_requests SET status = ? WHERE id = ?',
                 (status, request_id))
    conn.commit()


def _documents(conn):
    cursor = conn.execute(
        """
        SELECT person_id, document_type_code, document_no, issue_date,
               expiry_date, issuing_authority, document_ref, status,
               verify_code, template_code, source_request_id,
               issued_for_purpose
        FROM person_documents ORDER BY id
        """)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _payload_result_ref(conn):
    return conn.execute(
        'SELECT result_ref FROM self_service_request_payloads').fetchone()[0]


def _artifact(key):
    from meta.services.attachment_storage import get_storage

    return get_storage().read_all(key)


def test_fulfill_employment_certificate_writes_snapshot(request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess

    ds, conn, ctx = request_env
    _seed_org(conn)
    _cert_env(conn, name='在职证明', number_prefix='EC', validity_months=1,
              template_code='employment_certificate.v1')
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')

    submitted = submit_request(
        ds, ctx, 'HR_EMPLOYMENT_CERT', {'purpose': 'employment'})
    _approve_request(conn, submitted['request_id'])
    result = fulfill_request(
        ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    assert result['status'] == 'completed'
    assert result['target_rows_written'] == 1

    rows = _documents(conn)
    assert len(rows) == 1
    doc = rows[0]
    assert doc['person_id'] == 101
    assert doc['document_type_code'] == 'employment_certificate'
    # 编号 = {number_prefix}-{request_no}
    assert doc['document_no'] == 'EC-' + submitted['request_no']
    assert doc['issue_date'] == '2026-01-31'
    # 有效期 1 个月：1/31 → 2/28（非闰年月末夹取）
    assert doc['expiry_date'] == '2026-02-28'
    assert doc['issuing_authority'] == '某某科技有限公司'
    assert doc['status'] == 'active'
    # 核验码：Crockford Base32 16 位
    assert len(doc['verify_code']) == 16
    # 快照列（K23）：模板键 + 版本号（code@version），来自已发布 print_templates
    assert doc['template_code'] == 'employment_certificate.v1.zh@1'
    assert doc['source_request_id'] == submitted['request_id']
    assert doc['issued_for_purpose'] == 'employment'
    # K21：证明类只写 source_request_id，result_ref 必须为 NULL
    assert _payload_result_ref(conn) is None


def test_fulfill_certificate_is_idempotent_and_artifact_is_stable(
        request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess

    ds, conn, ctx = request_env
    _seed_org(conn)
    _cert_env(conn, name='在职证明', number_prefix='EC', validity_months=1,
              template_code='employment_certificate.v1')
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')

    submitted = submit_request(
        ds, ctx, 'HR_EMPLOYMENT_CERT', {'purpose': 'employment'})
    _approve_request(conn, submitted['request_id'])
    fulfill_request(ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    doc = _documents(conn)[0]
    html = _artifact(doc['document_ref'])
    text = html.decode('utf-8')
    # 正文片段无 doctype，成品文档由 print_renderer 统一组装且仅一份
    assert html.startswith(b'<!DOCTYPE html>')
    assert html.count(b'<!DOCTYPE html>') == 1
    # 抬头 / 签发机构 / 核验信息均进入制品
    assert '张三' in text
    assert '某某科技有限公司' in text
    assert doc['verify_code'] in text
    assert 'https://hr.example.com/verify/' + doc['verify_code'] in text
    # 水印渲染期派生（K7）：只在制品 HTML，不落库
    assert '张三 · 2026-01-31 · employment' in text
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(person_documents)').fetchall()}
    assert 'watermark_text' not in columns
    # 二次下载字节一致
    assert _artifact(doc['document_ref']) == html

    # 幂等键 = source_request_id：重复履约不新增文档、不覆盖既有制品
    _approve_request(conn, submitted['request_id'])
    again = fulfill_request(
        ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    assert again['status'] == 'completed'
    assert again['target_rows_written'] == 0
    rows = _documents(conn)
    assert len(rows) == 1
    assert rows[0]['document_ref'] == doc['document_ref']


def test_fulfill_exit_certificate_has_no_expiry(request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess

    ds, conn, _ctx = request_env
    _seed_org(conn)
    _seed_catalog(conn, code='HR_EXIT_CERT', name='离职证明',
                  requires_approval=1,
                  payload_schema=json.dumps(_EXIT_SCHEMA))
    _seed_document_type(conn, 'exit_certificate', name='离职证明',
                        number_prefix='EXIT', validity_months=None,
                        template_code='exit_certificate.v1')
    _seed_enum_values(conn, 'cert_purpose', ['job_hunting'])
    terminated_on = _make_terminated(conn)
    ctx = resolve_self_context(conn, 1, allow_terminated=True)
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')

    submitted = submit_request(
        ds, ctx, 'HR_EXIT_CERT', {'purpose': 'job_hunting'})
    _approve_request(conn, submitted['request_id'])
    fulfill_request(ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    doc = _documents(conn)[0]
    assert doc['document_type_code'] == 'exit_certificate'
    assert doc['document_no'] == 'EXIT-' + submitted['request_no']
    # validity_months 为空 → 长期有效，不写过期日
    assert doc['expiry_date'] is None
    text = _artifact(doc['document_ref']).decode('utf-8')
    assert terminated_on in text


def test_fulfill_certificate_refuses_without_verify_base_url(
        request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess

    ds, conn, ctx = request_env
    _seed_org(conn)
    _cert_env(conn, name='在职证明', number_prefix='EC', validity_months=1,
              template_code='employment_certificate.v1')
    monkeypatch.setattr(ess, '_verify_base_url', lambda _ds: '')

    submitted = submit_request(
        ds, ctx, 'HR_EMPLOYMENT_CERT', {'purpose': 'employment'})
    _approve_request(conn, submitted['request_id'])

    with pytest.raises(SelfServiceError) as exc:
        fulfill_request(ds, submitted['request_id'])

    assert exc.value.code == 'SELF_VERIFY_BASE_URL_MISSING'
    assert exc.value.status_code == 500
    # fail-closed：未出证、未写文档、申请仍停在 approved
    assert conn.execute(
        'SELECT COUNT(*) FROM person_documents').fetchone()[0] == 0
    assert conn.execute(
        'SELECT status FROM service_requests WHERE id = ?',
        (submitted['request_id'],)).fetchone()[0] == 'approved'


# ---------------------------------------------------------------------------
# T13: 证明模板入库接线（P1-K18 / Q8）
# ---------------------------------------------------------------------------

def _submit_employment_and_approve(ds, conn, ctx):
    submitted = submit_request(
        ds, ctx, 'HR_EMPLOYMENT_CERT', {'purpose': 'employment'})
    _approve_request(conn, submitted['request_id'])
    return submitted


def _employment_template():
    from meta.services import print_repository as print_repo

    return print_repo.find_template(
        'person_document', 'employment_certificate', 'employment_certificate.v1.zh')


def test_default_templates_seed_is_idempotent(request_env):
    from meta.services.certificate_templates import ensure_default_templates

    ds, conn, _ctx = request_env
    before = conn.execute(
        'SELECT COUNT(*) FROM print_templates').fetchone()[0]
    # 夹具已首装 6 条（3 类型 × 中英）；重复调用不新增、不覆盖
    assert ensure_default_templates(ds) == 0
    assert conn.execute(
        'SELECT COUNT(*) FROM print_templates').fetchone()[0] == before
    row = _employment_template()
    assert row['status'] == 'active'
    assert row['scope_type'] == 'system'


def test_fulfill_certificate_uses_latest_published_version(
        request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess
    from meta.services import print_template_service as template_service

    ds, conn, ctx = request_env
    _seed_org(conn)
    _cert_env(conn, name='在职证明', number_prefix='EC', validity_months=1,
              template_code='employment_certificate.v1')
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')

    active = _employment_template()
    draft = template_service.create_version(int(active['id']))
    template_service.update_draft(
        int(draft['id']), draft['name'],
        str(draft['html']).replace('在职证明', '在职证明（第二版）'),
        css=str(draft['css'] or ''))
    template_service.publish_template(int(draft['id']))

    submitted = _submit_employment_and_approve(ds, conn, ctx)
    fulfill_request(ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    doc = _documents(conn)[0]
    # 快照记 code@version，可追溯所用版本
    assert doc['template_code'] == 'employment_certificate.v1.zh@2'
    text = _artifact(doc['document_ref']).decode('utf-8')
    assert '在职证明（第二版）' in text


def test_fulfill_certificate_missing_template_fails_closed(
        request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess

    ds, conn, ctx = request_env
    _seed_org(conn)
    _cert_env(conn, name='在职证明', number_prefix='EC', validity_months=1,
              template_code='employment_certificate.v1')
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')
    conn.execute(
        "DELETE FROM print_templates WHERE bo_code = 'person_document' "
        "AND type_code = 'employment_certificate'")
    conn.commit()

    submitted = _submit_employment_and_approve(ds, conn, ctx)
    with pytest.raises(SelfServiceError) as exc:
        fulfill_request(ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    assert exc.value.code == 'SELF_CERT_TEMPLATE_MISSING'
    assert conn.execute(
        'SELECT COUNT(*) FROM person_documents').fetchone()[0] == 0


def test_fulfill_certificate_refuses_unpublished_draft(
        request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess
    from meta.services import print_template_service as template_service

    ds, conn, ctx = request_env
    _seed_org(conn)
    _cert_env(conn, name='在职证明', number_prefix='EC', validity_months=1,
              template_code='employment_certificate.v1')
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')
    # 新版本仅 draft：最高版本未发布即 fail-closed，不回退旧版本
    template_service.create_version(int(_employment_template()['id']))

    submitted = _submit_employment_and_approve(ds, conn, ctx)
    with pytest.raises(SelfServiceError) as exc:
        fulfill_request(ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    assert exc.value.code == 'SELF_CERT_TEMPLATE_MISSING'
    assert conn.execute(
        'SELECT COUNT(*) FROM person_documents').fetchone()[0] == 0

_RENEWAL_SCHEMA = {
    'version': 1,
    'fields': [
        {'key': 'holding_id', 'label': '资质记录', 'type': 'ref',
         'required': True},
        {'key': 'certificate_no', 'label': '证书编号', 'type': 'string',
         'max_length': 128},
        {'key': 'issue_date', 'label': '发证日期', 'type': 'date',
         'required': True},
        {'key': 'expiry_date', 'label': '到期日期', 'type': 'date',
         'required': True},
        {'key': 'level', 'label': '等级', 'type': 'string', 'max_length': 32},
        {
            'key': 'evidence_ref', 'label': '证据文件', 'type': 'string',
            'required': True, 'max_length': 256,
            'pattern': (r'^(?:(?:attachments|tenants/\d+/attachments)/'
                        r'\d{4}/\d{2}/[0-9a-f]{2}/[0-9a-f]{64}'
                        r'|self/\d+/\d+/\d{6}/[0-9a-f]{32}\.'
                        r'(?:pdf|jpg|jpeg|png))$'),
        },
    ],
}

_EVIDENCE_REF = 'attachments/2026/12/ab/' + 'a' * 64
_SELF_EVIDENCE_REF = 'self/1/101/202612/' + 'b' * 32 + '.pdf'
_FOREIGN_EVIDENCE_REF = 'self/1/999/202612/' + 'b' * 32 + '.pdf'


def _seed_holding(conn, holding_id=41, *, party_id=101,
                  qualification_code='PMP', certificate_no='OLD-1',
                  level='senior', issue_date='2022-01-01',
                  expiry_date='2025-01-01', status='valid',
                  verification_status='verified', tenant_id=1):
    conn.execute(
        """
        INSERT INTO qualification_holdings (
            id, holder_party_id, holder_ref_id, qualification_code,
            certificate_no, level, issue_date, expiry_date, status,
            verification_status, tenant_id
        ) VALUES (?, ?, 21, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (holding_id, party_id, qualification_code, certificate_no, level,
         issue_date, expiry_date, status, verification_status, tenant_id))
    conn.commit()


def _seed_qualification_def(conn, code='PMP', name='项目管理专业人士',
                            tenant_id=1):
    conn.execute(
        'INSERT INTO qualification_defs (code, name, tenant_id) '
        'VALUES (?, ?, ?)', (code, name, tenant_id))
    conn.commit()


def _renewal_env(conn):
    _seed_catalog(conn, code='HR_QUALIFICATION_RENEWAL', name='资质续期',
                  requires_approval=1,
                  payload_schema=json.dumps(_RENEWAL_SCHEMA))


def _holding_rows(conn):
    cursor = conn.execute(
        """
        SELECT id, holder_party_id, holder_ref_id, qualification_code,
               certificate_no, level, issue_date, expiry_date, status,
               verification_status, verification_source, next_review_date,
               source
        FROM qualification_holdings ORDER BY id
        """)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _renewal_payload(**overrides):
    payload = {
        'holding_id': 41,
        'certificate_no': 'NEW-1',
        'issue_date': '2026-01-01',
        'expiry_date': '2031-01-01',
        'level': 'senior',
        'evidence_ref': _EVIDENCE_REF,
    }
    payload.update(overrides)
    return payload


def test_fulfill_qualification_renewal_creates_unverified_holding(
        request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn)

    submitted = submit_request(
        ds, ctx, 'HR_QUALIFICATION_RENEWAL', _renewal_payload())
    _approve_request(conn, submitted['request_id'])
    result = fulfill_request(ds, submitted['request_id'])

    assert result['status'] == 'completed'
    assert result['target_rows_written'] == 1
    rows = _holding_rows(conn)
    assert len(rows) == 2
    old, new = rows
    # 旧行只读不改（§4.5）
    assert old['status'] == 'valid'
    assert old['expiry_date'] == '2025-01-01'
    assert old['verification_status'] == 'verified'
    # 新行：待核验 + self_report + 复核日 = 到期日
    assert new['holder_party_id'] == 101
    assert new['holder_ref_id'] == 21
    assert new['qualification_code'] == 'PMP'
    assert new['certificate_no'] == 'NEW-1'
    assert new['level'] == 'senior'
    assert new['issue_date'] == '2026-01-01'
    assert new['expiry_date'] == '2031-01-01'
    assert new['status'] == 'unverified'
    assert new['verification_status'] == 'pending'
    assert new['verification_source'] == 'self'
    assert new['source'] == 'self_report'
    assert new['next_review_date'] == '2031-01-01'

    evidence = conn.execute(
        'SELECT holding_id, evidence_type, document_ref '
        'FROM qualification_evidences').fetchall()
    assert evidence == [(new['id'], 'certificate_scan', _EVIDENCE_REF)]
    assert conn.execute(
        'SELECT result_ref FROM self_service_request_payloads').fetchone()[0] \
        == 'qualification_holding:%d' % new['id']


def test_fulfill_qualification_renewal_is_idempotent(request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn)

    submitted = submit_request(
        ds, ctx, 'HR_QUALIFICATION_RENEWAL', _renewal_payload())
    _approve_request(conn, submitted['request_id'])
    fulfill_request(ds, submitted['request_id'])

    _approve_request(conn, submitted['request_id'])
    again = fulfill_request(ds, submitted['request_id'])

    assert again['status'] == 'completed'
    assert again['target_rows_written'] == 0
    assert len(_holding_rows(conn)) == 2
    assert conn.execute(
        'SELECT COUNT(*) FROM qualification_evidences').fetchone()[0] == 1


def test_submit_renewal_rejects_foreign_holding_with_403(request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn, party_id=999)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_QUALIFICATION_RENEWAL', _renewal_payload())

    assert exc.value.code == 'SELF_QUALIFICATION_FORBIDDEN'
    assert exc.value.status_code == 403
    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0
    assert len(_holding_rows(conn)) == 1


def test_submit_renewal_rejects_invalid_dates(request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn)

    cases = (
        ({'expiry_date': '2026-01-01'}, 'SELF_INVALID_DATE_RANGE'),
        ({'issue_date': '2021-01-01'}, 'SELF_INVALID_ISSUE_DATE'),
    )
    for overrides, code in cases:
        with pytest.raises(SelfServiceError) as exc:
            submit_request(
                ds, ctx, 'HR_QUALIFICATION_RENEWAL',
                _renewal_payload(**overrides))
        assert exc.value.code == code
        assert exc.value.status_code == 422

    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0
    assert len(_holding_rows(conn)) == 1


def test_submit_renewal_rejects_duplicate_holding(request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(
            ds, ctx, 'HR_QUALIFICATION_RENEWAL',
            _renewal_payload(issue_date='2022-01-01', expiry_date='2027-01-01'))

    assert exc.value.code == 'SELF_QUALIFICATION_DUPLICATE'
    assert exc.value.status_code == 422
    assert len(_holding_rows(conn)) == 1


def test_submit_renewal_accepts_self_evidence_ref(request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn)

    submitted = submit_request(
        ds, ctx, 'HR_QUALIFICATION_RENEWAL',
        _renewal_payload(evidence_ref=_SELF_EVIDENCE_REF))

    assert submitted['request_id']
    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 1


def test_submit_renewal_rejects_foreign_evidence_ref(request_env):
    ds, conn, ctx = request_env
    _renewal_env(conn)
    _seed_holding(conn)

    with pytest.raises(SelfServiceError) as exc:
        submit_request(
            ds, ctx, 'HR_QUALIFICATION_RENEWAL',
            _renewal_payload(evidence_ref=_FOREIGN_EVIDENCE_REF))

    assert exc.value.code == 'SELF_EVIDENCE_FORBIDDEN'
    assert exc.value.status_code == 422
    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0


def test_list_qualifications_returns_name_and_days_to_expiry(request_env):
    ds, conn, ctx = request_env
    _seed_qualification_def(conn)
    expires_on = date.today() + timedelta(days=30)
    _seed_holding(conn, issue_date='2020-01-01',
                  expiry_date=expires_on.isoformat())

    items = list_qualifications(ds, ctx)

    assert len(items) == 1
    assert items[0]['qualification_code'] == 'PMP'
    assert items[0]['name'] == '项目管理专业人士'
    assert items[0]['issue_date'] == '2020-01-01'
    assert items[0]['expiry_date'] == expires_on.isoformat()
    assert items[0]['days_to_expiry'] == 30
    # 离职上下文返回空列表（§4.2）
    assert list_qualifications(
        ds, replace(ctx, employment_status='terminated')) == []


# ---------------------------------------------------------------------------
# T12: 收入数据源端口（P1-K13 / §4.6）与 fail-closed
# ---------------------------------------------------------------------------

_INCOME_SCHEMA = {
    'version': 1,
    'fields': [
        {'key': 'period_start', 'label': '收入区间起', 'type': 'date',
         'required': True},
        {'key': 'period_end', 'label': '收入区间止', 'type': 'date',
         'required': True},
        {'key': 'purpose', 'label': '用途', 'type': 'string', 'required': True},
        {'key': 'language', 'label': '语言', 'type': 'enum',
         'enum': ['zh', 'en'], 'default': 'zh'},
    ],
}


class _StubIncomeProvider:
    """测试替身：模拟已接入的收入数据源。"""

    name = 'stub'

    def __init__(self, statement):
        self._statement = statement

    def is_available(self):
        return True

    def fetch(self, ds, *, party_id, period_start, period_end):
        return self._statement


def _income_env(conn, **document_type):
    _seed_catalog(conn, code='HR_INCOME_CERT', name='收入证明',
                  requires_approval=1,
                  payload_schema=json.dumps(_INCOME_SCHEMA))
    params = dict(name='收入证明', number_prefix='INC', validity_months=1,
                  template_code='income_certificate.v1')
    params.update(document_type)
    _seed_document_type(conn, 'income_certificate', **params)


def _income_payload(**overrides):
    payload = {
        'period_start': '2026-01-01',
        'period_end': '2026-03-31',
        'purpose': 'visa',
    }
    payload.update(overrides)
    return payload


def test_none_income_provider_is_unavailable_and_returns_none():
    from meta.services.income_statement_provider import NoneIncomeProvider

    provider = NoneIncomeProvider()
    assert provider.name == 'none'
    assert provider.is_available() is False
    assert provider.fetch(
        None, party_id=101, period_start='2026-01-01',
        period_end='2026-03-31') is None


def test_income_provider_unknown_value_fails_closed(monkeypatch):
    from meta.services import income_statement_provider as isp

    monkeypatch.setattr(
        'meta.core.parameter_reader.read_parameter',
        lambda _ds, _key, default=None: 'bogus')
    provider = isp.get_income_provider(None)
    assert provider.name == 'none'
    assert provider.is_available() is False


def test_income_catalog_unavailable_when_provider_none(request_env):
    ds, conn, ctx = request_env
    _income_env(conn)

    item = {i['code']: i for i in list_catalog(ds, ctx)}['HR_INCOME_CERT']
    assert item['available'] is False

    with pytest.raises(SelfServiceError) as exc:
        submit_request(ds, ctx, 'HR_INCOME_CERT', _income_payload())

    assert exc.value.code == 'SELF_CATALOG_UNAVAILABLE'
    assert exc.value.status_code == 422
    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0


def test_income_period_rules_rejected_at_submit(request_env, monkeypatch):
    from meta.services.income_statement_provider import IncomeStatement

    ds, conn, ctx = request_env
    _income_env(conn)
    statement = IncomeStatement('2026-01-01', '2026-03-31', 3, 'CNY',
                                '20000.00')
    monkeypatch.setattr(
        'meta.services.income_statement_provider.get_income_provider',
        lambda _ds: _StubIncomeProvider(statement))

    cases = (
        ({'period_start': '2026-03-31', 'period_end': '2026-01-01'},
         'SELF_PERIOD_INVALID'),
        ({'period_start': '2025-01-01', 'period_end': '2026-03-01'},
         'SELF_PERIOD_TOO_LONG'),
        ({'period_start': '2099-01-01', 'period_end': '2099-02-01'},
         'SELF_PERIOD_FUTURE'),
    )
    for overrides, code in cases:
        with pytest.raises(SelfServiceError) as exc:
            submit_request(ds, ctx, 'HR_INCOME_CERT',
                           _income_payload(**overrides))
        assert exc.value.code == code
        assert exc.value.status_code == 422

    assert conn.execute(
        'SELECT COUNT(*) FROM service_requests').fetchone()[0] == 0


def test_income_amount_rendered_but_never_persisted(request_env, monkeypatch):
    from meta.services import employee_self_service_service as ess
    from meta.services.income_statement_provider import IncomeStatement

    ds, conn, ctx = request_env
    _seed_org(conn)
    _income_env(conn)
    statement = IncomeStatement('2026-01-01', '2026-03-31', 3, 'CNY',
                                '20000.00')
    monkeypatch.setattr(
        'meta.services.income_statement_provider.get_income_provider',
        lambda _ds: _StubIncomeProvider(statement))
    monkeypatch.setattr(
        ess, '_verify_base_url', lambda _ds: 'https://hr.example.com')

    submitted = submit_request(ds, ctx, 'HR_INCOME_CERT', _income_payload())
    assert submitted['status'] == 'submitted'

    payload_json = conn.execute(
        'SELECT payload_json FROM self_service_request_payloads').fetchone()[0]
    assert '20000' not in payload_json
    assert 'CNY' not in payload_json

    _approve_request(conn, submitted['request_id'])
    fulfill_request(ds, submitted['request_id'], approved_at=date(2026, 1, 31))

    doc = _documents(conn)[0]
    assert doc['document_type_code'] == 'income_certificate'
    text = _artifact(doc['document_ref']).decode('utf-8')
    # 金额由渲染层按 money 类型格式化（千分位两位小数），且不落库
    assert 'CNY 20,000.00' in text
    assert '共 3 个月' in text
    # 金额不落库：payload 与 person_documents 均不含金额字段
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(person_documents)').fetchall()}
    assert 'monthly_taxable_amount' not in columns
    assert conn.execute(
        'SELECT COUNT(*) FROM person_documents').fetchone()[0] == 1