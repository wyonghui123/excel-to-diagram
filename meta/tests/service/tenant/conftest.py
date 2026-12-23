# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: WP5 公共 fixture 在临时 SQLite 库自建租户数据
"""[WP5 2026-12-23] 租户隔离测试公共 fixtures：双租户数据源 + 故障注入数据源。"""

from __future__ import annotations

import pytest


class FaultyDS:
    """故障注入数据源：query/execute/probe 均抛错，用于断言 fail-closed 与无副作用。"""

    _db_path = ':memory:faulty'

    def __init__(self, *, fail_query=True, fail_execute=True):
        self.fail_query = fail_query
        self.fail_execute = fail_execute
        self.calls = []

    def query(self, sql, params=None):
        self.calls.append(('query', sql, params))
        if self.fail_query:
            raise RuntimeError('injected query failure')
        return []

    def execute(self, sql, params=None):
        self.calls.append(('execute', sql, params))
        if self.fail_execute:
            raise RuntimeError('injected execute failure')
        return None


@pytest.fixture()
def tenant_pair(tmp_path):
    """A/B 双租户 SQLite 数据源：sales_orders 各两条 + 业务键 (tenant_id, code) 唯一。"""
    from meta.core.sql_adapters import SQLiteAdapter

    ds = SQLiteAdapter()
    ds.connect(path=str(tmp_path / 'tenant_pair.db'))
    ds.execute(
        'CREATE TABLE sales_orders ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT NOT NULL, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, '
        'UNIQUE(tenant_id, code))'
    )
    ds.execute(
        "INSERT INTO sales_orders (code, status, tenant_id) VALUES ('A-1', 'open', 1)")
    ds.execute(
        "INSERT INTO sales_orders (code, status, tenant_id) VALUES ('A-2', 'open', 1)")
    ds.execute(
        "INSERT INTO sales_orders (code, status, tenant_id) VALUES ('B-1', 'open', 2)")
    ds.execute(
        "INSERT INTO sales_orders (code, status, tenant_id) VALUES ('B-2', 'open', 2)")
    ds.commit()
    pair = {
        'ds': ds,
        'A': 1,
        'B': 2,
        'a_codes': {'A-1', 'A-2'},
        'b_codes': {'B-1', 'B-2'},
    }
    try:
        yield pair
    finally:
        close = getattr(ds, 'close', None)
        if callable(close):
            close()


@pytest.fixture()
def faulty_ds():
    """注入 query/execute 异常的数据源实例。"""
    return FaultyDS()
