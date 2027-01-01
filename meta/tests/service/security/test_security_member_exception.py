# -*- coding: utf-8 -*-
"""安全成员例外 BO 与服务（Q11 M1-2a / M1-2b）回归测试。

覆盖:
  · YAML 契约：字段必填、到期时间必填、索引、权限码、租户表登记、
    org_scope 豁免登记；
  · v472 迁移：4 条权限码、幂等、verify、rollback；
  · 服务语义：授予 / 重复拒绝 / 过期拒绝 / 撤销幂等 / 有效列表隐藏过期 /
    租户隔离 / 审计含操作人。
"""

import os

# ALLOW_SQLITE_SYNTAX: BASE_SCHEMA 的 AUTOINCREMENT 由兼容连接翻译为 PG IDENTITY，双后端已验证。
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pathlib
from datetime import datetime, timedelta

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.tenant_tables_generated import SCHEMA_TENANT_TABLES
from meta.core.yaml_loader import load_yaml_file
from meta.migrations import v472__security_member_exception as v472
from meta.services.security_member_exception_service import (
    SecurityMemberExceptionError,
    SecurityMemberExceptionService,
)
from meta.tests.factories import _hcm_helpers

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[3] / 'schemas'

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
    """返回 generated_schema.sql 中 security_member_exception 的建表片段。"""
    sql = (SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    marker = 'CREATE TABLE IF NOT EXISTS security_member_exception ('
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
    _hcm_helpers.create_security_exception_schema(conn, with_tenant=True)
    # 生产 schema 中 orgs 是租户表（tenant_tables_generated）；服务 grant 用
    # tenant_exists('orgs', tenant_id=...) 校验组织归属，夹具补齐 tenant_id 列
    conn.execute(
        'ALTER TABLE orgs ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
    _hcm_helpers.seed(conn, 'users', [
        {'id': 101, 'username': 'u101', 'status': 'active', 'tenant_id': 1},
        {'id': 102, 'username': 'u102', 'status': 'active', 'tenant_id': 2},
    ])
    _hcm_helpers.seed(conn, 'orgs', [
        {'id': 10, 'code': 'ORG10', 'name': '组织10', 'tenant_id': 1},
        {'id': 11, 'code': 'ORG11', 'name': '组织11', 'tenant_id': 1},
        {'id': 12, 'code': 'ORG12', 'name': '组织12', 'tenant_id': 2},
    ])
    conn.commit()
    yield conn
    conn.close()


# ---------------------------------------------------------------- YAML 契约
def test_schema_contract():
    obj = _load('security_member_exception.yaml')
    assert obj is not None
    assert obj.table_name == 'security_member_exception'

    fields = {f.id: f for f in obj.fields}
    for required in ('user_id', 'org_id', 'reason', 'expires_at'):
        assert required in fields, f'缺字段 {required}'
        assert getattr(fields[required], 'required', False), f'{required} 必须必填'
    # audit_aspect 在 schema_generator 阶段注入 created_by（见 generated_schema.sql）
    assert 'created_by' in _generated_table_ddl()

    index_names = {getattr(idx, 'name', None) for idx in (obj.indexes or [])}
    assert 'idx_security_member_exception_user_org' in index_names
    assert 'idx_security_member_exception_expires_at' in index_names

    perms = (obj.authorization or {}).get('permissions') or {}
    for action in ('create', 'read', 'update', 'delete'):
        assert perms.get(action) == f'security_member_exception:{action}'


def test_org_scope_exemption_registered():
    with open(SCHEMA_DIR / 'org_scope_exemptions.yaml', encoding='utf-8') as f:
        entries = yaml.safe_load(f).get('exemptions') or []
    matched = [e for e in entries if e.get('object') == 'security_member_exception']
    assert matched, 'security_member_exception 必须登记 org_scope 豁免'
    assert matched[0].get('reason'), '豁免必须写理由'


def test_tenant_table_registered():
    assert 'security_member_exception' in SCHEMA_TENANT_TABLES


# ---------------------------------------------------------------- v472 迁移
def _build_migration_conn(tmp_path):
    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.executescript(BASE_SCHEMA)
    conn.commit()
    return conn


def test_migration_seeds_permission_codes(tmp_path):
    conn = _build_migration_conn(tmp_path)
    try:
        assert v472.migrate_conn(conn) is True
        assert v472.migrate_conn(conn) is True  # 幂等
        assert v472.verify_conn(conn) is True

        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions WHERE resource_type = ?',
            (v472.SCOPE_BO,)).fetchall()}
    finally:
        conn.close()
    assert codes == {code for code, _n, _r, _a in v472.PERMISSIONS}


def test_migration_rollback_removes_codes(tmp_path):
    conn = _build_migration_conn(tmp_path)
    try:
        assert v472.migrate_conn(conn) is True
        assert v472.rollback_conn(conn) is True

        count = conn.execute(
            'SELECT COUNT(*) FROM permissions WHERE resource_type = ?',
            (v472.SCOPE_BO,)).fetchone()[0]
    finally:
        conn.close()
    assert count == 0


# ---------------------------------------------------------------- 服务语义
def test_grant_and_list_active(ds):
    service = SecurityMemberExceptionService(ds, audit_service=_AuditSpy())
    expires = datetime.now() + timedelta(days=7)
    row = service.grant(101, 10, '临时项目授权', expires, tenant_id=1)
    assert row['id'] and row['user_id'] == 101 and row['org_id'] == 10

    active = service.list_active(101, as_of=datetime.now(), tenant_id=1)
    assert [(r['org_id'], r['reason']) for r in active] == [(10, '临时项目授权')]

    with pytest.raises(SecurityMemberExceptionError) as exc:
        service.grant(101, 10, '重复授权', expires, tenant_id=1)
    assert exc.value.code == 'duplicate_active'


def test_grant_rejects_expired_and_missing_refs(ds):
    service = SecurityMemberExceptionService(ds, audit_service=_AuditSpy())
    past = datetime.now() - timedelta(minutes=1)
    with pytest.raises(SecurityMemberExceptionError) as exc:
        service.grant(101, 10, '过期授权', past, tenant_id=1)
    assert exc.value.code == 'expires_at_not_future'

    future = datetime.now() + timedelta(days=1)
    with pytest.raises(SecurityMemberExceptionError) as exc:
        service.grant(999, 10, '用户不存在', future, tenant_id=1)
    assert exc.value.code == 'user_not_found'

    with pytest.raises(SecurityMemberExceptionError) as exc:
        service.grant(101, 999, '组织不存在', future, tenant_id=1)
    assert exc.value.code == 'org_not_found'

    with pytest.raises(SecurityMemberExceptionError) as exc:
        service.grant(101, 10, '', future, tenant_id=1)
    assert exc.value.code == 'reason_required'


def test_list_active_hides_expired_rows(ds):
    _hcm_helpers.seed(ds, 'security_member_exception', [{
        'user_id': 101, 'org_id': 11, 'reason': '历史例外',
        'expires_at': '2000-01-01 00:00:00', 'tenant_id': 1,
    }])
    ds.commit()
    service = SecurityMemberExceptionService(ds, audit_service=_AuditSpy())
    assert service.list_active(101, as_of=datetime.now(), tenant_id=1) == []


def test_revoke_idempotent_and_audit_operator(ds):
    spy = _AuditSpy()
    service = SecurityMemberExceptionService(ds, audit_service=spy)
    expires = datetime.now() + timedelta(days=1)
    operator = {'user_id': 900, 'user_name': 'tester'}
    row = service.grant(101, 10, '临时授权', expires, tenant_id=1,
                        operator=operator)
    assert service.revoke(row['id'], tenant_id=1, operator=operator) is True
    assert service.revoke(row['id'], tenant_id=1, operator=operator) is False

    actions = [call['action'] for call in spy.calls]
    assert actions == ['create', 'delete']
    assert all(call['user_id'] == 900 for call in spy.calls)
    assert spy.calls[-1]['old_data']['org_id'] == 10


def test_tenant_isolation(ds):
    service = SecurityMemberExceptionService(ds, audit_service=_AuditSpy())
    expires = datetime.now() + timedelta(days=1)
    # 用户 102 属于租户 2，在租户 1 下不可见
    with pytest.raises(SecurityMemberExceptionError) as exc:
        service.grant(102, 10, '跨租户', expires, tenant_id=1)
    assert exc.value.code == 'user_not_found'

    # 组织 12 归属租户 2，租户 1 的用户不可引用
    with pytest.raises(SecurityMemberExceptionError) as org_exc:
        service.grant(101, 12, '跨租户组织', expires, tenant_id=1)
    assert org_exc.value.code == 'org_not_found'

    row = service.grant(102, 12, '租户2例外', expires, tenant_id=2)
    assert service.list_active(102, as_of=datetime.now(), tenant_id=1) == []
    assert len(service.list_active(102, as_of=datetime.now(), tenant_id=2)) == 1
    assert service.revoke(row['id'], tenant_id=1) is False

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
