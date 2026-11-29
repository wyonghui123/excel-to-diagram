# -*- coding: utf-8 -*-
"""行匹配分配原语单测（CAP-13 / U-D5）。"""

from decimal import Decimal

from meta.core.line_matcher import available, distribute


class TestAvailable:
    def test_subtract_and_convert(self):
        assert available('10', Decimal('3.5')) == Decimal('6.5')
        assert available(None) == Decimal('0')
        assert available('10', None) == Decimal('10')

    def test_floor_zero(self):
        assert available(2, 5) == Decimal('0')
        assert available(2, 5, floor_zero=False) == Decimal('-3')


class TestDistribute:
    def test_fifo_fills_in_order(self):
        takes, shortage = distribute(
            12, [('a', 5), ('b', 10), ('c', 10)])
        assert takes == [('a', Decimal('5')), ('b', Decimal('7'))]
        assert shortage == Decimal('0')

    def test_shortage_is_reported(self):
        takes, shortage = distribute(9, [('a', 4), ('b', 3)])
        assert takes == [('a', Decimal('4')), ('b', Decimal('3'))]
        assert shortage == Decimal('2')

    def test_skips_empty_and_negative_anchors(self):
        takes, shortage = distribute(
            5, [('a', 0), ('b', -2), ('c', '5')])
        assert takes == [('c', Decimal('5'))]
        assert shortage == Decimal('0')

    def test_epsilon_absorbs_tail(self):
        takes, shortage = distribute(
            10.00005, [('a', 10)], epsilon=Decimal('0.0001'))
        assert takes == [('a', Decimal('10'))]
        assert shortage == Decimal('0')

        takes, shortage = distribute(
            10.01, [('a', 10)], epsilon=Decimal('0.0001'))
        assert shortage == Decimal('0.01')

    def test_zero_or_negative_required(self):
        assert distribute(0, [('a', 5)]) == ([], Decimal('0'))
        assert distribute(-3, [('a', 5)]) == ([], Decimal('0'))

    def test_empty_anchors_all_shortage(self):
        takes, shortage = distribute(3, [])
        assert takes == []
        assert shortage == Decimal('3')