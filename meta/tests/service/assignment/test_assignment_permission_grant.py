# -*- coding: utf-8 -*-
"""任职临时授权 BO 与服务（Q13 M3-2b）回归测试。

覆盖:
  · YAML 契约：字段必填、索引、权限码声明、租户表登记、生成 DDL；
  · v479 迁移：grant / revoke 权限码、幂等、verify、rollback；
  · 服务语义：授予 / 重复拒绝 / 过期拒绝 / 非 primary 拒绝 / 撤销幂等 /
    有效列表隐藏过期 / 租户隔离 / 审计含 approved_by + reason；
  · 权限门：无码拒绝（API 映射 403）、有码放行。
"""

import pathlib
import sqlite3
from datetime import datetime, timedelta

import pytest

pytestmark = pytest.mark.unit

from meta.core.tenant_tables_generated import SCHEMA_TENANT_TABLES
from meta.core.yaml_loader import load_yaml_file
from meta.migrations import v479__assignment_permission_grant as v479
from meta.services.assignment_permission_grant_service import (
    AssignmentPermissionGrantError,
    AssignmentPermissionGrantService,
)
from meta.tests.factories import _hcm_helpers

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[3] / 'schemas'
TABLE = 'assignment_permission_grant'

BASE_SCHEMA = """
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER,
    permission_code TEXT,
    permission_id INTEGER,
    granted INTEGER,
    created_at TEXT
);
"""


def _load(name):
    return load_yaml_file(str(SCHEMA_DIR / name))


def _generated_table_ddl() -> str:
    sql = (SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    marker = 'CREATE TABLE IF NOT EXISTS assignment_permission_grant ('
    start = sql.index(marker)
    return sql[start:sql.index('\n)', start) + 2]


class _AuditSpy:
    def __init__(self):
        self.calls = []

    def log(self, **kwargs):
        self.calls.append(kwargs)
        return True


@pytest.fixture
def ds():
    conn = _hcm_helpers.connect()
    _hcm_helpers.create_assignment_grant_schema(conn, with_tenant=True)
    _hcm_helpers.seed(conn, 'assignment', [
        {'id': 11, 'is_primary': 1, 'tenant_id': 1},
        {'id': 12, 'is_primary': 0, 'tenant_id': 1},
        {'id': 21, 'is_primary': 1, 'tenant_id': 2},
    ])
    _hcm_helpers.seed(conn, 'permission_sets', [
        {'id': 100, 'code': 'PS100', 'name': '权限集100', 'tenant_id': 1},
        {'id': 200, 'code': 'PS200', 'name': '权限集200', 'tenant_id': 2},
    ])
    conn.commit()
    yield conn
    conn.close()


# ---------------------------------------------------------------- YAML 契约
def test_schema_contract():
    obj = _load('assignment_permission_grant.yaml')
    assert obj is not None
    assert obj.table_name == TABLE

    fields = {f.id: f for f in obj.fields}
    for required in ('assignment_id', 'permission_set_id', 'expires_at',
                     'reason', 'approved_by'):
        assert required in fields, f'缺字段 {required}'
        assert getattr(fields[required], 'required', False), f'{required} 必须必填'
    # audit_aspect 在 schema_generator 阶段注入 created_by
    assert 'created_by' in _generated_table_ddl()

    index_names = {getattr(idx, 'name', None) for idx in (obj.indexes or [])}
    assert 'idx_assignment_permission_grant_assignment_set' in index_names
    assert 'idx_assignment_permission_grant_expires_at' in index_names

    perms = (obj.authorization or {}).get('permissions') or {}
    assert perms.get('create') == 'assignment_permission_grant:grant'
    assert perms.get('read') == 'assignment_permission_grant:grant'
    assert perms.get('delete') == 'assignment_permission_grant:revoke'


def test_tenant_table_registered():
    assert TABLE in SCHEMA_TENANT_TABLES


def test_generated_indexes_present():
    sql = (SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    assert ('CREATE INDEX IF NOT EXISTS idx_assignment_permission_grant_assignment_set '
            'ON assignment_permission_grant(assignment_id, permission_set_id)') in sql
    assert ('CREATE INDEX IF NOT EXISTS idx_assignment_permission_grant_expires_at '
            'ON assignment_permission_grant(expires_at)') in sql


# ---------------------------------------------------------------- v479 迁移
def _build_migration_db(tmp_path):
    db = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db))
    conn.executescript(BASE_SCHEMA)
    conn.commit()
    conn.close()
    return db


def test_migration_seeds_permission_codes(tmp_path):
    db = _build_migration_db(tmp_path)
    assert v479.migrate(db) is True
    assert v479.migrate(db) is True  # 幂等
    assert v479.verify(db) is True

    conn = sqlite3.connect(str(db))
    try:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions WHERE resource_type = ?',
            (v479.SCOPE_BO,)).fetchall()}
    finally:
        conn.close()
    assert codes == {code for code, _n, _r, _a in v479.PERMISSIONS}
    assert codes == {'assignment_permission_grant:grant',
                     'assignment_permission_grant:revoke'}


def test_migration_rollback_removes_codes(tmp_path):
    db = _build_migration_db(tmp_path)
    assert v479.migrate(db) is True
    assert v479.rollback(db) is True

    conn = sqlite3.connect(str(db))
    try:
        count = conn.execute(
            'SELECT COUNT(*) FROM permissions WHERE resource_type = ?',
            (v479.SCOPE_BO,)).fetchone()[0]
    finally:
        conn.close()
    assert count == 0


# ---------------------------------------------------------------- 服务语义
def test_grant_and_list_active(ds):
    service = AssignmentPermissionGrantService(ds, audit_service=_AuditSpy())
    expires = datetime.now() + timedelta(days=7)
    row = service.grant(11, 100, '项目代理授权', 'lead_001', expires, tenant_id=1)
    assert row['id'] and row['assignment_id'] == 11
    assert row['permission_set_id'] == 100 and row['approved_by'] == 'lead_001'

    active = service.list_active(11, as_of=datetime.now(), tenant_id=1)
    assert [(r['permission_set_id'], r['reason']) for r in active] == [
        (100, '项目代理授权')]

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(11, 100, '重复授权', 'lead_001', expires, tenant_id=1)
    assert exc.value.code == 'duplicate_active'


def test_grant_rejects_invalid_inputs(ds):
    service = AssignmentPermissionGrantService(ds, audit_service=_AuditSpy())
    past = datetime.now() - timedelta(minutes=1)
    future = datetime.now() + timedelta(days=1)

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(11, 100, '过期授权', 'lead_001', past, tenant_id=1)
    assert exc.value.code == 'expires_at_not_future'

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(999, 100, '任职不存在', 'lead_001', future, tenant_id=1)
    assert exc.value.code == 'assignment_not_found'

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(12, 100, '非主岗', 'lead_001', future, tenant_id=1)
    assert exc.value.code == 'not_primary_assignment'

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(11, 999, '权限集不存在', 'lead_001', future, tenant_id=1)
    assert exc.value.code == 'permission_set_not_found'

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(11, 100, '', 'lead_001', future, tenant_id=1)
    assert exc.value.code == 'reason_required'

    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(11, 100, '代理授权', '', future, tenant_id=1)
    assert exc.value.code == 'approved_by_required'


def test_list_active_hides_expired_rows(ds):
    _hcm_helpers.seed(ds, TABLE, [{
        'assignment_id': 11, 'permission_set_id': 100, 'reason': '历史授权',
        'approved_by': 'lead_000', 'expires_at': '2000-01-01 00:00:00',
        'tenant_id': 1,
    }])
    ds.commit()
    service = AssignmentPermissionGrantService(ds, audit_service=_AuditSpy())
    assert service.list_active(11, as_of=datetime.now(), tenant_id=1) == []


def test_revoke_deletes_and_audits(ds):
    spy = _AuditSpy()
    service = AssignmentPermissionGrantService(ds, audit_service=spy)
    assert not hasattr(service, 'update'), 'expires_at 不可修改，禁止提供 update'

    expires = datetime.now() + timedelta(days=1)
    operator = {'user_id': 900, 'user_name': 'tester'}
    row = service.grant(11, 100, '临时授权', 'lead_001', expires,
                        tenant_id=1, operator=operator)
    assert service.revoke(row['id'], tenant_id=1, operator=operator) is True
    assert service.revoke(row['id'], tenant_id=1, operator=operator) is False

    actions = [call['action'] for call in spy.calls]
    assert actions == ['create', 'delete']
    assert all(call['user_id'] == 900 for call in spy.calls)
    created = spy.calls[0]['new_data']
    assert created['approved_by'] == 'lead_001'
    assert created['reason'] == '临时授权'
    removed = spy.calls[-1]['old_data']
    assert removed['approved_by'] == 'lead_001'
    assert removed['reason'] == '临时授权'


def test_tenant_isolation(ds):
    service = AssignmentPermissionGrantService(ds, audit_service=_AuditSpy())
    expires = datetime.now() + timedelta(days=1)
    # 任职 21 属于租户 2，在租户 1 下不可见
    with pytest.raises(AssignmentPermissionGrantError) as exc:
        service.grant(21, 100, '跨租户', 'lead_001', expires, tenant_id=1)
    assert exc.value.code == 'assignment_not_found'

    row = service.grant(21, 200, '租户2授权', 'lead_002', expires, tenant_id=2)
    assert service.list_active(21, as_of=datetime.now(), tenant_id=1) == []
    assert len(service.list_active(21, as_of=datetime.now(), tenant_id=2)) == 1
    assert service.revoke(row['id'], tenant_id=1) is False


# ---------------------------------------------------------------- 权限门
def test_permission_gate_denies_without_code():
    from meta.core.permission_gate import evaluate, resolve_required_permission

    _load('assignment_permission_grant.yaml')  # 注册进 registry
    grant_code, source = resolve_required_permission(TABLE, 'crud_create')
    assert (grant_code, source) == ('assignment_permission_grant:grant', 'declared')
    revoke_code, source = resolve_required_permission(TABLE, 'crud_delete')
    assert (revoke_code, source) == ('assignment_permission_grant:revoke', 'declared')

    anonymous = {'user_id': 1, 'permissions': []}
    assert evaluate(anonymous, TABLE, 'crud_create').allowed is False
    assert evaluate(anonymous, TABLE, 'crud_delete').allowed is False

    grantor = {'user_id': 1, 'permissions': [grant_code]}
    assert evaluate(grantor, TABLE, 'crud_create').allowed is True
    assert evaluate(grantor, TABLE, 'crud_delete').allowed is False

    manager = {'user_id': 1, 'permissions': [grant_code, revoke_code]}
    assert evaluate(manager, TABLE, 'crud_create').allowed is True
    assert evaluate(manager, TABLE, 'crud_delete').allowed is True

# --- P2 PG 兼容（批 64）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
