# -*- coding: utf-8 -*-
"""行汇总内核测试（CAP-18 / U-B2）。

覆盖：分组 / 不分组 / 空值与空串 / 字符串数值 / 舍入 / 非法字面量 / 空集合。
"""

from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.core.rollup import sum_by_key, sum_values


def test_sum_by_key_groups_by_key():
    rows = [
        {'order_id': 1, 'qty': Decimal('1.5')},
        {'order_id': 1, 'qty': '2.5'},
        {'order_id': 2, 'qty': 4},
    ]
    assert sum_by_key(rows, 'order_id', 'qty', decimals=2) == {
        1: Decimal('4.00'), 2: Decimal('4.00')}


def test_sum_by_key_without_key_returns_single_total():
    rows = [{'qty': 1}, {'qty': 2}]
    assert sum_by_key(rows, None, 'qty') == {None: Decimal('3.00')}


def test_sum_treats_none_and_blank_as_zero():
    rows = [{'qty': None}, {'qty': ''}, {'qty': 5}]
    assert sum_values(rows, 'qty') == Decimal('5.00')


def test_sum_ignores_missing_field_as_zero():
    rows = [{'qty': 2}, {'other': 9}]
    assert sum_values(rows, 'qty') == Decimal('2.00')


def test_sum_accepts_quantity_decimals():
    rows = [{'qty': '1.2345'}, {'qty': '0.0005'}]
    assert sum_values(rows, 'qty', decimals=4) == Decimal('1.2350')


def test_sum_rounds_once_after_total():
    rows = [{'amount': '0.005'}, {'amount': '0.005'}]
    assert sum_values(rows, 'amount', decimals=2) == Decimal('0.01')


def test_sum_empty_returns_zero():
    assert sum_values([], 'qty') == Decimal('0.00')
    assert sum_by_key([], 'k', 'qty') == {}


def test_sum_rejects_invalid_literal():
    with pytest.raises(ValueError):
        sum_values([{'qty': 'abc'}], 'qty')