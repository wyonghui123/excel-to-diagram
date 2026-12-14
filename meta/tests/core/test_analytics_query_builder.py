# -*- coding: utf-8 -*-
"""分析查询构建器场景：虚拟字段当维度做分组聚合。

业务场景（对齐 ``special_routes_api`` 的统计端点）：

  S1 物理字段 GROUP BY + 聚合度量
  S2 虚拟字段（``semantics.filter_transform.sql_expr``）→ SQL 表达式当维度，并自动补 JOIN
  S3 过滤操作符映射（eq/ne/in/not_in/未知）+ NULL 特判（``IS NULL`` / ``IS NOT NULL``）
  S4 排序 + LIMIT 拼装
  S5 未知维度、非法聚合函数被忽略；无维度无度量 → 显式报错
  S6 execute() 按 cursor.description 把行映射成 dict

该模块此前覆盖率为 0%：只在统计端点函数内延迟导入触达。
"""
import types

import pytest

from meta.core.analytics_query_builder import AnalyticsQueryBuilder
from meta.core.models import FieldStorage

pytestmark = pytest.mark.unit


class _Cursor:
    def __init__(self, rows, description):
        self._rows = rows
        self.description = description

    def fetchall(self):
        return list(self._rows)


class _FakeDS:
    def __init__(self, rows=None, description=None):
        self.queries = []
        self._rows = rows or []
        self._description = description or [('cnt',)]

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        return _Cursor(self._rows, self._description)


def _field(field_id, db_column=None, storage=FieldStorage.STORED, sql_expr=None):
    semantics = types.SimpleNamespace(filter_transform={'sql_expr': sql_expr}) if sql_expr else None
    return types.SimpleNamespace(
        id=field_id, db_column=db_column, storage=storage, semantics=semantics)


def _meta(fields=(), table='value_stream_relations'):
    return types.SimpleNamespace(table_name=table, fields=list(fields))


# ─────────────── S1 物理维度 + 度量 ───────────────

def test_group_by_physical_dimension_with_measures():
    meta = _meta(fields=[
        _field('relation_code', db_column='relation_code'),
        _field('id', db_column='id'),
    ])

    sql, params = (AnalyticsQueryBuilder(_FakeDS(), meta)
                   .dimension('relation_code')
                   .measure('id', 'count')
                   .build_sql())

    assert sql == ('SELECT relation_code AS relation_code, COUNT(id) AS count_id '
                   'FROM value_stream_relations r GROUP BY relation_code')
    assert params == []


def test_count_distinct_and_column_fallback():
    meta = _meta(fields=[_field('target_bo_id')])  # 无 db_column → 回退 field_id

    sql, _ = (AnalyticsQueryBuilder(_FakeDS(), meta)
              .measure('target_bo_id', 'count_distinct', 'uniq_target')
              .build_sql())

    assert 'COUNT(DISTINCT target_bo_id) AS uniq_target' in sql


# ─────────────── S2 虚拟字段维度 ───────────────

def test_virtual_dimension_uses_sql_expression_and_required_joins():
    expr = "CASE WHEN bo1.id IS NOT NULL THEN 'source' ELSE 'target' END"
    meta = _meta(fields=[
        _field('category_label', storage=FieldStorage.VIRTUAL, sql_expr=expr),
        _field('id', db_column='id'),
    ])

    sql, _ = (AnalyticsQueryBuilder(_FakeDS(), meta)
              .dimension('category_label')
              .measure('id', 'COUNT', 'cnt')
              .build_sql())

    assert f'({expr}) AS category_label' in sql
    assert f'GROUP BY ({expr})' in sql
    # 虚拟字段自动补齐 6 个 LEFT JOIN（source/target 的 BO/SM/SD）
    assert sql.count('LEFT JOIN') == 6
    assert 'LEFT JOIN business_objects bo1 ON r.source_bo_id = bo1.id' in sql
    assert 'LEFT JOIN sub_domains sd2 ON sm2.sub_domain_id = sd2.id' in sql


# ─────────────── S3 过滤操作符 ───────────────

def test_filter_operators_and_null_handling():
    meta = _meta(fields=[
        _field('relation_code', db_column='relation_code'),
        _field('category_type', db_column='category_type'),
    ])

    sql, params = (AnalyticsQueryBuilder(_FakeDS(), meta)
                   .dimension('relation_code')
                   .filter('relation_code', 'eq', 'CALLS')
                   .filter('category_type', 'in', ['A', 'B'])
                   .filter('category_type', 'ne', None)
                   .filter('relation_code', 'weird_op', 3)
                   .build_sql())

    assert 'WHERE relation_code = ?' in sql
    assert 'category_type IN (?, ?)' in sql
    assert 'category_type IS NOT NULL' in sql
    assert sql.count('relation_code = ?') == 2  # 未知操作符退化为 '='
    assert params == ['CALLS', 'A', 'B', 3]


def test_in_filter_accepts_scalar_and_eq_null():
    meta = _meta(fields=[_field('relation_code', db_column='relation_code')])

    sql, params = (AnalyticsQueryBuilder(_FakeDS(), meta)
                   .dimension('relation_code')
                   .filter('relation_code', 'in', 'CALLS')
                   .filter('relation_code', 'eq', None)
                   .build_sql())

    assert 'relation_code IN (?)' in sql
    assert 'relation_code IS NULL' in sql
    assert params == ['CALLS']


# ─────────────── S4 排序 + LIMIT ───────────────

def test_order_by_and_limit_are_appended():
    meta = _meta(fields=[_field('relation_code', db_column='relation_code')])

    sql, _ = (AnalyticsQueryBuilder(_FakeDS(), meta)
              .dimension('relation_code')
              .order_by('relation_code', 'DESC')
              .limit(5)
              .build_sql())

    assert sql.endswith('GROUP BY relation_code ORDER BY relation_code DESC LIMIT 5')


# ─────────────── S5 非法输入 ───────────────

def test_unknown_dimension_and_invalid_aggregation_are_ignored():
    meta = _meta(fields=[_field('id', db_column='id')])
    builder = AnalyticsQueryBuilder(_FakeDS(), meta)

    builder.dimension('ghost').measure('id', 'MEDIAN')

    with pytest.raises(ValueError):
        builder.build_sql()


def test_not_in_filter_maps_to_not_in():
    meta = _meta(fields=[_field('relation_code', db_column='relation_code')])

    sql, params = (AnalyticsQueryBuilder(_FakeDS(), meta)
                   .dimension('relation_code')
                   .filter('relation_code', 'not_in', [1, 2])
                   .build_sql())

    assert 'relation_code NOT IN (?, ?)' in sql
    assert params == [1, 2]


# ─────────────── S6 execute 映射 ───────────────

def test_execute_maps_rows_by_cursor_description():
    ds = _FakeDS(rows=[('CALLS', 12)], description=[('category_label',), ('cnt',)])
    meta = _meta(fields=[
        _field('category_label', db_column='category_label'),
        _field('id', db_column='id'),
    ])

    rows = (AnalyticsQueryBuilder(ds, meta)
            .dimension('category_label')
            .measure('id', 'COUNT', 'cnt')
            .execute())

    assert rows == [{'category_label': 'CALLS', 'cnt': 12}]
    assert len(ds.queries) == 1
