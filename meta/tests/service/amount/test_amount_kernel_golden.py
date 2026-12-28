# -*- coding: utf-8 -*-
"""金额内核 golden —— `core/amount_kernel.compute_line` 与存量三侧逐位一致。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md CAP-01

覆盖:
  1. SO/VI 内核算术（`sales_order_amount_service.compute_line_amounts`）：
     不含税、含税倒算、多币种精度（0 / 2 / 3 位）、税码舍入方向、退货符号、
     抬头分摊额；
  2. CI 自建算术（`InvoiceAmountMixin._finalize_line`，validate=False）：
     净额重建 + 抬头折扣/附加费 + 币种精度；
  3. `rollup` 与 SO 抬头汇总口径一致。

说明：CI 的 `_rebuild_net` 是「先加抬头分摊再舍入」，SO 内核是「先舍入行金额
再加分摊」，仅在 `qty × unit_price` 超出币种精度且分摊额恰在半分边界时相差
1 个最小单位。本文件 CI 用例只取行金额可在币种精度内精确表示的组合（真实
发票行的常见形态），该边界由 U-A2 迁移时逐单对齐。
"""
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.core.amount_kernel import (
    AmountError,
    allocate,
    compute_line,
    compute_line_dual_run,
    rollup,
)
from meta.services.customer_invoice.amount_mixin import InvoiceAmountMixin
from meta.services.sales_order_amount_service import compute_line_amounts

D = Decimal


def _kernel_kwargs(case):
    qty, price, rate, mode, decimals, tax_rounding, sign_value, adjustment = case
    return dict(
        qty=D(qty), price=D(price),
        tax_rate=None if rate is None else D(rate),
        tax_mode='inclusive' if mode == 'inclusive' else 'exclusive',
        decimals=decimals, rounding='round',
        tax_rounding=tax_rounding,
        sign=D(sign_value), net_adjustment=D(adjustment))


# (qty, price, rate, mode, decimals, tax_rounding, sign, net_adjustment)
SO_CASES = [
    # 不含税 · 2 位
    ('1', '100', '13', 'exclusive', 2, 'round', '1', '0'),
    ('2', '50.5', '13', 'exclusive', 2, 'round', '1', '0'),
    ('3', '33.33', '13', 'exclusive', 2, 'round', '1', '0'),
    ('1', '99.99', '6.5', 'exclusive', 2, 'round', '1', '0'),
    ('4', '0.25', '13', 'exclusive', 2, 'round', '1', '0'),
    ('1', '100', '13', 'exclusive', 2, 'ceil', '1', '0'),
    ('1', '100', '13', 'exclusive', 2, 'floor', '1', '0'),
    ('1', '33.33', '13', 'exclusive', 2, 'ceil', '1', '0'),
    ('1', '33.33', '13', 'exclusive', 2, 'floor', '1', '0'),
    ('2', '50', '13', 'exclusive', 2, 'round', '1', '-5.25'),
    ('2', '50', '13', 'exclusive', 2, 'round', '1', '3.33'),
    ('1', '100', None, 'exclusive', 2, 'round', '1', '0'),
    ('2', '75', '13', 'exclusive', 2, 'round', '-1', '0'),
    # 不含税 · 0 位（JPY）
    ('1', '113001', '10', 'exclusive', 0, 'round', '1', '0'),
    ('3', '1000', '8', 'exclusive', 0, 'ceil', '1', '0'),
    ('3', '1000', '8', 'exclusive', 0, 'floor', '1', '0'),
    ('1', '999', '13', 'exclusive', 0, 'round', '1', '0'),
    ('2', '550', '10', 'exclusive', 0, 'round', '-1', '0'),
    # 不含税 · 3 位
    ('2', '10.005', '13', 'exclusive', 3, 'round', '1', '0'),
    ('1', '0.125', '6.5', 'exclusive', 3, 'round', '1', '0'),
    ('3', '1.111', '13', 'exclusive', 3, 'ceil', '1', '0'),
    ('1', '123.456', '13', 'exclusive', 3, 'floor', '1', '-1.111'),
    # 含税倒算 · 2 位
    ('1', '113', '13', 'inclusive', 2, 'round', '1', '0'),
    ('2', '56.5', '13', 'inclusive', 2, 'round', '1', '0'),
    ('1', '106.5', '6.5', 'inclusive', 2, 'round', '1', '0'),
    ('3', '37.45', '7', 'inclusive', 2, 'round', '1', '0'),
    ('1', '113', '13', 'inclusive', 2, 'ceil', '1', '0'),
    ('1', '100.01', '13', 'inclusive', 2, 'floor', '1', '0'),
    ('1', '113', '13', 'inclusive', 2, 'round', '-1', '0'),
    # 含税倒算 · 0 位（JPY 含税价）
    ('1', '1130', '10', 'inclusive', 0, 'round', '1', '0'),
    ('2', '565', '13', 'inclusive', 0, 'round', '1', '0'),
    ('1', '1100', '10', 'inclusive', 0, 'ceil', '1', '0'),
    # 含税倒算 · 3 位
    ('1', '106.5', '6.5', 'inclusive', 3, 'round', '1', '0'),
    ('2', '53.25', '6.5', 'inclusive', 3, 'round', '1', '0'),
    ('1', '100.125', '13', 'inclusive', 3, 'floor', '1', '0'),
]


@pytest.mark.parametrize('case', SO_CASES, ids=lambda c: '%sx%s@%s/%s/%s' % (
    c[0], c[1], c[2], c[4], c[3]))
def test_compute_line_matches_so_vi_kernel(case):
    """SO/VI 内核（compute_line_amounts）逐位一致。"""
    kwargs = _kernel_kwargs(case)
    expected = compute_line_amounts(
        qty=kwargs['qty'], unit_price=kwargs['price'],
        price_includes_tax=(kwargs['tax_mode'] == 'inclusive'),
        tax_rate_percent=kwargs['tax_rate'],
        tax_rounding=kwargs['tax_rounding'],
        decimals=kwargs['decimals'], sign=kwargs['sign'],
        net_adjustment=kwargs['net_adjustment'])
    actual = compute_line(**kwargs)
    for key in ('net_amount', 'tax_amount', 'gross_amount'):
        assert actual[key] == expected[key], (key, actual, expected)
    assert actual['net_amount'] + actual['tax_amount'] == actual['gross_amount']


class _TaxCodeDS:
    """只回答 tax_codes / currencies 查询的桩。"""

    def __init__(self, rounding='round', decimals=2):
        self.rounding = rounding
        self.decimals = decimals

    def query(self, sql, params=None):
        if 'FROM tax_codes WHERE id' in sql:
            return [{'rounding': self.rounding}]
        if 'FROM currencies WHERE id' in sql:
            return [{'decimal_places': self.decimals}]
        return []


class _CIAmount(InvoiceAmountMixin):
    def __init__(self, ds):
        self.ds = ds


CI_CASES = [
    # (qty, price, rate, decimals, tax_rounding, discount, surcharge)
    ('1', '100', '13', 2, 'round', '0', '0'),
    ('2', '50.5', '13', 2, 'round', '5.25', '0'),
    ('3', '33.33', '6.5', 2, 'ceil', '0', '3.33'),
    ('1', '99.99', '13', 2, 'floor', '0', '0'),
    ('1', '113001', '10', 0, 'round', '0', '0'),
    ('2', '550', '10', 0, 'ceil', '11', '0'),
    ('1', '0.125', '6.5', 3, 'round', '0', '0.005'),
    ('3', '1.111', '13', 3, 'floor', '0', '0'),
]


@pytest.mark.parametrize('case', CI_CASES, ids=lambda c: '%sx%s/%s' % (
    c[0], c[1], c[3]))
def test_compute_line_matches_ci_finalize_line(case):
    """CI 自建算术（_finalize_line）逐位一致。"""
    qty, price, rate, decimals, mode, discount, surcharge = case
    ds = _TaxCodeDS(mode, decimals)
    line = {
        'qty': D(qty), 'unit_price': D(price), 'tax_rate_percent': D(rate),
        'tax_code_id': 'TC-1',
        'header_discount_amount': D(discount) * D('-1'),
        'header_surcharge_amount': D(surcharge),
    }
    legacy = _CIAmount(ds)._finalize_line(dict(line), validate=False,
                                          decimals=decimals)
    actual = compute_line(
        qty=D(qty), price=D(price), tax_rate=D(rate), decimals=decimals,
        rounding='round', tax_rounding=mode,
        net_adjustment=D(surcharge) - D(discount))
    for key in ('net_amount', 'tax_amount', 'gross_amount'):
        assert actual[key] == legacy[key], (key, actual, legacy)


def test_discount_pct_only_touches_net_base():
    """行折扣：discount_amount = R(line × pct/100)，净额扣减后计税。"""
    values = compute_line(D('1'), D('100'), discount_pct=D('10'),
                          tax_rate=D('13'), decimals=2)
    assert values['line_amount'] == D('100.00')
    assert values['discount_amount'] == D('10.00')
    assert values['net_amount'] == D('90.00')
    assert values['tax_amount'] == D('11.70')
    assert values['gross_amount'] == D('101.70')


def test_rollup_matches_so_header_amounts():
    """抬头汇总 = Σ 行三项，逐项按币种精度舍入（与 _header_amounts 同口径）。"""
    lines = [
        {'net_amount': D('100.00'), 'tax_amount': D('13.00'),
         'gross_amount': D('113.00')},
        {'net_amount': D('33.33'), 'tax_amount': D('4.33'),
         'gross_amount': D('37.66')},
        {'net_amount': D('-5.00'), 'tax_amount': D('-0.65'),
         'gross_amount': D('-5.65')},
    ]
    values = rollup(lines, decimals=2)
    assert values == {
        'net_amount': D('128.33'),
        'tax_amount': D('16.68'),
        'gross_amount': D('145.01'),
        'line_count': 3,
    }
    assert rollup([], decimals=0) == {
        'net_amount': D('0'), 'tax_amount': D('0'),
        'gross_amount': D('0'), 'line_count': 0}


@pytest.mark.parametrize('kwargs,rule', [
    (dict(rounding='bankers'), 'AMOUNT_ROUNDING_INVALID'),
    (dict(decimals='abc'), 'AMOUNT_DECIMALS_INVALID'),
    (dict(decimals=9), 'AMOUNT_DECIMALS_INVALID'),
    (dict(decimals=-1), 'AMOUNT_DECIMALS_INVALID'),
    (dict(tax_rounding='up'), 'AMOUNT_ROUNDING_INVALID'),
    (dict(qty='abc'), 'AMOUNT_NOT_NUMERIC'),
])
def test_compute_line_rejects_invalid_input(kwargs, rule):
    """非法入参 fail-closed（不静默回落）。"""
    call = dict(qty=D('1'), price=D('100'), tax_rate=D('13'))
    call.update(kwargs)
    with pytest.raises(AmountError) as error:
        compute_line(**call)
    assert error.value.rule == rule


def test_inclusive_requires_tax_rate():
    with pytest.raises(AmountError) as error:
        compute_line(D('1'), D('113'), tax_rate=None, tax_mode='inclusive')
    assert error.value.rule == 'AMOUNT_TAX_RATE_REQUIRED'


def test_amount_error_is_value_error_not_validation_failed():
    """SSOT：AmountError 继承 ValueError，不继承服务层 ValidationFailedError。"""
    from meta.core.exceptions import ValidationFailedError
    assert issubclass(AmountError, ValueError)
    assert not issubclass(AmountError, ValidationFailedError)


class TestInclusiveV2Formula:
    """FR-015 / ADR-06：含税 v2 公式（net_adjustment + tax_rounding）。"""

    def test_v2_applies_net_adjustment(self):
        values = compute_line(
            D('1'), D('100'), tax_rate=D('13'), tax_mode='inclusive',
            decimals=2, rounding='round', tax_rounding='round',
            net_adjustment=D('11.30'), formula_version='v2')
        assert values == {
            'line_amount': D('100.00'),
            'discount_amount': D('0.00'),
            'net_amount': D('98.50'),
            'tax_amount': D('12.80'),
            'gross_amount': D('111.30'),
        }

    def test_v1_ignores_net_adjustment_for_compat(self):
        values = compute_line(
            D('1'), D('100'), tax_rate=D('13'), tax_mode='inclusive',
            decimals=2, rounding='round', tax_rounding='round',
            net_adjustment=D('11.30'), formula_version='v1')
        assert values['gross_amount'] == D('100.00')
        assert values['net_amount'] == D('88.50')
        assert values['tax_amount'] == D('11.50')

    def test_v2_tax_rounding_ceil(self):
        values = compute_line(
            D('1'), D('100'), tax_rate=D('13'), tax_mode='inclusive',
            decimals=2, rounding='round', tax_rounding='ceil',
            formula_version='v2')
        assert values['gross_amount'] == D('100.00')
        assert values['tax_amount'] == D('11.51')
        assert values['net_amount'] == D('88.49')

    def test_v2_respects_discount_pct(self):
        values = compute_line(
            D('2'), D('100'), discount_pct=D('10'), tax_rate=D('13'),
            tax_mode='inclusive', decimals=2, rounding='round',
            formula_version='v2')
        # line 200, discount 20, gross_base 180, tax R(180*13/113)=20.71
        assert values['line_amount'] == D('200.00')
        assert values['discount_amount'] == D('20.00')
        assert values['gross_amount'] == D('180.00')
        assert values['tax_amount'] == D('20.71')
        assert values['net_amount'] == D('159.29')

    def test_invalid_formula_version_rejected(self):
        with pytest.raises(AmountError) as error:
            compute_line(D('1'), D('100'), tax_rate=D('13'),
                         tax_mode='inclusive', formula_version='v3')
        assert error.value.rule == 'AMOUNT_FORMULA_VERSION_INVALID'


class TestDualRunReport:
    """FR-017：双跑差异报告结构可断言，且不改变返回值。"""

    def _clean(self, monkeypatch):
        for name in ('AMOUNT_INCLUSIVE_TAX_FIRST', 'AMOUNT_DUAL_RUN',
                     'AMOUNT_ROUNDING_STRICT'):
            monkeypatch.delenv(name, raising=False)

    def test_report_structure(self, monkeypatch):
        self._clean(monkeypatch)
        report = compute_line_dual_run(
            D('1'), D('100'), tax_rate=D('13'), tax_mode='inclusive',
            decimals=2, rounding='round', tax_rounding='round',
            net_adjustment=D('11.30'), trace_id='line:9')
        assert report['trace_id'] == 'line:9'
        assert report['active_formula_version'] == 'v1'
        assert report['has_diff'] is True
        assert report['changed_keys'] == [
            'gross_amount', 'net_amount', 'tax_amount']
        assert report['v1']['net_amount'] == '88.50'
        assert report['v2']['net_amount'] == '98.50'
        assert report['diff']['gross_amount'] == {
            'v1': '100.00', 'v2': '111.30', 'delta': '11.30'}
        assert report['inputs']['tax_rate'] == '13'
        assert report['inputs']['net_adjustment'] == '11.30'

    def test_dual_run_flag_logs_without_changing_result(
            self, monkeypatch, caplog):
        self._clean(monkeypatch)
        monkeypatch.setenv('AMOUNT_DUAL_RUN', '1')
        with caplog.at_level('WARNING'):
            values = compute_line(
                D('1'), D('100'), tax_rate=D('13'), tax_mode='inclusive',
                decimals=2, rounding='round', net_adjustment=D('11.30'),
                trace_id='line:9')
        # 默认 formula v1，双跑只记录差异不改变返回值
        assert values['net_amount'] == D('88.50')
        messages = [r.message for r in caplog.records]
        assert any('[amount_dual_run]' in message for message in messages)
        assert any('"trace_id": "line:9"' in message for message in messages)

    def test_inclusive_tax_first_switch_selects_v2(self, monkeypatch):
        self._clean(monkeypatch)
        monkeypatch.setenv('AMOUNT_INCLUSIVE_TAX_FIRST', '1')
        values = compute_line(
            D('1'), D('100'), tax_rate=D('13'), tax_mode='inclusive',
            decimals=2, rounding='round', net_adjustment=D('11.30'))
        assert values['net_amount'] == D('98.50')
        assert values['gross_amount'] == D('111.30')


class TestAllocateADR11:
    """FR-015 / ADR-11：统一分摊算法不变量。"""

    def test_positive_tail_order(self):
        assert allocate(D('100'), [1, 1, 1]) == [
            D('33.34'), D('33.33'), D('33.33')]

    def test_negative_sign_aware_tail(self):
        result = allocate(D('-100'), [1, 1, 1])
        assert result == [D('-33.34'), D('-33.33'), D('-33.33')]
        assert sum(result) == D('-100')

    def test_fractional_part_absolute_desc(self):
        # 10 / 6 份额 → 1.666 / 3.333 / 5.000，余 1 分补小数部分最大者
        assert allocate(D('10'), [1, 2, 3]) == [
            D('1.67'), D('3.33'), D('5.00')]
        assert allocate(D('-10'), [1, 2, 3]) == [
            D('-1.67'), D('-3.33'), D('-5.00')]

    def test_zero_weight_row_receives_zero(self):
        assert allocate(D('100'), [1, 0, 2]) == [
            D('33.33'), D('0.00'), D('66.67')]

    def test_zero_total_returns_zeros(self):
        values = allocate(D('0'), [1, 2])
        assert values == [D('0.00'), D('0.00')]
        assert sum(values) == D('0')

    def test_rounding_option_controls_total_quantize(self):
        assert allocate(D('10.4'), [1, 1], decimals=0, rounding='ceil') == [
            D('6'), D('5')]

    def test_all_zero_weights_rejected(self):
        with pytest.raises(AmountError) as error:
            allocate(D('100'), [0, 0])
        assert error.value.rule == 'AMOUNT_ALLOCATION_WEIGHT_ZERO'

    def test_negative_weight_rejected(self):
        with pytest.raises(AmountError) as error:
            allocate(D('100'), [1, -1])
        assert error.value.rule == 'AMOUNT_WEIGHT_INVALID'

    @pytest.mark.parametrize('bad', [float('nan'), float('inf'),
                                     Decimal('NaN'), Decimal('-Infinity')])
    def test_non_finite_rejected(self, bad):
        with pytest.raises(AmountError):
            allocate(bad, [1, 1])
        with pytest.raises(AmountError):
            allocate(D('100'), [1, bad])

    def test_invalid_decimals_rejected(self):
        with pytest.raises(AmountError) as error:
            allocate(D('100'), [1], decimals=9)
        assert error.value.rule == 'AMOUNT_DECIMALS_INVALID'


def test_compute_line_amounts_discount_pct_and_header_adjustment():
    """FR-016：行折扣走 discount_pct，net_adjustment 仅含抬头调整。"""
    values = compute_line_amounts(
        qty=D('1'), unit_price=D('100'), discount_pct=D('10'),
        net_adjustment=D('-5'), tax_rate_percent=D('13'),
        tax_rounding='round', decimals=2)
    assert values['line_amount'] == D('100.00')
    assert values['discount_amount'] == D('10.00')
    assert values['net_amount'] == D('85.00')
    assert values['tax_amount'] == D('11.05')
    assert values['gross_amount'] == D('96.05')


def test_tax_rounding_strict_switch(monkeypatch, caplog):
    """FR-016：税码非法舍入——兼容期 WARNING 回落，严格期抛 AmountError。"""
    monkeypatch.delenv('AMOUNT_ROUNDING_STRICT', raising=False)
    with caplog.at_level('WARNING'):
        values = compute_line_amounts(
            qty=D('1'), unit_price=D('100'), tax_rate_percent=D('13'),
            tax_rounding='bankers', decimals=2)
    assert values['tax_amount'] == D('13.00')
    assert any('回落' in record.message for record in caplog.records)

    monkeypatch.setenv('AMOUNT_ROUNDING_STRICT', '1')
    with pytest.raises(AmountError) as error:
        compute_line_amounts(
            qty=D('1'), unit_price=D('100'), tax_rate_percent=D('13'),
            tax_rounding='bankers', decimals=2)
    assert error.value.rule == 'AMOUNT_ROUNDING_INVALID'