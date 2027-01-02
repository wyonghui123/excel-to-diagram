# ALLOW_SQLITE_SYNTAX: 批224 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
# ALLOW_RAW_SQL: P3 父子同租户用例在 tmp_path 临时库自建 orgs/org_members DDL 与种子（不触碰共享库）
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 租户隔离用例含 SQLite 专有写法断言（已登记 sqlite-only 用例/兼容层）
"""租户隔离 P2 测试（上下文贯通 + 拦截器）

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §11.1 第 3 项
"""

from __future__ import annotations

import pytest

from meta.core.action_context import ActionContext, ActionResult
from meta.core.bo_framework import BOFramework
from meta.core.interceptors.data_permission_interceptor import DataPermissionInterceptor
from meta.core.interceptors.tenant_isolation_interceptor import (
    TenantIsolationInterceptor,
    TenantMismatchError,
)


class _StubMeta:
    def __init__(self, table_name='users', object_id='user'):
        self.table_name = table_name
        self.id = object_id


class _StubCursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row

    def fetchall(self):
        return [self._row] if self._row is not None else []


class _StubDataSource:
    def __init__(self, row=None):
        self.row = row
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return _StubCursor(self.row)


def _ctx(action='crud_query', table='users', tenant_id=1, data_source=None, old_data=None):
    return ActionContext(
        meta_object=_StubMeta(table),
        action=action,
        params={'id': 7},
        data_source=data_source or _StubDataSource(),
        tenant_id=tenant_id,
        old_data=old_data,
    )


# ---------------------------------------------------------------------------
# T2.1 上下文贯通
# ---------------------------------------------------------------------------
def test_action_context_has_tenant_id():
    ctx = _ctx(tenant_id=3)
    assert ctx.tenant_id == 3


def test_set_user_context_passes_tenant_id():
    framework = BOFramework()
    framework.set_user_context(user_id=1, user_name='u', tenant_id=2)
    assert framework._user_context['tenant_id'] == 2


# ---------------------------------------------------------------------------
# T2.3 拦截器
# ---------------------------------------------------------------------------
def test_interceptor_priority_before_data_permission():
    assert TenantIsolationInterceptor().priority < DataPermissionInterceptor().priority


def test_query_injects_hard_tenant_condition(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_query', tenant_id=2)
    TenantIsolationInterceptor().before_action(ctx)
    conds = ctx.extra['tenant_conditions']
    assert conds == [{'type': 'raw', 'expr': 'tenant_id = ?', 'params': [2]}]
    # 不能混入 query_conditions（会被 data_permission 的 owner OR 例外包覆）
    assert 'query_conditions' not in ctx.extra


def test_create_forces_tenant_id(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_create', tenant_id=4)
    ctx.params['tenant_id'] = 999  # 客户端伪造
    TenantIsolationInterceptor().before_action(ctx)
    assert ctx.params['tenant_id'] == 4


def test_update_same_tenant_allowed(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_update', tenant_id=1, old_data={'tenant_id': 1})
    TenantIsolationInterceptor().before_action(ctx)
    assert ctx.params['tenant_id'] == 1


def test_update_cross_tenant_rejected(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_update', tenant_id=1, old_data={'tenant_id': 2})
    with pytest.raises(TenantMismatchError):
        TenantIsolationInterceptor().before_action(ctx)


def test_delete_cross_tenant_rejected_from_db(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ds = _StubDataSource(row=(2,))
    ctx = _ctx(action='crud_delete', tenant_id=1, data_source=ds)
    with pytest.raises(TenantMismatchError):
        TenantIsolationInterceptor().before_action(ctx)


def test_disabled_flag_writes_but_does_not_filter(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '0')
    interceptor = TenantIsolationInterceptor()
    query_ctx = _ctx(action='crud_query', tenant_id=2)
    interceptor.before_action(query_ctx)
    assert 'tenant_conditions' not in query_ctx.extra
    assert query_ctx.extra['tenant_enforce'] is False

    create_ctx = _ctx(action='crud_create', tenant_id=2)
    interceptor.before_action(create_ctx)
    assert create_ctx.params['tenant_id'] == 2


def test_platform_and_exempt_tables_skipped():
    interceptor = TenantIsolationInterceptor()
    assert interceptor.should_execute(_ctx(table='menus')) is False
    assert interceptor.should_execute(_ctx(table='attribute_definitions')) is False
    # PRAGMA 探针返回 tenant_id 列 → 启用
    ds = _StubDataSource(row=(0, 'tenant_id', 'INTEGER'))
    assert interceptor.should_execute(_ctx(table='users', data_source=ds)) is True
    # 最小测试库无该列 → 跳过，避免 no such column
    assert interceptor.should_execute(_ctx(table='users')) is False


def test_after_action_scrubs_foreign_rows():
    ctx = _ctx(action='crud_query', tenant_id=1)
    ctx.result = ActionResult(success=True, data={
        'items': [{'id': 1, 'tenant_id': 1}, {'id': 2, 'tenant_id': 2}],
        'total': 2,
    })
    TenantIsolationInterceptor().after_action(ctx)
    assert ctx.result.data['items'] == [{'id': 1, 'tenant_id': 1}]
    assert ctx.result.data['total'] == 1


def test_read_cross_tenant_returns_not_found():
    ctx = _ctx(action='crud_read', tenant_id=1)
    ctx.result = ActionResult(success=True, data={'id': 2, 'tenant_id': 2})
    TenantIsolationInterceptor().after_action(ctx)
    assert ctx.result.success is False
    assert ctx.result.status_code == 404
    assert ctx.result.code == 'not_found'


# ---------------------------------------------------------------------------
# T2.4 raw SQL 租户谓词
# ---------------------------------------------------------------------------
def test_sql_guard_appends_where_without_where():
    from meta.core.tenant_sql_guard import apply_tenant_scope

    sql, params = apply_tenant_scope(
        'SELECT * FROM sales_orders ORDER BY id DESC',
        [], 'sales_orders', tenant_id=2,
    )
    assert 'WHERE tenant_id = ?' in sql
    assert sql.index('tenant_id') < sql.index('ORDER BY')
    assert params == [2]


def test_sql_guard_appends_and_with_where():
    from meta.core.tenant_sql_guard import apply_tenant_scope

    sql, params = apply_tenant_scope(
        'SELECT * FROM sales_orders WHERE status = ? LIMIT 10',
        ['open'], 'sales_orders', tenant_id=3,
    )
    assert 'status = ? AND tenant_id = ?' in sql
    assert params == ['open', 3]


def test_sql_guard_where_without_tail():
    from meta.core.tenant_sql_guard import apply_tenant_scope

    sql, params = apply_tenant_scope(
        'SELECT * FROM sales_orders WHERE status = ?', ['open'], 'sales_orders', tenant_id=3
    )
    assert sql == 'SELECT * FROM sales_orders WHERE status = ? AND tenant_id = ?'
    assert params == ['open', 3]


def test_sql_guard_skips_platform_and_scoped_sql():
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='PG 严格租户守卫拒绝平台表 menus 上调用旧 tenant scope helper，SQLite legacy 语义不同')
    from meta.core.tenant_sql_guard import apply_tenant_scope

    sql1, p1 = apply_tenant_scope('SELECT * FROM menus', [], 'menus', tenant_id=2)
    assert sql1 == 'SELECT * FROM menus' and p1 == []

    sql2, p2 = apply_tenant_scope(
        'SELECT * FROM users WHERE tenant_id = ?', [2], 'users', tenant_id=2
    )
    assert sql2 == 'SELECT * FROM users WHERE tenant_id = ?' and p2 == [2]


# ── [P2 补充 2026-11-18] 开关键 / 线程作用域 / 写入收口 ──


def test_is_enforce_enabled_parsing(monkeypatch):
    from meta.core.tenant_context import is_enforce_enabled

    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '0')
    assert is_enforce_enabled() is False
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', 'FALSE')
    assert is_enforce_enabled() is False
    monkeypatch.delenv('TENANT_ENFORCE_ENABLED', raising=False)
    assert is_enforce_enabled() is True


def test_tenant_scope_overrides_context(monkeypatch):
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core.tenant_context import current_tenant_id, tenant_scope

    with tenant_scope(2):
        assert current_tenant_id() == 2
        with tenant_scope(3):
            assert current_tenant_id() == 3
    assert current_tenant_id() == 1


def test_tenant_status_missing_table_returns_none():
    from meta.core.tenant_context import tenant_status

    class _Broken:
        def execute(self, sql, params=None):
            raise RuntimeError('no such table: tenants')

    assert tenant_status(2, _Broken()) is None


def test_insert_auto_stamps_tenant_id(tmp_path):
    from meta.tests.pg_test_support import make_ds
    from meta.core.tenant_context import tenant_scope

    ds = make_ds(tmp_path, 'tenant.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, action TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)'
        )
    with tenant_scope(2):
        rid = ds.insert('audit_logs', {'action': 'CREATE'})
        row = ds.execute('SELECT tenant_id FROM audit_logs WHERE id = ?', [rid]).fetchone()
    assert row[0] == 2


def test_insert_keeps_explicit_tenant_id(tmp_path):
    from meta.tests.pg_test_support import make_ds
    from meta.core.tenant_context import tenant_scope

    ds = make_ds(tmp_path, 'tenant2.db')
    with ds.transaction():
        ds.execute(
            'CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, action TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)'
        )
    with tenant_scope(2):
        rid = ds.insert('audit_logs', {'action': 'CREATE', 'tenant_id': 5})
    with tenant_scope(5):
        row = ds.execute('SELECT tenant_id FROM audit_logs WHERE id = ?', [rid]).fetchone()
    assert row[0] == 5


# ── [P3 2026-11-18] 父子同租户断言（orgs / org_members） ──


def _make_org_db(tmp_path, filename='org_tenant.db'):
    from meta.tests.pg_test_support import make_ds

    ds = make_ds(tmp_path, filename)
    with ds.transaction():
        ds.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY, name TEXT, code TEXT, '
            'parent_id INTEGER, manager_id INTEGER, description TEXT, created_at TEXT, '
            'tenant_id INTEGER NOT NULL DEFAULT 1)'
        )
        ds.execute(
            'CREATE TABLE org_members (user_id INTEGER NOT NULL, org_id INTEGER NOT NULL, '
            'is_manager INTEGER NOT NULL DEFAULT 0, tenant_id INTEGER NOT NULL DEFAULT 1, '
            'UNIQUE (user_id, org_id))'
        )
        ds.execute(
            'CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, display_name TEXT, '
            'email TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)'
        )
        ds.execute(
            "INSERT INTO orgs (id, name, code, tenant_id) VALUES (100, 'T2组织', 't2-org', 2)"
        )
        ds.execute(
            "INSERT INTO orgs (id, name, code, tenant_id) VALUES (200, 'T1组织', 't1-org', 1)"
        )
        ds.execute("INSERT INTO users (id, username, tenant_id) VALUES (7, 'u2', 2)")
        ds.execute(
            'INSERT INTO org_members (user_id, org_id, is_manager, tenant_id) '
            'VALUES (7, 100, 0, 2)'
        )
    return ds


def test_org_service_hides_cross_tenant_parent_and_members(tmp_path):
    from meta.core.tenant_context import tenant_scope
    from meta.services.org_service import OrgService

    ds = _make_org_db(tmp_path)
    svc = OrgService(ds)

    with tenant_scope(1):
        assert svc.get_org_by_code('t2-org') is None
        assert svc.get_org_members(100) == []
        assert svc.get_user_orgs(7) == []
        assert svc.is_member(100, 7) is False

    with tenant_scope(2):
        assert svc.get_org_by_code('t2-org')['id'] == 100
        assert len(svc.get_org_members(100)) == 1
        assert len(svc.get_user_orgs(7)) == 1


def test_org_service_cross_tenant_delete_is_noop(tmp_path):
    from meta.core.tenant_context import tenant_scope
    from meta.services.org_service import OrgService

    ds = _make_org_db(tmp_path, 'org_tenant_delete.db')
    svc = OrgService(ds)

    with tenant_scope(1):
        svc.remove_member(100, 7)
        with tenant_scope(2):
            assert ds.execute(
                'SELECT COUNT(*) FROM org_members WHERE org_id = 100 AND user_id = 7'
            ).fetchone()[0] == 1

    with tenant_scope(2):
        svc.remove_member(100, 7)
        assert ds.execute(
            'SELECT COUNT(*) FROM org_members WHERE org_id = 100 AND user_id = 7'
        ).fetchone()[0] == 0


def test_org_service_add_member_stamps_tenant_id(tmp_path):
    from meta.core.tenant_context import tenant_scope
    from meta.services.org_service import OrgService

    ds = _make_org_db(tmp_path, 'org_tenant_write.db')
    svc = OrgService(ds)

    with tenant_scope(2):
        assert svc.add_member(100, 9) is True
        row = ds.execute(
            'SELECT tenant_id FROM org_members WHERE org_id = 100 AND user_id = 9'
        ).fetchone()
    assert row[0] == 2


# ── [T7.7 2026-11-19] 平台租户 0 语义（不过滤）+ 权限缓存租户化 ──


def test_platform_tenant_query_bypasses_filter(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_query', tenant_id=0)
    TenantIsolationInterceptor().before_action(ctx)
    assert 'tenant_conditions' not in ctx.extra
    assert ctx.extra['tenant_bypass'] is True


def test_platform_tenant_create_not_forced_to_zero(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_create', tenant_id=0)
    TenantIsolationInterceptor().before_action(ctx)
    assert 'tenant_id' not in ctx.params


def test_platform_tenant_update_cross_tenant_allowed(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '1')
    ctx = _ctx(action='crud_update', tenant_id=0, old_data={'tenant_id': 2})
    TenantIsolationInterceptor().before_action(ctx)
    assert 'tenant_id' not in ctx.params


def test_platform_tenant_after_action_keeps_foreign_rows():
    ctx = _ctx(action='crud_query', tenant_id=0)
    items = [{'id': 1, 'tenant_id': 1}, {'id': 2, 'tenant_id': 2}]
    ctx.result = ActionResult(success=True, data={'items': list(items), 'total': 2})
    TenantIsolationInterceptor().after_action(ctx)
    assert ctx.result.data['items'] == items
    assert ctx.result.data['total'] == 2


def test_perm_cache_key_includes_tenant():
    from meta.core.perm_cache import PermissionCache
    from meta.core.tenant_context import tenant_scope

    with tenant_scope(2):
        key_t2 = PermissionCache.make_key(7, 'user', [1], {'a': 1})
    with tenant_scope(3):
        key_t3 = PermissionCache.make_key(7, 'user', [1], {'a': 1})
    assert key_t2.startswith('t2:')
    assert key_t2 != key_t3


def test_permission_cache_manager_isolates_tenants():
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例直接操作 SQLite 文件/连接验证 SQLite 专有契约，PG profile 驱动守卫拦截')
    from meta.core.tenant_context import tenant_scope
    from meta.services.permission_cache import PermissionCacheManager

    manager = PermissionCacheManager()
    calls = []

    def loader():
        calls.append(1)
        return 'v'

    with tenant_scope(2):
        assert manager.get_or_load((1, 'bo', 'read'), loader) == 'v'
        assert manager.get_or_load((1, 'bo', 'read'), loader) == 'v'
        assert len(calls) == 1

    with tenant_scope(3):
        assert manager.get_or_load((1, 'bo', 'read'), loader) == 'v'
        assert len(calls) == 2



