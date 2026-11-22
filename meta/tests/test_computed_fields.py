# -*- coding: utf-8 -*-
"""[DP-04 2026-11-22] 声明式计算字段测试。"""
from types import SimpleNamespace

import pytest

from meta.core.computed_fields import apply_computed


def _obj(*decls):
    return SimpleNamespace(computed=list(decls))


def test_no_declaration_returns_empty():
    assert apply_computed(SimpleNamespace(computed=[]), [{'amount': 1}]) == {}


@pytest.mark.parametrize('aggregate,expected', [
    ('sum', 6.0), ('min', 1.0), ('max', 3.0), ('avg', 2.0), ('count', 3),
])
def test_aggregates(aggregate, expected):
    obj = _obj({'field': 'v', 'from': 'lines',
                'aggregate': aggregate, 'source_field': 'amount'})
    rows = [{'amount': 1}, {'amount': 2}, {'amount': 3}]
    assert apply_computed(obj, rows)['v'] == expected


def test_scale_rounding():
    obj = _obj({'field': 'v', 'from': 'lines', 'aggregate': 'avg',
                'source_field': 'amount', 'scale': 2})
    rows = [{'amount': 1}, {'amount': 2}]
    assert apply_computed(obj, rows)['v'] == 1.5


def test_empty_lines():
    obj = _obj(
        {'field': 'qty', 'from': 'lines', 'aggregate': 'sum', 'source_field': 'qty'},
        {'field': 'avg', 'from': 'lines', 'aggregate': 'avg', 'source_field': 'qty'},
    )
    result = apply_computed(obj, [])
    assert result['qty'] == 0.0
    assert result['avg'] is None


def test_unknown_aggregate_is_skipped():
    obj = _obj({'field': 'v', 'from': 'lines', 'aggregate': 'median',
                'source_field': 'amount'})
    assert apply_computed(obj, [{'amount': 1}]) == {}


def test_consignment_settlement_declares_totals():
    """[DP-04] 结算单合计由声明驱动。"""
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object('consignment_settlement')
    fields = {item['field'] for item in obj.computed}
    assert fields == {'total_qty', 'total_amount'}
