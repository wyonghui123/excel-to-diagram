# ALLOW_RAW_SQL: 用例在 tmp_path 临时库自建 users 表与种子（不触碰共享库）
# -*- coding: utf-8 -*-
"""T7.5 改写钩子 fail-closed + system_scope 白名单

覆盖：
- ``explicit_tenant_id`` 不回落默认租户 1；``current_tenant_id`` 保持兼容
- ``system_scope`` 显式旁路与审计日志、嵌套还原
- SQLiteAdapter.execute / insert / batch_insert 在 enforce 下的 fail-closed
- MySQL / PostgreSQL 适配器与 SQLite 共用同一改写入口
"""

from __future__ import annotations

import logging

import pytest

pytestmark = pytest.mark.unit

from meta.core.sql_adapters import MySQLAdapter, PostgreSQLAdapter, SQLiteAdapter
from meta.core.tenant_context import (
    current_tenant_id,
    explicit_tenant_id,
    is_system_scope,
    system_scope,
    tenant_scope,
)
from meta.core.tenant_sql_rewriter import TenantContextMissingError, reset_rewrite_stats

TABLE = 'users'


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    monkeypatch.delenv('TENANT_SQL_REWRITE', raising=False)
    reset_rewrite_stats()
    yield
    reset_rewrite_stats()


@pytest.fixture()
def ds(tmp_path):
    data_source = SQLiteAdapter()
    data_source.connect(path=str(tmp_path / 'tenant_failclosed.db'))
    data_source.execute(
        'CREATE TABLE {0} ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'name TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)'.format(TABLE)
    )
    data_source.execute(
        "INSERT INTO {0} (name, tenant_id) VALUES ('t1-row', 1), ('t2-row', 2)".format(TABLE)
    )
    data_source.commit()
    return data_source


def _names(ds):
    return [row[0] for row in ds.execute('SELECT name FROM {0} ORDER BY id'.format(TABLE)).fetchall()]


# ----------------------------------------------------------------------
# 上下文
# ----------------------------------------------------------------------

def test_explicit_tenant_id_is_none_without_context(monkeypatch):
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    assert explicit_tenant_id() is None
    # 兼容：旧调用仍回落默认租户 1
    assert current_tenant_id() == 1


def test_tenant_scope_sets_and_restores_explicit_tenant():
    with tenant_scope(2):
        assert explicit_tenant_id() == 2
        with tenant_scope(3):
            assert explicit_tenant_id() == 3
        assert explicit_tenant_id() == 2
    assert explicit_tenant_id() is None


def test_system_scope_flag_audit_and_restore(caplog):
    caplog.set_level(logging.WARNING, logger='meta.tenant.audit')
    with tenant_scope(2):
        with system_scope('platform_report'):
            assert is_system_scope()
            assert explicit_tenant_id() == 2
    assert not is_system_scope()
    assert any(
        'system_scope enter reason=platform_report' in record.getMessage()
        for record in caplog.records
    )


# ----------------------------------------------------------------------
# 执行入口（SQLiteAdapter）
# ----------------------------------------------------------------------

def test_execute_enforce_without_context_is_rejected(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with pytest.raises(TenantContextMissingError):
        ds.execute('SELECT name FROM {0}'.format(TABLE))


def test_execute_enforce_scopes_to_current_tenant(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with tenant_scope(2):
        assert _names(ds) == ['t2-row']


def test_execute_enforce_system_scope_bypasses_filter(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with system_scope('platform_report'):
        assert _names(ds) == ['t1-row', 't2-row']


def test_execute_shadow_without_context_keeps_original_sql(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'shadow')
    assert _names(ds) == ['t1-row', 't2-row']


def test_insert_enforce_without_context_is_rejected(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with pytest.raises(TenantContextMissingError):
        ds.insert(TABLE, {'name': 'blocked'})


def test_insert_enforce_uses_explicit_tenant(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with tenant_scope(2):
        ds.insert(TABLE, {'name': 't2-new'})
        rows = ds.execute(
            "SELECT tenant_id FROM {0} WHERE name = 't2-new'".format(TABLE)
        ).fetchall()
    assert rows == [(2,)]


def test_batch_insert_enforce_without_context_is_rejected(ds, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    with pytest.raises(TenantContextMissingError):
        ds.batch_insert(TABLE, [{'name': 'a'}, {'name': 'b'}])


def test_fallback_probe_records_call_site(monkeypatch):
    """A1a 探针：无上下文回落时记录调用点，行为仍是返回默认租户 1。"""
    from meta.core.tenant_context import get_fallback_stats, reset_fallback_stats

    monkeypatch.delenv('TENANT_FALLBACK_PROBE', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    reset_fallback_stats()
    assert current_tenant_id() == 1
    stats = get_fallback_stats()
    assert stats['count'] >= 1
    assert any(__file__ in site for site in stats['sites'])


def test_require_context_rejects_missing_context(monkeypatch):
    """A1b：TENANT_REQUIRE_CONTEXT=1 时无上下文抛错，有 tenant_scope 则正常。"""
    from meta.core.tenant_context import tenant_scope
    from meta.core.tenant_sql_rewriter import TenantContextMissingError

    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '1')
    with pytest.raises(TenantContextMissingError):
        current_tenant_id()
    with tenant_scope(7):
        assert current_tenant_id() == 7


# ----------------------------------------------------------------------
# MySQL / PostgreSQL 适配器共用改写入口
# ----------------------------------------------------------------------

class _ProbeCursor(object):
    """记录 SQL，并对 PRAGMA 探针返回含 tenant_id 的列集。"""

    def __init__(self):
        self.calls = []

    def execute(self, command, params=None):
        self.calls.append((command, params))
        return self

    def fetchall(self):
        return [(0, 'id', 'INTEGER', 0, None, 0), (1, 'tenant_id', 'INTEGER', 1, '1', 0)]


@pytest.mark.parametrize('adapter_cls', [MySQLAdapter, PostgreSQLAdapter])
def test_non_sqlite_adapters_use_rewrite_entry(adapter_cls, monkeypatch):
    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    adapter = adapter_cls()
    adapter._cursor = _ProbeCursor()

    with pytest.raises(TenantContextMissingError):
        adapter.execute('SELECT * FROM users WHERE id = ?', (1,))

    with tenant_scope(2):
        adapter.execute('SELECT * FROM users WHERE id = ?', (1,))

    sql, params = adapter._cursor.calls[-1]
    assert 'tenant_id' in sql
    assert list(params) == [1, 2]
