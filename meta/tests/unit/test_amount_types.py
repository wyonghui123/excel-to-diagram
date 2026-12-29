# -*- coding: utf-8 -*-
"""金额类型 / 边界转换 / 兼容开关测试（Spec FR-001 / §4.2.1 / §4.2.13）。"""
from decimal import Decimal

import pytest

from meta.core.amount_kernel import AmountError
from meta.core.amount_types import (
    AmountFlags,
    MoneyContext,
    RATE_DATE_POLICIES,
    TAX_ROUNDING_LEVELS,
    parse_decimal,
    resolve_amount_flags,
    to_api_number,
    to_storage_number,
    to_trace_string,
)

pytestmark = pytest.mark.unit

_ENV_NAMES = (
    'AMOUNT_ROUNDING_STRICT', 'AMOUNT_INCLUSIVE_TAX_FIRST',
    'AMOUNT_DUAL_RUN', 'PRICE_SCALE_DEFAULT',
    'AMOUNT_TAX_ROUNDING_LEVEL', 'AMOUNT_RATE_DATE_POLICY',
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    yield


class TestParseDecimal:

    def test_parses_numeric_types(self):
        assert parse_decimal('12.34', field='x') == Decimal('12.34')
        assert parse_decimal(5, field='x') == Decimal('5')
        assert parse_decimal(Decimal('0.10'), field='x') == Decimal('0.10')

    def test_allow_none(self):
        assert parse_decimal(None, field='x', allow_none=True) is None
        assert parse_decimal('', field='x', allow_none=True) is None

    def test_rejects_invalid(self):
        with pytest.raises(AmountError) as error:
            parse_decimal('abc', field='price')
        assert error.value.rule == 'AMOUNT_NOT_NUMERIC'
        assert error.value.details['field'] == 'price'

    def test_rejects_non_finite(self):
        for raw in ('NaN', 'Infinity', '-Infinity'):
            with pytest.raises(AmountError) as error:
                parse_decimal(raw, field='price')
            assert error.value.rule == 'AMOUNT_NOT_NUMERIC'


class TestBoundaryConversions:

    def test_storage_sqlite_is_lossy_float(self):
        trace = {}
        result = to_storage_number('12.34', backend='sqlite', trace=trace)
        assert result == 12.34
        assert isinstance(result, float)
        assert trace.get('storage_lossy') is True

    def test_storage_pg_keeps_decimal(self):
        trace = {}
        result = to_storage_number('12.34', backend='pg', trace=trace)
        assert result == Decimal('12.34')
        assert isinstance(result, Decimal)
        assert trace == {}

    def test_storage_unknown_backend_fails(self):
        with pytest.raises(ValueError):
            to_storage_number('1', backend='oracle')

    def test_api_number(self):
        assert to_api_number(None) is None
        assert to_api_number(Decimal('1.50')) == 1.5

    def test_trace_string_keeps_scale_without_scientific(self):
        assert to_trace_string(None) is None
        assert to_trace_string(Decimal('1E-7')) == '0.0000001'
        assert to_trace_string(Decimal('12.30')) == '12.30'


class TestMoneyContext:

    def test_normalizes_decimals_and_rounding(self):
        ctx = MoneyContext(currency_id=1, currency_code=' CNY ',
                           decimals=99, rounding='round')
        assert ctx.currency_code == 'CNY'
        assert ctx.decimals == 8
        assert ctx.rounding == 'half_up'

    def test_bad_rounding_falls_back(self):
        assert MoneyContext(rounding='bankers').rounding == 'half_up'
        assert MoneyContext(rounding='half_even').rounding == 'half_even'


class TestResolveAmountFlags:

    def test_defaults(self):
        flags = resolve_amount_flags()
        assert flags == AmountFlags()
        assert flags.as_dict()['rounding_strict'] is False
        assert TAX_ROUNDING_LEVELS == ('line', 'tax_group', 'document')
        assert RATE_DATE_POLICIES == (
            'document_date', 'posting_date', 'fixed_date')

    def test_env_values(self, monkeypatch):
        monkeypatch.setenv('AMOUNT_ROUNDING_STRICT', '1')
        monkeypatch.setenv('AMOUNT_INCLUSIVE_TAX_FIRST', 'true')
        monkeypatch.setenv('AMOUNT_DUAL_RUN', 'yes')
        monkeypatch.setenv('PRICE_SCALE_DEFAULT', '4')
        monkeypatch.setenv('AMOUNT_TAX_ROUNDING_LEVEL', 'document')
        monkeypatch.setenv('AMOUNT_RATE_DATE_POLICY', 'posting_date')
        flags = resolve_amount_flags()
        assert flags.rounding_strict is True
        assert flags.inclusive_tax_first is True
        assert flags.dual_run is True
        assert flags.price_scale_default == 4
        assert flags.tax_rounding_level == 'document'
        assert flags.rate_date_policy == 'posting_date'

    def test_overrides_beat_env(self, monkeypatch):
        monkeypatch.setenv('AMOUNT_DUAL_RUN', '1')
        monkeypatch.setenv('AMOUNT_TAX_ROUNDING_LEVEL', 'line')
        flags = resolve_amount_flags(overrides={
            'dual_run': '0',
            'tax_rounding_level': 'tax_group',
        })
        assert flags.dual_run is False
        assert flags.tax_rounding_level == 'tax_group'

    def test_invalid_enum_strict_raises(self, monkeypatch):
        monkeypatch.setenv('AMOUNT_TAX_ROUNDING_LEVEL', 'header')
        with pytest.raises(AmountError) as error:
            resolve_amount_flags()
        assert error.value.rule == 'AMOUNT_TAX_ROUNDING_LEVEL_INVALID'
        monkeypatch.setenv('AMOUNT_RATE_DATE_POLICY', 'order_date')
        monkeypatch.delenv('AMOUNT_TAX_ROUNDING_LEVEL', raising=False)
        with pytest.raises(AmountError) as error:
            resolve_amount_flags()
        assert error.value.rule == 'AMOUNT_RATE_DATE_POLICY_INVALID'

    def test_invalid_enum_non_strict_falls_back(self, monkeypatch, caplog):
        monkeypatch.setenv('AMOUNT_TAX_ROUNDING_LEVEL', 'header')
        monkeypatch.setenv('AMOUNT_RATE_DATE_POLICY', 'order_date')
        with caplog.at_level('WARNING'):
            flags = resolve_amount_flags(strict=False)
        assert flags.tax_rounding_level == 'line'
        assert flags.rate_date_policy == 'document_date'
        assert any('非法值' in record.message for record in caplog.records)

    def test_invalid_price_scale(self, monkeypatch, caplog):
        monkeypatch.setenv('PRICE_SCALE_DEFAULT', '2.5')
        with pytest.raises(AmountError) as error:
            resolve_amount_flags()
        assert error.value.rule == 'AMOUNT_PRICE_SCALE_INVALID'
        with caplog.at_level('WARNING'):
            assert resolve_amount_flags(strict=False).price_scale_default is None
        monkeypatch.setenv('PRICE_SCALE_DEFAULT', '9')
        with pytest.raises(AmountError):
            resolve_amount_flags()
