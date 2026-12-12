# -*- coding: utf-8 -*-
"""WMS 主数据守卫（W-A · W2 / W3 / W4，2026-11-29）

依据: docs/specs/spec-wms-work-execution-impl-2026-11-23.md §15.3
  W2 ``pack_spec_mixing_dimensions_valid`` —— 混装维度词表（MD-34）
  W3 ``hu_nesting_invariants`` —— HU 嵌套不变量（MD-36）
  W4 库位级混装与容器级混装双作用域独立、互不覆盖
"""

import inspect
import os

import pytest
import yaml

from meta.core.container_rules import MIXING_DIMENSIONS
from meta.core.guard_registry import (
    GuardContext, hu_nesting_invariants, pack_spec_mixing_dimensions_valid)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    'schemas')


def _load(bo_id):
    with open(os.path.join(_SCHEMA_DIR, bo_id + '.yaml'), 'r',
              encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def _guard_names(schema):
    return {item['name'] for item in schema.get('guards') or []}


class _StubSource:
    """只认 HU 父链查询；其他业务 SQL 一律报错，便于证明无越界读取。"""

    def __init__(self, hus=None):
        self.hus = hus or {}
        self.queries = []

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        self.queries.append(text)
        if text.startswith('select id, org_id, parent_hu_id from handling_units'):
            row = self.hus.get(params[0])
            return [row] if row else []
        if 'control_parameter' in text:
            return []  # 参数表缺省 → 守卫回退代码默认值
        raise AssertionError('unexpected sql: {0}'.format(sql))


class _MissingTableSource:
    """任何查询都失败（精简夹具 / 缺表）—— 守卫应 fail-open。"""

    def query(self, sql, params=()):
        raise RuntimeError('no such table')


def _ctx(params=None, old=None, source=None):
    return GuardContext(
        object_id='handling_unit', action='crud_update',
        params=params or {}, old_data=old or {}, data_source=source)


# ----------------------------------------------------------------------
# W2 混装维度词表
# ----------------------------------------------------------------------
def test_mixing_dimensions_wordlist_is_single_source():
    assert set(MIXING_DIMENSIONS) == {'item_id', 'batch_id', 'org_id'}


def test_pack_spec_declares_mixing_guard():
    assert 'pack_spec_mixing_dimensions_valid' in _guard_names(_load('pack_spec'))


def test_pack_mixing_accepts_valid_list_and_json_string():
    assert pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ['item_id', 'batch_id']})).ok
    assert pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': '["batch_id"]'})).ok


def test_pack_mixing_empty_or_null_passes():
    assert pack_spec_mixing_dimensions_valid(_ctx({})).ok
    assert pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': None})).ok
    assert pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ''})).ok
    assert pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': []})).ok


def test_pack_mixing_rejects_unknown_dimension():
    failed = pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ['batch_id', 'stock_status']}))
    assert not failed.ok
    assert failed.field_name == 'mixing_constraint'


def test_pack_mixing_rejects_non_array_and_non_string():
    assert not pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': {'batch_id': 1}})).ok
    assert not pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': '[1, 2]'})).ok
    assert not pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ['']})).ok


def test_pack_mixing_rejects_duplicates_and_over_limit():
    assert not pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ['batch_id', 'batch_id']})).ok
    over = ['item_id', 'batch_id', 'org_id'] + \
        ['item_id', 'batch_id', 'org_id', 'item_id', 'batch_id', 'org_id']
    assert not pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': over})).ok


def test_pack_mixing_rejects_invalid_json():
    failed = pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': '[batch_id'}))
    assert not failed.ok
    assert failed.field_name == 'mixing_constraint'


def test_pack_mixing_guard_reuses_wordlist_constant():
    """守卫内不得再写第二份维度字面量（单一事实 §15.7-7）。"""
    source = inspect.getsource(pack_spec_mixing_dimensions_valid)
    assert 'MIXING_DIMENSIONS' in source
    assert "'item_id'" not in source
    assert "'batch_id'" not in source


# ----------------------------------------------------------------------
# W3 HU 嵌套不变量
# ----------------------------------------------------------------------
def test_handling_unit_declares_nesting_guard():
    assert 'hu_nesting_invariants' in _guard_names(_load('handling_unit'))


def test_hu_nesting_no_parent_passes():
    assert hu_nesting_invariants(_ctx({'id': 1, 'org_id': 1})).ok


def test_hu_nesting_rejects_self_parent():
    failed = hu_nesting_invariants(_ctx({'id': 5, 'parent_hu_id': 5}))
    assert not failed.ok
    assert failed.field_name == 'parent_hu_id'


def test_hu_nesting_rejects_missing_parent():
    source = _StubSource({})
    failed = hu_nesting_invariants(
        _ctx({'id': 1, 'org_id': 1, 'parent_hu_id': 99}, source=source))
    assert not failed.ok
    assert failed.field_name == 'parent_hu_id'


def test_hu_nesting_rejects_cross_org():
    source = _StubSource({
        2: {'id': 2, 'org_id': 2, 'parent_hu_id': None}})
    failed = hu_nesting_invariants(
        _ctx({'id': 1, 'org_id': 1, 'parent_hu_id': 2}, source=source))
    assert not failed.ok
    assert failed.field_name == 'parent_hu_id'


def test_hu_nesting_rejects_cycle():
    # 更新行 1 指向 2，而 2 已经指向 1 → 成环
    source = _StubSource({
        2: {'id': 2, 'org_id': 1, 'parent_hu_id': 1}})
    failed = hu_nesting_invariants(
        _ctx({'id': 1, 'org_id': 1, 'parent_hu_id': 2}, source=source))
    assert not failed.ok
    assert '成环' in failed.message


def test_hu_nesting_rejects_over_default_depth():
    # 默认上限 8：9 层祖先链必须拒绝
    hus = {index: {'id': index, 'org_id': 1,
                   'parent_hu_id': index + 1 if index < 9 else None}
           for index in range(1, 10)}
    source = _StubSource(hus)
    failed = hu_nesting_invariants(
        _ctx({'id': 100, 'org_id': 1, 'parent_hu_id': 1}, source=source))
    assert not failed.ok
    assert '深度' in failed.message


def test_hu_nesting_accepts_legal_chain_and_ignores_root_snapshot():
    source = _StubSource({
        5: {'id': 5, 'org_id': 1, 'parent_hu_id': 4},
        4: {'id': 4, 'org_id': 1, 'parent_hu_id': None}})
    assert hu_nesting_invariants(_ctx(
        {'id': 100, 'org_id': 1, 'parent_hu_id': 5,
         'root_hu_id': 999},  # root 由服务派生，守卫不参与
        source=source)).ok


def test_hu_nesting_fail_open_when_table_missing():
    assert hu_nesting_invariants(_ctx(
        {'id': 1, 'org_id': 1, 'parent_hu_id': 2},
        source=_MissingTableSource())).ok


# ----------------------------------------------------------------------
# W4 双作用域独立（库位级 vs 容器级）
# ----------------------------------------------------------------------
def test_location_and_container_mixing_scopes_are_independent():
    # 库位级事实：允许混批次（location_class.allow_mixed_batch）
    location_fields = {item['id']: item
                       for item in _load('location_class')['fields']}
    assert location_fields['allow_mixed_batch']['type'] == 'boolean'

    # 容器级事实：pack_spec.mixing_constraint 受词表守卫约束
    pack = _load('pack_spec')
    pack_fields = {item['id']: item for item in pack['fields']}
    assert pack_fields['mixing_constraint']['type'] == 'json'
    assert 'pack_spec_mixing_dimensions_valid' in _guard_names(pack)

    # 同一 SKU：库位允许混批次 + 包装按批次换箱，两者同时成立且互不读取。
    source = _StubSource()
    assert pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ['batch_id']}, source=source)).ok
    assert source.queries == []  # 容器级守卫不读库位分类

    # 库位级维度（如库存状态）不得被当成容器级维度顶替。
    assert not pack_spec_mixing_dimensions_valid(
        _ctx({'mixing_constraint': ['stock_status']})).ok


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(pytest.main([__file__, '-q']))
