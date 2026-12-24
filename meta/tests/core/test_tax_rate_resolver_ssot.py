# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 纯 core 解析器单测，内存库自建 tax_rates 表与种子（不触碰共享库）
"""[B1-2 2026-12-23] 税率解析单一实现测试（tax_rate_resolver，半开区间）。"""
from pathlib import Path

import pytest

from meta.core import masterdata_registry as reg
from meta.core.tax_rate_resolver import (
    is_effective,
    ranges_overlap,
    resolve_tax_rate,
)
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.tests import test_db_support as _tds

_META_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _tenant_context():
    with tenant_scope(1):
        yield


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cur


def _make_ds():
    conn = _tds.new_compat_conn('tax_rate_resolver.db')
    conn.executescript("""
        CREATE TABLE tax_rates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tax_code_id INTEGER NOT NULL,
            rate_percent TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            tenant_id INTEGER NOT NULL DEFAULT 1
        );
    """)
    reset_tenant_column_cache()
    return _DS(conn)


def _insert(ds, tax_code_id, rate, start, end=None, tenant_id=1):
    ds.execute(
        'INSERT INTO tax_rates (tax_code_id, rate_percent, effective_from, '
        'effective_to, tenant_id) VALUES (?, ?, ?, ?, ?)',
        [tax_code_id, str(rate), start, end, tenant_id])


def test_half_open_boundaries():
    ds = _make_ds()
    _insert(ds, 1, '13', '2026-01-01', '2026-04-01')
    # effective_from 当天命中
    assert resolve_tax_rate(ds, 1, '2026-01-01')['rate_percent'] == '13'
    # effective_to 当天不命中（半开）
    assert resolve_tax_rate(ds, 1, '2026-04-01') is None
    # 区间内命中
    assert resolve_tax_rate(ds, 1, '2026-03-31')['rate_percent'] == '13'


def test_open_ended_effective_to_null():
    ds = _make_ds()
    _insert(ds, 1, '9', '2026-01-01', None)
    row = resolve_tax_rate(ds, 1, '2030-01-01')
    assert row is not None
    assert row['effective_to'] is None


def test_overlap_picks_latest_effective_from_then_max_id():
    ds = _make_ds()
    _insert(ds, 1, '5', '2026-01-01', None)
    _insert(ds, 1, '6', '2026-02-01', None)
    assert resolve_tax_rate(ds, 1, '2026-03-01')['rate_percent'] == '6'
    _insert(ds, 1, '7', '2026-02-01', None)
    assert resolve_tax_rate(ds, 1, '2026-03-01')['rate_percent'] == '7'


def test_tenant_isolation_and_missing():
    ds = _make_ds()
    _insert(ds, 1, '11', '2026-01-01', None, tenant_id=2)
    assert resolve_tax_rate(ds, 1, '2026-06-01') is None
    with tenant_scope(2):
        assert resolve_tax_rate(ds, 1, '2026-06-01')['rate_percent'] == '11'
    assert resolve_tax_rate(ds, 999, '2026-06-01') is None


def test_query_exception_propagates():
    class _Broken:
        def execute(self, sql, params=None):
            class _Cur:
                def fetchall(self):
                    return [(0, 'tenant_id', 'INTEGER')]
            return _Cur()

        def query(self, sql, params=None):
            raise RuntimeError('db down')

    with pytest.raises(RuntimeError):
        resolve_tax_rate(_Broken(), 1, '2026-01-01')


def test_pure_helpers():
    assert is_effective({'effective_from': '2026-01-01',
                         'effective_to': '2026-02-01'}, '2026-01-01')
    assert not is_effective({'effective_from': '2026-01-01',
                             'effective_to': '2026-02-01'}, '2026-02-01')
    assert is_effective({'effective_from': '2026-01-01',
                         'effective_to': None}, '2099-01-01')
    # [1/1, 2/1) 与 [2/1, 3/1) 首尾相接不算重叠
    assert not ranges_overlap('2026-01-01', '2026-02-01',
                              '2026-02-01', '2026-03-01')
    assert ranges_overlap('2026-01-01', '2026-02-01',
                          '2026-01-15', '2026-03-01')
    assert ranges_overlap('2026-01-01', None, '2026-01-15', None)


def test_declaration_driven_assertion(monkeypatch):
    ds = _make_ds()
    monkeypatch.setattr(reg, 'temporal_semantics_of', lambda _x: 'as_of_latest')
    with pytest.raises(ValueError):
        resolve_tax_rate(ds, 1, '2026-01-01')


def test_find_rate_id_exact_start_and_tenant():
    from meta.core.tax_rate_resolver import find_rate_id
    ds = _make_ds()
    _insert(ds, 1, '13', '2026-01-01', None, tenant_id=1)
    assert find_rate_id(ds, 1, '2026-01-01') is not None
    assert find_rate_id(ds, 1, '2026-02-01') is None
    assert find_rate_id(ds, 1, None) is None
    _insert(ds, 2, '9', '2026-01-01', None, tenant_id=2)
    assert find_rate_id(ds, 2, '2026-01-01') is None
    with tenant_scope(2):
        assert find_rate_id(ds, 2, '2026-01-01') is not None


def test_no_tax_rates_sql_outside_resolver_and_guard():
    # 全部 tax_rates 读取已收口：解析/存在判定 → tax_rate_resolver；重叠校验 → tax_guard_service
    allowed = {'tax_rate_resolver.py', 'tax_guard_service.py'}
    offenders = []
    for path in _META_DIR.rglob('*.py'):
        if path.name in allowed or 'tests' in path.parts:
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'FROM tax_rates' in text:
            offenders.append(str(path))
    assert offenders == []
