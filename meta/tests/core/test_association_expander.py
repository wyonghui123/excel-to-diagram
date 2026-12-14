# -*- coding: utf-8 -*-
"""关联 expand 场景：详情页/列表页用 1 次 IN 查询替代 N+1。

业务场景（对齐 ``unified_query_facade`` 里的 expand 分支）：

  S1 ``?expand=user(id,name):products(id,name)`` 解析成多条规范
  S2 N 条主记录 expand 同一关联 → 只发 1 条 IN 查询，按外键注入
  S3 外键为空的主记录 → 注入 ``None``（保留 key，前端好判断"没有关联"）
  S4 白名单字段 → SELECT 只取指定列，tuple 结果按字段名回填
  S5 深度超限跳过、关联数超限截断——绝不放大查询
  S6 元数据没声明关联 → 退化默认 ``<assoc>_id`` 外键，仍能工作
  S7 关联查询失败 → 只记日志，主结果不被打断

该模块此前覆盖率为 0%：只在 ``unified_query_facade`` 的函数内延迟导入触达。
"""
import types

import pytest

from meta.core.association_expander import (
    AssociationExpander,
    ExpandSpec,
    parse_expand_specs,
)

pytestmark = pytest.mark.unit


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _FakeDS:
    """记录 SQL，按预设返回行；``fail=True`` 模拟关联表不可用。"""

    def __init__(self, rows=None, fail=False):
        self.queries = []
        self._rows = rows or []
        self._fail = fail

    def execute(self, sql, params=None):
        self.queries.append({'sql': sql, 'params': params})
        if self._fail:
            raise RuntimeError('no such table: sys_users')
        return _Cursor(self._rows)


class _FakeModelRegistry:
    def __init__(self, metas):
        self._metas = metas

    def get(self, entity_type):
        return self._metas.get(entity_type)


class _FakeFramework:
    def __init__(self, metas):
        self.models = types.SimpleNamespace(registry=_FakeModelRegistry(metas))


def _assoc(name, **overrides):
    base = {
        'name': name,
        'target_entity': f'{name}s',
        'target_table': f'{name}s',
        'source_key': f'{name}_id',
        'target_pk': 'id',
        'type': 'many_to_one',
    }
    base.update(overrides)
    return types.SimpleNamespace(**base)


def _make_expander(ds, metas=None):
    expander = AssociationExpander(data_source=ds)
    expander._meta_registry = _FakeFramework(metas or {})
    return expander


# ────────────────────── S1 解析 expand 参数 ──────────────────────

def test_parse_expand_specs_cases():
    specs = parse_expand_specs('user(id,name):products(id,name)')
    assert [(s.path, s.fields) for s in specs] == [
        ('user', ['id', 'name']), ('products', ['id', 'name'])]

    # 无括号 → 全字段；顶层逗号也可作分隔符
    assert [s.path for s in parse_expand_specs('user,products')] == ['user', 'products']
    assert parse_expand_specs('user')[0].fields is None

    # 括号内的逗号不能被当顶层分隔符
    assert [s.path for s in parse_expand_specs('user(a,b),profile')] == ['user', 'profile']

    assert parse_expand_specs('') == []
    assert parse_expand_specs(' : , ') == []
    assert parse_expand_specs('user()')[0].fields == []


# ────────────────── S2 一次 IN 查询替代 N+1 ──────────────────

def test_expand_single_in_query_for_all_items():
    ds = _FakeDS(rows=[{'id': 7, 'name': '张三'}, {'id': 8, 'name': '李四'}])
    meta = types.SimpleNamespace(associations=[
        _assoc('user', source_key='owner_id', target_table='sys_users')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [
        {'id': 1, 'owner_id': 7},
        {'id': 2, 'owner_id': 8},
        {'id': 3, 'owner_id': 7},  # 同一外键复用，不能重复查
    ]

    ret = expander.expand(items, [ExpandSpec(path='user')], 'ticket')

    assert ret is items  # in-place 注入
    assert len(ds.queries) == 1
    assert ds.queries[0]['sql'] == 'SELECT * FROM sys_users WHERE id IN (?, ?)'
    assert set(ds.queries[0]['params']) == {7, 8}
    assert items[0]['user']['name'] == '张三'
    assert items[1]['user']['name'] == '李四'
    assert items[2]['user']['name'] == '张三'


# ──────────────── S3 空外键保留 key 注入 None ────────────────

def test_null_fk_injects_none_and_skips_value():
    ds = _FakeDS(rows=[{'id': 7, 'name': '张三'}])
    meta = types.SimpleNamespace(associations=[_assoc('user', source_key='owner_id')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [{'id': 1, 'owner_id': None}, {'id': 2, 'owner_id': 7}]

    expander.expand(items, [ExpandSpec(path='user')], 'ticket')

    assert ds.queries[0]['sql'].endswith('WHERE id IN (?)')  # 空外键不进 IN 列表
    assert items[0]['user'] is None
    assert items[0]['user'] is None and 'user' in items[0]
    assert items[1]['user']['name'] == '张三'


# ──────────── S4 白名单字段 + tuple 行回填 ────────────

def test_field_whitelist_selects_columns_and_maps_tuple_rows():
    ds = _FakeDS(rows=[(7, '张三', 'https://avatar/7.png')])
    meta = types.SimpleNamespace(associations=[_assoc('user', source_key='owner_id')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [{'id': 1, 'owner_id': 7}]

    expander.expand(items, [ExpandSpec(path='user', fields=['id', 'name', 'avatar'])], 'ticket')

    assert ds.queries[0]['sql'] == (
        'SELECT "id", "name", "avatar" FROM users WHERE id IN (?)')
    assert items[0]['user'] == {'id': 7, 'name': '张三', 'avatar': 'https://avatar/7.png'}


# ──────────────── S5 深度/数量上限护栏 ────────────────

def test_too_deep_expand_is_skipped():
    ds = _FakeDS(rows=[{'id': 7}])
    expander = _make_expander(ds, {'ticket': types.SimpleNamespace(associations=[])})

    expander.expand([{'id': 1, 'a_id': 7}], [ExpandSpec(path='a.b.c.d')], 'ticket')

    assert ds.queries == []  # 深度 4 > MAX_NESTED_DEPTH(3)，一条查询都不发


def test_too_many_expands_are_truncated():
    ds = _FakeDS(rows=[])
    expander = _make_expander(ds, {'ticket': types.SimpleNamespace(associations=[])})
    expands = [ExpandSpec(path=f'a{i}') for i in range(12)]
    items = [{'id': 1, **{f'a{i}_id': 100 + i for i in range(12)}}]

    expander.expand(items, expands, 'ticket')

    assert len(ds.queries) == AssociationExpander.MAX_ASSOCS


# ──────────── S6 元数据未声明关联时的兜底 ────────────

def test_fallback_when_metadata_declares_no_association():
    ds = _FakeDS(rows=[{'id': 7, 'name': '张三'}])
    expander = _make_expander(ds, {'ticket': types.SimpleNamespace(associations=[])})
    items = [{'id': 1, 'user_id': 7}]

    expander.expand(items, [ExpandSpec(path='user')], 'ticket')

    # 兜底：外键 = user_id，目标表 = user
    assert ds.queries[0]['sql'] == 'SELECT * FROM user WHERE id IN (?)'
    assert items[0]['user']['name'] == '张三'


def test_unknown_entity_type_returns_items_untouched():
    ds = _FakeDS(rows=[{'id': 7}])
    expander = _make_expander(ds, {})  # 元数据里没有 ticket
    expander._meta_registry = object()  # 结构不兼容 → 走 AttributeError 兜底

    items = [{'id': 1, 'user_id': 7}]
    assert expander.expand(items, [ExpandSpec(path='user')], 'ticket') is items
    assert 'user' not in items[0]


# ──────────── S7 关联查询失败不打断主结果 ────────────

def test_related_query_failure_keeps_main_items():
    ds = _FakeDS(fail=True)
    meta = types.SimpleNamespace(associations=[_assoc('user', source_key='owner_id')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [{'id': 1, 'owner_id': 7}]

    ret = expander.expand(items, [ExpandSpec(path='user')], 'ticket')

    assert ret == [{'id': 1, 'owner_id': 7}]
    assert 'user' not in items[0]


# ──────────── 双层路径：只注入第一层（文档化行为） ────────────

def test_nested_path_injects_first_level_only():
    ds = _FakeDS(rows=[{'id': 5, 'name': '张三'}])
    meta = types.SimpleNamespace(associations=[_assoc('user', source_key='owner_id')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [{'id': 1, 'owner_id': 5}]

    expander.expand(items, [ExpandSpec(path='user.profile')], 'ticket')

    assert items[0]['user'] == {'id': 5, 'name': '张三'}
    assert 'profile' not in items[0]['user']


def test_empty_items_or_expands_is_noop():
    ds = _FakeDS()
    expander = _make_expander(ds)

    assert expander.expand([], [ExpandSpec(path='user')], 'ticket') == []
    assert expander.expand([{'id': 1}], [], 'ticket') == [{'id': 1}]
    assert ds.queries == []


def test_empty_path_spec_is_ignored():
    ds = _FakeDS()
    expander = _make_expander(ds, {'ticket': types.SimpleNamespace(associations=[])})

    expander.expand([{'id': 1}], [ExpandSpec(path='')], 'ticket')

    assert ds.queries == []


def test_tuple_rows_without_fields_map_to_id_only():
    ds = _FakeDS(rows=[(7,)])
    meta = types.SimpleNamespace(associations=[_assoc('user', source_key='owner_id')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [{'id': 1, 'owner_id': 7}]

    expander.expand(items, [ExpandSpec(path='user')], 'ticket')

    assert items[0]['user'] == {'id': 7}


def test_missing_fk_field_skips_query():
    ds = _FakeDS(rows=[{'id': 7}])
    meta = types.SimpleNamespace(associations=[_assoc('user', source_key='owner_id')])
    expander = _make_expander(ds, {'ticket': meta})
    items = [{'id': 1}]  # 主结果里根本没有 owner_id 列

    expander.expand(items, [ExpandSpec(path='user')], 'ticket')

    assert ds.queries == []
    assert 'user' not in items[0]


def test_expand_failure_is_logged_not_raised(monkeypatch):
    ds = _FakeDS()
    expander = _make_expander(ds, {'ticket': types.SimpleNamespace(associations=[])})
    items = [{'id': 1, 'user_id': 7}]

    def _boom(*args, **kwargs):
        raise ValueError('metadata corrupted')

    monkeypatch.setattr(AssociationExpander, '_expand_one', _boom)

    assert expander.expand(items, [ExpandSpec(path='user')], 'ticket') is items

