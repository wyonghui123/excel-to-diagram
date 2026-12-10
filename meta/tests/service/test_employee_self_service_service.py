# -*- coding: utf-8 -*-
"""员工自助门户只读服务测试（T3a）

覆盖: 身份解析 403/403/409/正常、profile_snapshot SQL 预算、L2/L3 分级、租户隔离。
"""
# ALLOW_RAW_SQL: 本测试用隔离临时库直接建表与造数，验证服务层只读 SQL 的作用域与条数。

import sqlite3
from contextlib import contextmanager

import pytest

from meta.services import compliance_record_service
from meta.services.employee_self_service_service import (
    SelfServiceError,
    cancel_request,
    fulfill_request,
    profile_snapshot,
    resolve_self_context,
    submit_request,
)

pytestmark = pytest.mark.unit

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
        qualification_code VARCHAR(64) NOT NULL,
        certificate_no VARCHAR(128),
        level VARCHAR(32),
        issue_date DATETIME NOT NULL,
        expiry_date DATETIME,
        status VARCHAR(16) DEFAULT 'unverified',
        verification_status VARCHAR(16) DEFAULT 'not_verified',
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
                   org_id=9, primary_count=1, employee_status='active'):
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
            hire_date, manager_employee_id, tenant_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (21, 'E0001', '张三', 11, user_id, org_id, 5, '工程师', 'P5',
         'full_time', employee_status, '2020-01-01', 99, tenant_id))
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

    # L1: 本人联系方式明文
    assert snapshot['contacts'][0]['value'] == '13900002222'
    assert snapshot['profile']['mobile'] == '13800001234'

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

    assert len(snapshot['contacts']) == 1
    assert len(snapshot['dependents']) == 1
    assert len(snapshot['identifications']) == 1
    assert len(snapshot['qualifications']) == 1


# ---------------------------------------------------------------------------
# T3b: 提交 / 撤销 / 履约
# ---------------------------------------------------------------------------

from datetime import date, timedelta  # noqa: E402

from meta.services.self_service_handlers import (  # noqa: E402
    DOC_TYPE_EMPLOYMENT_CERTIFICATE,
)

_REQUEST_SCHEMA = (
    """
    CREATE TABLE orgs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(50) NOT NULL,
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
        description TEXT,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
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
        uid TEXT(40)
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
    from meta.services import attachment_storage
    from meta.services.approval_task_service import ApprovalTaskService

    if not registry._initialized:
        register_from_directory(get_yaml_schema_dir())

    conn = sqlite3.connect(str(tmp_path / 'request.db'))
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
    yield ds, conn, ctx
    conn.close()


def _seed_catalog(conn, *, code, name='服务目录项', requires_approval=0,
                  provider_org_id=55, status='active', tenant_id=1):
    conn.execute(
        """
        INSERT INTO service_catalog_items (
            code, name, status, default_priority, default_provider_org_id,
            requires_approval, tenant_id
        ) VALUES (?, ?, ?, 'medium', ?, ?, ?)
        """,
        (code, name, status, provider_org_id, requires_approval, tenant_id))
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


def test_employment_certificate_writes_person_document(request_env):
    ds, conn, ctx = request_env
    _seed_catalog(conn, code='HR_EMPLOYMENT_CERT', requires_approval=0)

    result = submit_request(ds, ctx, 'HR_EMPLOYMENT_CERT', {})

    assert result['status'] == 'completed'
    document = conn.execute(
        """
        SELECT person_id, document_type_code, document_ref, status
        FROM person_documents
        """).fetchone()
    assert document[0] == 101
    assert document[1] == DOC_TYPE_EMPLOYMENT_CERTIFICATE
    assert document[2]
    assert document[3] == 'active'