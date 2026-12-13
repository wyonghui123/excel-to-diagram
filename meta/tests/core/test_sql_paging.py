# -*- coding: utf-8 -*-
"""`meta.core.sql_paging` 单元测试：行工厂兼容与参数顺序。"""
import pytest

from meta.core.sql_paging import count_value, first_value, page_query

pytestmark = pytest.mark.unit


class _FakeDS:
    """按 SQL 内容分流返回 count 行 / 取页行，并记录绑定参数。"""

    def __init__(self, count_row=None, rows=None):
        self._count_row = count_row
        self._rows = rows if rows is not None else []
        self.calls = []

    def query(self, sql, params):
        self.calls.append((sql, list(params)))
        if 'COUNT' in sql:
            return [] if self._count_row is None else [self._count_row]
        return self._rows


def test_first_value_dict_tuple_and_none():
    assert first_value({'COUNT(*)': 3}) == 3
    assert first_value((7,)) == 7
    assert first_value(None) is None
    assert first_value([]) is None


def test_count_value_dict_row():
    ds = _FakeDS(count_row={'n': 12})
    assert count_value(ds, 'SELECT COUNT(*) AS n FROM t', ['x']) == 12
    assert ds.calls[0][1] == ['x']


def test_count_value_empty_and_null_rows():
    assert count_value(_FakeDS(count_row=None), 'SELECT COUNT(*) FROM t') == 0
    assert count_value(_FakeDS(count_row={'n': None}), 'SELECT COUNT(*) FROM t') == 0


def test_page_query_appends_limit_offset_after_params():
    rows = [{'id': 1}, {'id': 2}]
    ds = _FakeDS(count_row=(5,), rows=rows)
    total, got = page_query(
        ds, 'SELECT COUNT(*) FROM t WHERE a = ?',
        'SELECT id FROM t WHERE a = ? ORDER BY id LIMIT ? OFFSET ?',
        ['a1'], limit=2, offset=4)
    assert total == 5
    assert got == rows
    assert ds.calls[0][1] == ['a1']
    assert ds.calls[1][1] == ['a1', 2, 4]


def test_page_query_none_params_and_tuple_row():
    ds = _FakeDS(count_row=(0,), rows=[])
    total, got = page_query(ds, 'SELECT COUNT(*) FROM t',
                            'SELECT id FROM t LIMIT ? OFFSET ?',
                            None, limit=10, offset=0)
    assert total == 0
    assert got == []
    assert ds.calls[0][1] == []
    assert ds.calls[1][1] == [10, 0]