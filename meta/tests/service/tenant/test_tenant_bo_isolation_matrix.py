# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: G3 隔离矩阵在临时 SQLite 库自建表验证非主数据 BO（单据/行/配置）双租户隔离
# ALLOW_SQLITE_SYNTAX: 临时 SQLite 库自建表/种子验证双租户行为
"""非主数据 BO 隔离矩阵（spec-tenant-bo-generalization-2026-12-24 WP-G3）。

覆盖 business_document（purchase_orders）/ business_document_line（purchase_order_lines）/
business_config（store_profiles）三类非主数据对象：租户内唯一键、跨租户同键共存、
行按父对象隔离、配置互不污染、缺上下文 fail-closed。
"""

from __future__ import annotations

import sqlite3

import pytest

from meta.core.tenant_context import tenant_scope
from meta.core.tenant_errors import TenantContextMissingError
from meta.core.tenant_sql_guard import (
    apply_tenant_scope,
    reset_tenant_column_cache,
    tenant_condition,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _strict_env(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '1')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '1')
    monkeypatch.delenv('TENANT_ENFORCE_ENABLED', raising=False)
    reset_tenant_column_cache()
    yield
    reset_tenant_column_cache()


@pytest.fixture()
def bo_pair(tmp_path):
    from meta.core.sql_adapters import SQLiteAdapter

    ds = SQLiteAdapter()
    ds.connect(path=str(tmp_path / 'bo_pair.db'))
    ds.execute(
        'CREATE TABLE purchase_orders ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT NOT NULL, '
        'tenant_id INTEGER NOT NULL DEFAULT 1, UNIQUE(tenant_id, order_no))')
    ds.execute(
        'CREATE TABLE purchase_order_lines ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, '
        'line_no INTEGER NOT NULL, tenant_id INTEGER NOT NULL DEFAULT 1, '
        'UNIQUE(tenant_id, order_id, line_no))')
    ds.execute(
        'CREATE TABLE store_profiles ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id TEXT NOT NULL, '
        'profile_value TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, '
        'UNIQUE(tenant_id, store_id))')
    try:
        yield ds, 1, 2
    finally:
        close = getattr(ds, 'close', None)
        if callable(close):
            close()


def _insert(ds, tid, sql, params):
    with tenant_scope(tid):
        ds.execute(sql, params)
        ds.commit()


def _query(ds, tid, table, extra_where='', params=None):
    with tenant_scope(tid):
        clause, tparams = tenant_condition(table, data_source=ds)
        sql = 'SELECT * FROM %s WHERE 1=1' % table
        if extra_where:
            sql += ' AND ' + extra_where
        sql += ' AND ' + clause
        return ds.query(sql, list(params or []) + list(tparams))


def test_document_number_unique_within_tenant_and_coexists_across(bo_pair):
    ds, A, B = bo_pair
    _insert(ds, A, 'INSERT INTO purchase_orders (order_no, tenant_id) VALUES (?, ?)',
            ['PO-001', A])
    _insert(ds, B, 'INSERT INTO purchase_orders (order_no, tenant_id) VALUES (?, ?)',
            ['PO-001', B])  # 跨租户同号允许

    rows_a = _query(ds, A, 'purchase_orders', 'order_no = ?', ['PO-001'])
    rows_b = _query(ds, B, 'purchase_orders', 'order_no = ?', ['PO-001'])
    assert len(rows_a) == 1 and rows_a[0]['tenant_id'] == A
    assert len(rows_b) == 1 and rows_b[0]['tenant_id'] == B

    with pytest.raises(sqlite3.IntegrityError):
        _insert(ds, A, 'INSERT INTO purchase_orders (order_no, tenant_id) VALUES (?, ?)',
                ['PO-001', A])


def test_document_lines_isolated_by_tenant_and_parent(bo_pair):
    ds, A, B = bo_pair
    _insert(ds, A, 'INSERT INTO purchase_orders (order_no, tenant_id) VALUES (?, ?)',
            ['PO-A', A])
    _insert(ds, B, 'INSERT INTO purchase_orders (order_no, tenant_id) VALUES (?, ?)',
            ['PO-B', B])
    order_a = _query(ds, A, 'purchase_orders', 'order_no = ?', ['PO-A'])[0]['id']
    order_b = _query(ds, B, 'purchase_orders', 'order_no = ?', ['PO-B'])[0]['id']

    _insert(ds, A, 'INSERT INTO purchase_order_lines (order_id, line_no, tenant_id) '
                   'VALUES (?, ?, ?)', [order_a, 1, A])
    _insert(ds, B, 'INSERT INTO purchase_order_lines (order_id, line_no, tenant_id) '
                   'VALUES (?, ?, ?)', [order_b, 1, B])

    # A 只能看到自己的行；用 B 的父 id 查不到任何行
    assert len(_query(ds, A, 'purchase_order_lines', 'order_id = ?', [order_a])) == 1
    assert _query(ds, A, 'purchase_order_lines', 'order_id = ?', [order_b]) == []
    # 行号租户内唯一：A 重复行号失败，B 用相同行号成功（已插入）
    with pytest.raises(sqlite3.IntegrityError):
        _insert(ds, A, 'INSERT INTO purchase_order_lines (order_id, line_no, tenant_id) '
                       'VALUES (?, ?, ?)', [order_a, 1, A])


def test_business_config_isolated_and_update_scoped(bo_pair):
    ds, A, B = bo_pair
    _insert(ds, A, 'INSERT INTO store_profiles (store_id, profile_value, tenant_id) '
                   'VALUES (?, ?, ?)', ['S-1', 'A-default', A])
    _insert(ds, B, 'INSERT INTO store_profiles (store_id, profile_value, tenant_id) '
                   'VALUES (?, ?, ?)', ['S-1', 'B-default', B])

    with tenant_scope(A):
        sql, params = apply_tenant_scope(
            'UPDATE store_profiles SET profile_value = ? WHERE store_id = ?',
            ['A-changed', 'S-1'], table='store_profiles', data_source=ds)
        ds.execute(sql, params)
        ds.commit()
    assert _query(ds, A, 'store_profiles', 'store_id = ?', ['S-1'])[0]['profile_value'] == 'A-changed'
    assert _query(ds, B, 'store_profiles', 'store_id = ?', ['S-1'])[0]['profile_value'] == 'B-default'
    with pytest.raises(sqlite3.IntegrityError):
        _insert(ds, A, 'INSERT INTO store_profiles (store_id, profile_value, tenant_id) '
                       'VALUES (?, ?, ?)', ['S-1', 'dup', A])


def test_non_masterdata_bo_fail_closed_without_context(bo_pair):
    ds, _A, _B = bo_pair
    with pytest.raises(TenantContextMissingError):
        tenant_condition('purchase_orders', data_source=ds)
