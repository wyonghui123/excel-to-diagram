# -*- coding: utf-8 -*-
"""WP1 数据访问边界 fail-closed 严格模式测试（spec-tenant-defense-hardening-2026-12-23）。"""

from __future__ import annotations

import logging

import pytest

from meta.core.tenant_context import system_scope, tenant_scope
from meta.core.tenant_errors import (
    TenantContextMissingError,
    TenantEnforcementError,
    TenantScopeMisuseError,
    TenantScopeProbeError,
)
from meta.core.tenant_sql_guard import (
    apply_tenant_scope,
    has_tenant_column,
    reset_tenant_column_cache,
    tenant_condition,
    verify_tenant_predicate,
)

pytestmark = pytest.mark.unit

# [P2 批 84] 本模块验证「无租户上下文」语义，P2_SESSION_SEED=1 会话级种子
# 不得预先绑定 tenant_scope(1)。
P2_NO_SESSION_TENANT = True


class _ProbeFailDS:
    """探测必然失败的桩数据源（连接断开 / 驱动异常）。"""

    _db_path = ':memory:probe_fail'

    def __init__(self):
        self.calls = 0

    def execute(self, sql, params=None):
        self.calls += 1
        raise RuntimeError('db down')


@pytest.fixture(autouse=True)
def _strict_env(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '1')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '1')
    monkeypatch.delenv('TENANT_ENFORCE_ENABLED', raising=False)
    reset_tenant_column_cache()
    yield
    reset_tenant_column_cache()


def test_exceptions_inherit_base_exception_not_exception():
    assert issubclass(TenantEnforcementError, BaseException)
    assert not issubclass(TenantEnforcementError, Exception)
    for exc in (TenantScopeProbeError, TenantScopeMisuseError, TenantContextMissingError):
        assert issubclass(exc, TenantEnforcementError)


def test_probe_error_not_cached_and_raises():
    ds = _ProbeFailDS()
    with pytest.raises(TenantScopeProbeError):
        has_tenant_column(ds, 'sales_orders')
    assert ds.calls == 1
    # 异常不写缓存：第二次仍真实探测并再次抛错
    with pytest.raises(TenantScopeProbeError):
        has_tenant_column(ds, 'sales_orders')
    assert ds.calls == 2


def test_sql_comment_select_list_and_unrelated_subquery_do_not_bypass():
    # 注释里伪造 tenant_id
    sql, params = apply_tenant_scope(
        'SELECT * FROM sales_orders /* tenant_id = 1 */', [], 'sales_orders', tenant_id=2)
    assert 'WHERE tenant_id = ?' in sql
    assert params == [2]
    assert verify_tenant_predicate(sql, 'sales_orders') is True

    # SELECT 列里出现 tenant_id，但 WHERE 没有谓词
    sql2, params2 = apply_tenant_scope(
        'SELECT tenant_id, id FROM sales_orders', [], 'sales_orders', tenant_id=2)
    assert 'WHERE tenant_id = ?' in sql2
    assert params2 == [2]

    # 无关子查询里的 tenant_id 谓词不算目标表已治理
    sub = ('SELECT * FROM sales_orders WHERE id IN '
           '(SELECT order_id FROM sales_order_lines WHERE tenant_id = 1)')
    assert verify_tenant_predicate(sub, 'sales_orders') is False
    sql3, params3 = apply_tenant_scope(sub, [], 'sales_orders', tenant_id=2)
    assert 'tenant_id = ?' in sql3
    assert sql3.rstrip().endswith('tenant_id = ?')
    assert params3 == [2]

    # 真正的 WHERE 等值谓词才算已治理
    assert verify_tenant_predicate(
        'SELECT * FROM sales_orders WHERE status = ? AND tenant_id = ?', 'sales_orders') is True


def test_non_tenant_and_unknown_table_raise_misuse():
    with pytest.raises(TenantScopeMisuseError):
        apply_tenant_scope('SELECT * FROM menus', [], 'menus', tenant_id=1)
    with pytest.raises(TenantScopeMisuseError):
        tenant_condition('menus', tenant_id=1)
    with pytest.raises(TenantScopeMisuseError):
        apply_tenant_scope('SELECT 1', [], None, tenant_id=1)
    # 无法分类的表（未知表）fail-closed
    with pytest.raises(TenantScopeMisuseError):
        tenant_condition('no_such_classified_table_xyz', tenant_id=1)


def test_enforce_disabled_rejected_in_strict(monkeypatch):
    monkeypatch.setenv('TENANT_ENFORCE_ENABLED', '0')
    with pytest.raises(TenantScopeMisuseError):
        apply_tenant_scope(
            'SELECT * FROM sales_orders', [], 'sales_orders', tenant_id=1)


def test_missing_context_raises_and_not_caught_by_except_exception():
    caught_by_exception = []
    try:
        try:
            apply_tenant_scope('SELECT * FROM sales_orders', [], 'sales_orders')
        except Exception:  # noqa: BLE001 - 业务代码常见吞异常写法
            caught_by_exception.append(True)
    except TenantContextMissingError:
        pass
    else:
        pytest.fail('expected TenantContextMissingError to escape except Exception')
    assert caught_by_exception == []

    with pytest.raises(TenantContextMissingError):
        tenant_condition('sales_orders')

    # 显式 tenant_scope 放行
    with tenant_scope(7):
        clause, params = tenant_condition('sales_orders')
        assert clause == 'tenant_id = ?' and params == [7]


def test_old_db_without_tenant_column_raises_in_strict(tmp_path):
    from meta.tests.pg_test_support import make_ds

    ds = make_ds(tmp_path, 'strict_probe.db')
    ds.execute(
        'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, status TEXT, tenant_id INTEGER)'
    )
    ds.execute(
        'CREATE TABLE legacy_orders (id INTEGER PRIMARY KEY, status TEXT)'
    )
    ds.commit()
    assert has_tenant_column(ds, 'sales_orders') is True
    with pytest.raises(TenantScopeMisuseError):
        apply_tenant_scope(
            'SELECT * FROM legacy_orders', [], 'legacy_orders', tenant_id=1, data_source=ds)


class _PostgresAliasDS:
    """dialect 为 'postgres' 别名的桩数据源（应走 information_schema 探针）。"""

    dialect = 'postgres'
    _db_path = ':memory:pg_alias'

    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

        class _Cur:
            def fetchall(self):
                return [(1,)]

        return _Cur()


def test_probe_column_exists_accepts_postgres_dialect_alias():
    """[P2 批 123] dialect='postgres' 别名不得回退到 SQLite PRAGMA。"""
    ds = _PostgresAliasDS()
    assert has_tenant_column(ds, 'sales_orders') is True
    sql, params = ds.calls[-1]
    assert 'information_schema.columns' in sql
    assert params == ('sales_orders', 'tenant_id')


def test_system_scope_allows_and_writes_audit_log(caplog):
    with caplog.at_level(logging.WARNING, logger='meta.tenant.audit'):
        with system_scope('test-global-maintenance'):
            sql, params = apply_tenant_scope(
                'SELECT * FROM sales_orders', [], 'sales_orders')
            clause, cond_params = tenant_condition('sales_orders')
    assert sql == 'SELECT * FROM sales_orders'
    assert params == []
    assert clause == '' and cond_params == []
    assert any('system_scope enter' in rec.getMessage()
               and 'test-global-maintenance' in rec.getMessage()
               for rec in caplog.records)
