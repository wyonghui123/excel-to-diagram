# -*- coding: utf-8 -*-
"""Dim Scope 关系层级包容场景（SAP 风格 hierarchical inclusion）。

业务场景：

  S1 关系另一头的 BO 被引入 → 沿 BO→SM→SD→D 反推补齐完整层级
  S2 关系用 camelCase 键（``sourceBoId``/``targetBoId``）也能识别
  S3 关系缺一端 → 直接忽略，不浪费查询
  S4 层级查询失败 → 只退化为"不补层级"，已引入的 BO 不丢
  S5 初始 scope 为空 → 不发起任何查询

该模块此前覆盖率为 0%：只在图表视图/维度 scope 派生的函数内延迟导入触达。
"""
import pytest

from meta.services.dim_scope_relationship_includer import DimScopeRelationshipIncluder

pytestmark = pytest.mark.unit


class _Row:
    def __init__(self, value):
        self._value = value

    def fetchone(self):
        return None if self._value is None else (self._value,)


class _FakeDS:
    """按表名返回层级外键：``tables={'business_objects': {474: 140}}``。"""

    def __init__(self, tables=None, fail_tables=()):
        self.tables = tables or {}
        self.fail_tables = set(fail_tables)
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        for table in self.fail_tables:
            if f'FROM {table}' in sql:
                raise RuntimeError(f'{table} is locked')
        for table, mapping in self.tables.items():
            if f'FROM {table}' in sql:
                return _Row(mapping.get(params[0]))
        return _Row(None)


def _scope(**kwargs):
    scope = {'domain_ids': [], 'sub_domain_ids': [], 'sm_ids': [], 'bo_ids': []}
    scope.update(kwargs)
    return scope


# ─────────────── S1 关系 + 层级反推 ───────────────

def test_relationship_pulls_peer_bo_then_full_hierarchy():
    ds = _FakeDS({
        'business_objects': {474: 140},
        'service_modules': {140: 9},
        'sub_domains': {9: 704},
    })
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(
        _scope(domain_ids=[703], bo_ids=[471]),
        [{'source_bo_id': 471, 'target_bo_id': 474}],
    )

    # 关系另一头 474 → sm 140 → sd 9 → d 704 全部顺着层级带出来
    assert out['bo'] == {471, 474}
    assert out['sm'] == {140}
    assert out['sd'] == {9}
    assert out['d'] == {703, 704}
    assert all(isinstance(v, set) for v in out.values())


def test_reverse_direction_is_supported():
    ds = _FakeDS({'business_objects': {471: 100}})
    includer = DimScopeRelationshipIncluder(ds)

    # 只有 target 在 scope 内，source 应被引入
    out = includer.expand(_scope(bo_ids=[474]), [{'source_bo_id': 471, 'target_bo_id': 474}])

    assert out['bo'] == {471, 474}
    assert out['sm'] == {100}


# ─────────────── S2 camelCase 键 ───────────────

def test_camel_case_relationship_keys_are_recognised():
    ds = _FakeDS({'business_objects': {474: 140}})
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(
        _scope(bo_ids=[471]),
        [{'sourceBoId': 471, 'targetBoId': 474}],
    )

    assert out['bo'] == {471, 474}
    assert out['sm'] == {140}


# ─────────────── S3 关系缺一端 ───────────────

def test_incomplete_relationship_is_ignored():
    ds = _FakeDS()
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(
        _scope(bo_ids=[1]),
        [{'source_bo_id': 1}, {'target_bo_id': 2}, {}],
    )

    # 缺一端的关系不引入任何 BO；只会为已有的 bo 1 查一次层级（拿不到 SM）
    assert out['bo'] == {1}
    assert out['sm'] == set() and out['sd'] == set() and out['d'] == set()
    assert len(ds.queries) == 1


# ─────────────── S4 层级查询失败 ───────────────

def test_hierarchy_lookup_failure_keeps_bo_expansion():
    ds = _FakeDS({'business_objects': {474: 140}}, fail_tables=('business_objects',))
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(
        _scope(bo_ids=[471]),
        [{'source_bo_id': 471, 'target_bo_id': 474}],
    )

    # 关系扩展成功，层级反查失败 → 只少了 sm/sd/d，不抛异常
    assert out['bo'] == {471, 474}
    assert out['sm'] == set()
    assert out['sd'] == set()


# ─────────────── S5 空 scope ───────────────

def test_empty_initial_scope_does_nothing():
    ds = _FakeDS()
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand({}, [{'source_bo_id': 1, 'target_bo_id': 2}])

    assert out == {'d': set(), 'sd': set(), 'sm': set(), 'bo': set()}
    assert ds.queries == []


def test_multi_hop_relationship_chain_converges():
    ds = _FakeDS({
        'business_objects': {2: 20, 3: 30},
        'service_modules': {20: 200, 30: 300},
        'sub_domains': {200: 2000, 300: 3000},
    })
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(
        _scope(bo_ids=[1]),
        [
            {'source_bo_id': 1, 'target_bo_id': 2},
            {'source_bo_id': 2, 'target_bo_id': 3},  # 第二轮才可达
        ],
    )

    assert out['bo'] == {1, 2, 3}
    assert out['sm'] == {20, 30}
    assert out['d'] == {2000, 3000}


def test_sm_to_sd_lookup_failure_keeps_sm():
    ds = _FakeDS({'business_objects': {1: 20}}, fail_tables=('service_modules',))
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(_scope(bo_ids=[1]), [])

    # SM 已带出，但 SD 反查失败 → 只少了 SD/D，不抛异常
    assert out['sm'] == {20}
    assert out['sd'] == set() and out['d'] == set()


def test_sd_to_domain_lookup_failure_keeps_sd():
    ds = _FakeDS(
        {'business_objects': {1: 20}, 'service_modules': {20: 9}},
        fail_tables=('sub_domains',),
    )
    includer = DimScopeRelationshipIncluder(ds)

    out = includer.expand(_scope(bo_ids=[1]), [])

    assert out['sm'] == {20}
    assert out['sd'] == {9}
    assert out['d'] == set()
