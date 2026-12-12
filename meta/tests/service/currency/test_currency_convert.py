# -*- coding: utf-8 -*-
"""汇率换算能力测试（CAP-19）。"""
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.core.currency_convert import CurrencyRateMissing, convert, resolve_rate

D = Decimal


class _DS:
    def __init__(self, rows=None, error=None):
        self.rows = rows if rows is not None else []
        self.error = error
        self.calls = []

    def query(self, sql, params=None):
        self.calls.append((sql, params))
        if self.error:
            raise self.error
        return self.rows


def test_same_currency_returns_original_value_without_query():
    ds = _DS([{'rate': 7}])
    assert convert(D('100.005'), from_currency='USD', to_currency='usd',
                   rate_date='2026-11-29', ds=ds) == D('100.005')
    assert ds.calls == []


def test_convert_uses_rate_and_target_decimals():
    ds = _DS([{'rate': '7.2456'}])
    assert convert(D('100'), from_currency=1, to_currency=2,
                   rate_date='2026-11-29', ds=ds, decimals=2) == D('724.56')
    assert convert(D('100'), from_currency=1, to_currency=2,
                   rate_date='2026-11-29', ds=ds, decimals=0) == D('725')
    sql, params = ds.calls[0]
    assert 'currency_rates' in sql and "rate_type = 'spot'" not in sql
    assert params == [1, 2, 'spot', '2026-11-29']


@pytest.mark.parametrize('rounding,expected', [
    ('round', D('724.56')), ('ceil', D('724.56')),
    ('floor', D('724.56')),
])
def test_convert_rounding_direction(rounding, expected):
    ds = _DS([{'rate': '7.2456'}])
    assert convert(D('100'), from_currency=1, to_currency=2,
                   rate_date='2026-11-29', ds=ds, rounding=rounding,
                   decimals=2) == expected
    # 半分边界：100 × 7.24565 = 724.565
    ds = _DS([{'rate': '7.24565'}])
    values = {
        'round': D('724.57'), 'ceil': D('724.57'), 'floor': D('724.56')}
    assert convert(D('100'), from_currency=1, to_currency=2,
                   rate_date='2026-11-29', ds=ds, rounding=rounding,
                   decimals=2) == values[rounding]


def test_resolve_rate_returns_decimal():
    ds = _DS([{'rate': '7.2456'}])
    assert resolve_rate(ds, 'USD', 'CNY', '2026-11-29') == D('7.2456')


@pytest.mark.parametrize('rows,kwargs', [
    ([], {}),
    ([{'rate': '0'}], {}),
    ([{'rate': '-1'}], {}),
    ([{'rate': 'abc'}], {}),
    ([{'rate': '7'}], dict(from_currency='')),
    ([{'rate': '7'}], dict(to_currency=None)),
])
def test_missing_rate_is_fail_closed(rows, kwargs):
    call = dict(from_currency='USD', to_currency='CNY',
                rate_date='2026-11-29')
    call.update(kwargs)
    with pytest.raises(CurrencyRateMissing):
        convert(D('100'), ds=_DS(rows), **call)


def test_query_error_is_missing_rate():
    with pytest.raises(CurrencyRateMissing):
        resolve_rate(_DS(error=RuntimeError('no table')), 'USD', 'CNY',
                     '2026-11-29')


def test_rate_type_passed_through():
    ds = _DS([{'rate': '7'}])
    resolve_rate(ds, 'USD', 'CNY', '2026-11-29', rate_type='avg')
    assert ds.calls[0][1] == ['USD', 'CNY', 'avg', '2026-11-29']