# -*- coding: utf-8 -*-
"""[DP-04 2026-11-22] 声明式计算字段测试。"""
from types import SimpleNamespace

import pytest

from meta.core.computed_fields import (
    ComputedSourceUnresolved,
    apply_computed,
    resolve_computed_sources,
)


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


# ─────────────────────────────────────────────────────────────
# [§23.8 改造 1] from 对象引用 + 反向索引 + fail-closed
# ─────────────────────────────────────────────────────────────

def _meta(obj_id, table, *, relations=(), parent_object='', hierarchy=None,
          fields=(), computed=()):
    return SimpleNamespace(
        id=obj_id, table_name=table, relations=list(relations),
        parent_object=parent_object, hierarchy=hierarchy,
        fields=[SimpleNamespace(id=name) for name in fields],
        computed=list(computed))


def _rel(target, source_field, relation_type='reference'):
    return SimpleNamespace(relation_type=relation_type, target_object=target,
                           source_field=source_field, target_field='id',
                           cardinality='N:1')


class _Registry:
    def __init__(self, objects):
        self._objects = {item.id: item for item in objects}

    def all(self):
        return list(self._objects.values())

    def get(self, object_id):
        return self._objects.get(object_id)


_TOTAL = {'field': 'total_qty', 'from': 'settlement_line',
          'aggregate': 'sum', 'source_field': 'qty'}


def _settlement_registry(*children, **parent_kwargs):
    parent = _meta('settlement', 'settlements', computed=[dict(_TOTAL)],
                   **parent_kwargs)
    return _Registry([parent, *children])


def test_from_object_reference_resolves_child_table():
    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  parent_object='settlement', fields=['id', 'qty'])
    parent = _settlement_registry(child).get('settlement')

    source = resolve_computed_sources(parent, _settlement_registry(child))[0].source
    assert (source.object, source.table, source.source_field, source.target_field) \
        == ('settlement_line', 'settlement_lines', 'settlement_id', 'id')


def test_lines_alias_takes_first_candidate():
    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  fields=['id', 'qty'])
    parent = _meta('settlement', 'settlements', computed=[
        dict(_TOTAL, **{'from': 'lines'})])
    reg = _Registry([parent, child])

    source = resolve_computed_sources(parent, reg)[0].source
    assert source.object == 'settlement_line'


def test_line_suffix_and_hierarchy_field_is_detail():
    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  hierarchy={'parent_field': 'settlement_id'},
                  fields=['id', 'qty'])
    parent = _meta('settlement', 'settlements', computed=[dict(_TOTAL)])
    source = resolve_computed_sources(parent, _Registry([parent, child]))[0].source
    assert source.priority == 2


def test_plain_reference_is_not_detail():
    """普通引用父 BO 的表（如 party_archive）不得被误当明细。"""
    archive = _meta('party_archive', 'party_archives',
                    relations=[_rel('party', 'party_id')])
    parent = _meta('party', 'parties', computed=[dict(_TOTAL, field='v',
                                                      **{'from': 'lines'})])
    with pytest.raises(ComputedSourceUnresolved) as exc:
        resolve_computed_sources(parent, _Registry([parent, archive]))
    assert exc.value.code == 'COMPUTED_SOURCE_UNRESOLVED'


def test_ambiguous_explicit_reference_fails_closed():
    child = _meta('settlement_line', 'settlement_lines', fields=['id', 'qty'],
                  hierarchy={'parent_field': 'legacy_settlement_id'},
                  relations=[_rel('settlement', 'settlement_id'),
                             _rel('settlement', 'legacy_settlement_id')])
    parent = _meta('settlement', 'settlements', computed=[dict(_TOTAL)])
    with pytest.raises(ComputedSourceUnresolved):
        resolve_computed_sources(parent, _Registry([parent, child]))


def test_unknown_object_fails_closed():
    parent = _meta('settlement', 'settlements', computed=[dict(_TOTAL)])
    with pytest.raises(ComputedSourceUnresolved) as exc:
        resolve_computed_sources(parent, _Registry([parent]))
    assert exc.value.code == 'COMPUTED_SOURCE_UNRESOLVED'


def test_missing_source_field_fails_closed():
    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  fields=['id'])  # 缺 qty
    parent = _meta('settlement', 'settlements', computed=[dict(_TOTAL)])
    with pytest.raises(ComputedSourceUnresolved):
        resolve_computed_sources(parent, _Registry([parent, child]))


def test_real_schema_resolves_settlement_detail():
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object('consignment_settlement')
    resolved = resolve_computed_sources(obj)
    assert {item.source.table for item in resolved} == {'consignment_settlement_lines'}
    assert {item.source.source_field for item in resolved} == {'settlement_id'}


# ─────────────────────────────────────────────────────────────
# [§23.8 改造 2] 读路径自动套用：按来源取行 + 单次取数
# ─────────────────────────────────────────────────────────────

def test_apply_with_sources_fetches_each_source_once():
    from meta.core.computed_fields import apply_computed_with_sources

    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  parent_object='settlement', fields=['id', 'qty'])
    parent = _meta('settlement', 'settlements', computed=[
        dict(_TOTAL),
        {'field': 'line_count', 'from': 'settlement_line',
         'aggregate': 'count'},
    ])
    resolved = resolve_computed_sources(parent, _Registry([parent, child]))

    calls = []

    def fetch(source, filters=()):
        calls.append(source.object)
        return [{'qty': 2}, {'qty': 3}]

    values = apply_computed_with_sources(parent, resolved, fetch)
    assert values == {'total_qty': 5.0, 'line_count': 2}
    assert calls == ['settlement_line']


# ─────────────────────────────────────────────────────────────
# [§23.13] 单表 AND 谓词过滤
# ─────────────────────────────────────────────────────────────

def test_filter_narrows_rows_before_aggregate():
    obj = _obj(
        {'field': 'good_qty', 'aggregate': 'sum', 'source_field': 'qty',
         'filter': {'field': 'defect_type', 'op': '=', 'value': 'good'}},
        {'field': 'defect_count', 'aggregate': 'count',
         'filter': [{'field': 'defect_type', 'op': '!=', 'value': 'good'},
                    {'field': 'qty', 'op': '>', 'value': 1}]},
    )
    rows = [
        {'qty': 3, 'defect_type': 'good'},
        {'qty': 2, 'defect_type': 'process_defect'},
        {'qty': 1, 'defect_type': 'material_defect'},
    ]
    result = apply_computed(obj, rows)
    assert result['good_qty'] == 3.0
    assert result['defect_count'] == 1


def test_filter_like_is_case_insensitive():
    obj = _obj({'field': 'v', 'aggregate': 'sum', 'source_field': 'qty',
                'filter': {'field': 'code', 'op': 'LIKE', 'value': 'OP%'}})
    rows = [{'qty': 2, 'code': 'op-10'}, {'qty': 5, 'code': 'other'}]
    assert apply_computed(obj, rows)['v'] == 2.0


def test_filter_unknown_field_fails_closed():
    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  fields=['id', 'qty', 'defect_type'])
    parent = _meta('settlement', 'settlements', computed=[
        {'field': 'v', 'from': 'settlement_line', 'aggregate': 'sum',
         'source_field': 'qty',
         'filter': {'field': 'nope', 'op': '=', 'value': 1}},
    ])
    with pytest.raises(ComputedSourceUnresolved):
        resolve_computed_sources(parent, _Registry([parent, child]))


def test_filter_unknown_operator_fails_closed():
    child = _meta('settlement_line', 'settlement_lines',
                  relations=[_rel('settlement', 'settlement_id')],
                  fields=['id', 'qty', 'defect_type'])
    parent = _meta('settlement', 'settlements', computed=[
        {'field': 'v', 'from': 'settlement_line', 'aggregate': 'sum',
         'source_field': 'qty',
         'filter': {'field': 'defect_type', 'op': 'in', 'value': ['good']}},
    ])
    with pytest.raises(ComputedSourceUnresolved):
        resolve_computed_sources(parent, _Registry([parent, child]))


def test_filter_sql_renders_literal_and_placeholder():
    from meta.core.computed_fields import ComputedFilter, filter_sql

    filters = (ComputedFilter(field='defect_type', op='=', value='good'),
               ComputedFilter(field='qty', op='>=', value=1))
    assert filter_sql(filters) == ('defect_type = ? AND qty >= ?',
                                   ['good', 1])
    assert filter_sql(filters, literal=True)[0] == \
        "defect_type = 'good' AND qty >= 1"


def test_auto_eligible_requires_column_on_detail():
    """多跳 / 明细上没有该列 → 不自动（§23.10），由服务层手写。"""
    from meta.core.computed_fields import (
        ComputedSource, ResolvedComputed, is_auto_eligible)

    child = _meta('settlement_line', 'settlement_lines',
                  parent_object='settlement', fields=['id'])
    reg = _Registry([child])
    source = ComputedSource(object='settlement_line', table='settlement_lines',
                            source_field='settlement_id', target_field='id',
                            priority=2)
    item = ResolvedComputed(field='total_qty', aggregate='sum',
                            source_field='qty', scale=None, source=source)
    assert is_auto_eligible(item, reg) is False

    count_item = ResolvedComputed(field='line_count', aggregate='count',
                                  source_field=None, scale=None, source=source)
    assert is_auto_eligible(count_item, reg) is True
