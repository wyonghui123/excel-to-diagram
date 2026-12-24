# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 纯 core 解析器单测，内存库自建 currency_rates 表与种子（不触碰共享库）
"""[B1-1 2026-12-23] 汇率解析单一实现测试（currency_convert.resolve_rate_detail）。"""
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest

from meta.core.currency_convert import (
    DEFAULT_RATE_TYPES,
    default_rate_type,
    resolve_rate_detail,
)
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.tests import test_db_support as _tds

_SERVICE_DIR = Path(__file__).resolve().parents[2] / 'services'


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
    conn = _tds.new_compat_conn('fx_resolver.db')
    conn.executescript("""
        CREATE TABLE currency_rates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            currency_id INTEGER NOT NULL,
            to_currency_id INTEGER NOT NULL,
            rate_type TEXT NOT NULL DEFAULT 'spot',
            rate TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            tenant_id INTEGER NOT NULL DEFAULT 1
        );
    """)
    reset_tenant_column_cache()
    return _DS(conn)


def _insert(ds, cur, to_cur, rate, valid_from, rate_type='spot', tenant_id=1):
    ds.execute(
        'INSERT INTO currency_rates (currency_id, to_currency_id, rate_type, '
        'rate, valid_from, tenant_id) VALUES (?, ?, ?, ?, ?, ?)',
        [cur, to_cur, rate_type, str(rate), valid_from, tenant_id])


def test_same_currency_short_circuits_without_query():
    ds = _make_ds()
    detail = resolve_rate_detail(ds, 10, 10, '2026-01-01')
    assert detail['rate'] == Decimal('1')
    assert detail['direction'] == 'same'


def test_direct_hit_and_future_not_hit():
    ds = _make_ds()
    _insert(ds, 10, 20, '7.1', '2026-01-01')
    detail = resolve_rate_detail(ds, 10, 20, '2026-06-01')
    assert detail['direction'] == 'direct'
    assert detail['rate'] == Decimal('7.1')
    assert detail['valid_from'] == '2026-01-01'
    assert resolve_rate_detail(ds, 10, 20, '2025-12-31') is None


def test_inverse_uses_ten_digit_quantize():
    ds = _make_ds()
    _insert(ds, 10, 20, '3', '2026-01-01')
    detail = resolve_rate_detail(ds, 20, 10, '2026-06-01')
    assert detail['direction'] == 'inverse'
    expected = (Decimal(1) / Decimal('3')).quantize(
        Decimal('0.0000000001'), rounding=ROUND_HALF_UP)
    assert detail['rate'] == expected
    assert str(detail['rate']) == '0.3333333333'


def test_same_valid_from_picks_max_id():
    ds = _make_ds()
    _insert(ds, 10, 20, '6.0', '2026-01-01')
    _insert(ds, 10, 20, '7.0', '2026-01-01')
    detail = resolve_rate_detail(ds, 10, 20, '2026-06-01')
    assert detail['rate'] == Decimal('7.0')


def test_rate_type_chain_fallback():
    ds = _make_ds()
    _insert(ds, 10, 20, '5.0', '2026-01-01', rate_type='spot')
    detail = resolve_rate_detail(
        ds, 10, 20, '2026-06-01', rate_types=('corporate', 'spot'))
    assert detail['rate_type'] == 'spot'
    _insert(ds, 10, 20, '5.5', '2026-01-01', rate_type='corporate')
    detail = resolve_rate_detail(
        ds, 10, 20, '2026-06-01', rate_types=('corporate', 'spot'))
    assert detail['rate_type'] == 'corporate'
    assert detail['rate'] == Decimal('5.5')


def test_tenant_isolation():
    ds = _make_ds()
    _insert(ds, 10, 20, '9.9', '2026-01-01', tenant_id=2)
    with tenant_scope(1):
        assert resolve_rate_detail(ds, 10, 20, '2026-06-01') is None
    with tenant_scope(2):
        detail = resolve_rate_detail(ds, 10, 20, '2026-06-01')
        assert detail['rate'] == Decimal('9.9')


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
        resolve_rate_detail(_Broken(), 10, 20, '2026-01-01')


def test_default_chain_derived_from_schema():
    assert default_rate_type() == 'spot'
    assert DEFAULT_RATE_TYPES == (default_rate_type(),)


def test_no_currency_rates_sql_outside_guard_and_resolver():
    offenders = []
    for path in _SERVICE_DIR.rglob('*.py'):
        if path.name == 'currency_rate_guard_service.py':
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'FROM currency_rates' in text:
            offenders.append(str(path))
    assert offenders == []
