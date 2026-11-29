# -*- coding: utf-8 -*-
"""费率记录匹配原语单测（CAP-09 / U-D1）。"""

from meta.core.rate_record_match import (
    in_window,
    is_blank,
    keys_match,
    order_key,
    select_band,
)


class TestInWindow:
    def test_open_upper_bound_excludes_end_date(self):
        rec = {'valid_from': '2026-01-01', 'valid_to': '2026-06-30'}
        assert in_window(rec, '2026-01-01')
        assert in_window(rec, '2026-06-29')
        assert not in_window(rec, '2026-06-30')

    def test_inclusive_upper_bound_keeps_end_date(self):
        rec = {'valid_from': '2026-01-01', 'valid_to': '2026-06-30'}
        assert in_window(rec, '2026-06-30', end_inclusive=True)
        assert not in_window(rec, '2026-07-01', end_inclusive=True)

    def test_blank_date_disables_filter(self):
        rec = {'valid_from': '2026-01-01', 'valid_to': '2026-06-30'}
        assert in_window(rec, None)

    def test_missing_bounds_are_unbounded(self):
        assert in_window({}, '2026-01-01')
        assert in_window({'valid_from': '2026-01-02'}, '2026-01-01') is False


class TestKeysMatch:
    def test_all_dims_required(self):
        keys = {'customer': 1001, 'material': 'M001'}
        assert keys_match(keys, {'customer': 1001}) == 1
        assert keys_match(keys, {'customer': 1001, 'material': 'M001'}) == 2
        assert keys_match(keys, {'customer': 1001, 'material': 'M002'}) is None
        assert keys_match(keys, {'warehouse': 9}) is None

    def test_skip_blank_only_compares_declared(self):
        keys = {'supplier_party_id': 7, 'item_id': None, 'defect_type': 'good'}
        assert keys_match(
            keys, {'supplier_party_id': 7, 'item_id': None},
            skip_blank=True,
        ) == 1
        assert keys_match(
            keys, {'supplier_party_id': 8}, skip_blank=True,
        ) is None

    def test_custom_comparator(self):
        keys = {'item_id': '42'}
        assert keys_match(
            keys, {'item_id': 42},
            compare={'item_id': lambda actual, wanted: int(actual) == int(wanted)},
        ) == 1


class TestOrderKey:
    def test_priority_then_id_asc(self):
        assert order_key(2, 10) < order_key(3, 1)
        assert order_key(1, 2) < order_key(1, 3)

    def test_score_first_and_id_desc(self):
        high = order_key(100, 1, score=2, id_desc=True)
        low = order_key(1, 99, score=1, id_desc=True)
        assert high < low
        assert order_key(100, 5, score=1, id_desc=True) < \
            order_key(100, 4, score=1, id_desc=True)

    def test_valid_from_tiebreak_prefers_later_start(self):
        early = order_key(100, 1, '2026-01-01', score=1, id_desc=True)
        late = order_key(100, 2, '2026-03-01', score=1, id_desc=True)
        assert late < early


class TestSelectBand:
    BANDS = [
        {'qty_from': 0, 'qty_to': 9},
        {'qty_from': 10, 'qty_to': 19},
        {'qty_from': 20, 'qty_to': None},
    ]

    def test_upper_inclusive_by_default(self):
        assert select_band(self.BANDS, 9) == [self.BANDS[0]]
        assert select_band(self.BANDS, 19) == [self.BANDS[1]]

    def test_upper_exclusive(self):
        assert select_band(self.BANDS, 10, upper_inclusive=False) == [self.BANDS[1]]
        # [0, 9) 不含上界 ⇒ 9 不属于第一档
        assert select_band(self.BANDS, 9, upper_inclusive=False) == []

    def test_custom_keys_and_bad_qty(self):
        scale = [{'from': 0, 'to': 5, 'rate': 1.0}]
        assert select_band(scale, 4, lower_key='from', upper_key='to',
                           upper_inclusive=False) == scale
        assert select_band(scale, None) == []
        assert select_band(scale, 6, lower_key='from', upper_key='to',
                           upper_inclusive=False) == []

    def test_is_blank(self):
        assert is_blank(None) and is_blank('') and is_blank(0) and is_blank('0')
        assert not is_blank(1)