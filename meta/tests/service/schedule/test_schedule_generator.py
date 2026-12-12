# -*- coding: utf-8 -*-
"""分期计划生成 golden —— `core/schedule_generator.plan_periods` 与 CI/VI 逐位一致。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md CAP-02

覆盖:
  1. 与 CI `InvoiceBillingMixin._allocate_amounts` / VI
     `VendorInvoiceMatchService._allocate_schedule_amounts` 金额、比例、保留期次一致；
  2. 3 期 100.00、含 0 期顺延、全零兜底、负数镜像（skip_non_positive=False）；
  3. JP 0 位尾差归末期（存量已锁定 45200 / 33900 / 33901）；
  4. 入参非法 fail-closed。
"""
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.core.schedule_generator import ScheduleError, plan_periods
from meta.services.customer_invoice.billing_mixin import InvoiceBillingMixin
from meta.services.vendor_invoice_match_service import VendorInvoiceMatchService

D = Decimal


class _CIBilling(InvoiceBillingMixin):
    """只借 `_allocate_amounts`（纯算术，不触库）。"""


def _periods(ratios):
    return [
        {'ratio': D(str(ratio)),
         'due_date': '2026-01-%02d' % (index + 1),
         'payment_term_line_id': index + 100}
        for index, ratio in enumerate(ratios)
    ]


CASES = [
    (D('100'), ['40', '30', '30'], 2),
    (D('113001'), ['40', '30', '30'], 0),
    (D('100'), ['50', '0', '50'], 2),
    (D('100'), ['33.33', '33.33', '33.34'], 2),
    (D('99.99'), ['33.33', '33.33', '33.34'], 2),
    (D('0'), ['50', '50'], 2),
    (D('1234.56'), ['10', '20', '30', '40'], 2),
    (D('1234.567'), ['25', '25', '25', '25'], 3),
    (D('10'), ['0', '100'], 2),
]


@pytest.mark.parametrize('total,ratios,decimals', CASES,
                         ids=lambda value: str(value))
def test_plan_periods_matches_ci_and_vi(total, ratios, decimals):
    periods = _periods(ratios)
    expected = _CIBilling()._allocate_amounts(total, periods, decimals)
    actual = plan_periods(total, [D(item) for item in ratios],
                          decimals=decimals)
    assert [row['amount'] for row in actual] == [
        row['amount'] for row in expected]
    assert [row['ratio'] for row in actual] == [
        row['ratio'] for row in expected]
    # VI 侧同算法（静态方法），逐位一致
    vi_expected = VendorInvoiceMatchService._allocate_schedule_amounts(
        total, _periods(ratios), decimals)
    assert [row['amount'] for row in actual] == [
        row['amount'] for row in vi_expected]


def test_three_periods_and_seq():
    rows = plan_periods(D('100'), [D('40'), D('30'), D('30')], decimals=2)
    assert rows == [
        {'seq': 1, 'index': 0, 'ratio': D('40'), 'amount': D('40.00')},
        {'seq': 2, 'index': 1, 'ratio': D('30'), 'amount': D('30.00')},
        {'seq': 3, 'index': 2, 'ratio': D('30'), 'amount': D('30.00')},
    ]
    assert sum(row['amount'] for row in rows) == D('100.00')


def test_non_positive_period_is_merged_forward():
    rows = plan_periods(D('100'), [D('50'), D('0'), D('50')], decimals=2)
    assert [(row['seq'], row['index'], row['ratio'], row['amount'])
            for row in rows] == [
        (1, 0, D('50'), D('50.00')),
        (2, 2, D('50'), D('50.00')),
    ]


def test_all_zero_falls_back_to_single_zero_period():
    rows = plan_periods(D('0'), [D('50'), D('50')], decimals=2)
    assert rows == [{'seq': 1, 'index': 1, 'ratio': D('100'),
                     'amount': D('0.00')}]


def test_jpy_tail_stays_on_last_period():
    """存量口径锁定：尾差归末期（非最大余数法）。"""
    rows = plan_periods(D('113001'), [D('40'), D('30'), D('30')], decimals=0)
    assert [row['amount'] for row in rows] == [
        D('45200'), D('33900'), D('33901')]


def test_mirror_keeps_negative_periods():
    """红字镜像：skip_non_positive=False，保留全部负额期次。"""
    rows = plan_periods(D('-100'), [D('40'), D('30'), D('30')],
                        decimals=2, skip_non_positive=False)
    assert [row['amount'] for row in rows] == [
        D('-40.00'), D('-30.00'), D('-30.00')]


def test_sign_multiplies_total():
    rows = plan_periods(D('100'), [D('40'), D('30'), D('30')],
                        decimals=2, skip_non_positive=False, sign=-1)
    assert [row['amount'] for row in rows] == [
        D('-40.00'), D('-30.00'), D('-30.00')]


@pytest.mark.parametrize('kwargs,rule', [
    (dict(ratios=[], decimals=2), 'SCHEDULE_RATIOS_EMPTY'),
    (dict(ratios=[D('100')], decimals=2, rounding='bankers'),
     'SCHEDULE_ROUNDING_INVALID'),
    (dict(ratios=[D('100')], decimals=9), 'SCHEDULE_DECIMALS_INVALID'),
    (dict(ratios=['abc'], decimals=2), 'SCHEDULE_NOT_NUMERIC'),
])
def test_plan_periods_rejects_invalid_input(kwargs, rule):
    with pytest.raises(ScheduleError) as error:
        plan_periods(D('100'), kwargs.pop('ratios'), **kwargs)
    assert error.value.rule == rule