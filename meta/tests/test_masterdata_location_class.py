# -*- coding: utf-8 -*-
"""主数据 P0 · 库位分类与 location/items 接线（2026-11-24）

依据: docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md
      §4.1 location 字段 / §4.2 location_class / §2.5 items.batch_tracked
      §5 MD-21 / MD-30

口径:
  - location_class 是 bin 的行为/容量模板；资格判定只看其布尔字段（SOT-19）
  - location_class_id 仅 bin、warehouse_role 仅 warehouse（MD-30）
  - hu_policy=required 与 allow_negative 互斥（MD-21）
"""
import os
import sys

import pytest
import yaml

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')

pytestmark = pytest.mark.unit


def _load(bo_id):
    with open(os.path.join(_SCHEMA_DIR, bo_id + '.yaml'), 'r',
              encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _enum_values(field):
    return [item.get('value') for item in field.get('enum_values') or []]


# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_location_class_schema_declared():
    schema = _load('location_class')
    assert schema['table_name'] == 'location_classes'
    assert schema['deletion_policy']['mode'] == 'restrict'

    required = {
        'code', 'name', 'is_storable', 'is_pickable', 'is_receiving',
        'is_staging', 'hu_policy', 'allow_negative', 'allow_mixed_item',
        'allow_mixed_batch', 'allow_mixed_status', 'prevent_multiple_owners',
        'allow_mixed_org', 'cycle_count_enabled', 'max_hu_count', 'max_qty',
        'max_weight', 'volumetric_method', 'stocking_role', 'status',
    }
    fields = {item['id'] for item in schema['fields']}
    assert required.issubset(fields), required - fields

    assert _enum_values(_field(schema, 'hu_policy')) == [
        'optional', 'required', 'forbidden']
    assert _enum_values(_field(schema, 'stocking_role')) == [
        'storage', 'line_side', 'consignment', 'quarantine']
    assert _enum_values(_field(schema, 'volumetric_method')) == [
        'dimensions', 'fixed_volume']

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['idx_location_class_code']['unique'] is True
    assert indexes['idx_location_class_stocking_role']['fields'] == [
        'stocking_role', 'status']


def test_location_fields_declared():
    schema = _load('location')
    fields = {item['id'] for item in schema.get('fields') or []}
    for name in ('location_class_id', 'pick_sequence', 'check_digit',
                 'warehouse_role'):
        assert name in fields, name

    assert _enum_values(_field(schema, 'warehouse_role')) == [
        'plant', 'storage', 'dc', 'store']
    assert _field(schema, 'warehouse_role').get('nullable') is True

    declared_guards = {item['name'] for item in schema.get('guards') or []}
    assert {'location_class_requires_bin',
            'warehouse_role_requires_warehouse'}.issubset(declared_guards)

    relation = {
        item['id']: item for item in schema.get('relations') or []
    }.get('location_to_class')
    assert relation and relation['target'] == 'location_class'


def test_items_batch_tracked_declared():
    schema = _load('items')
    field = _field(schema, 'batch_tracked')
    assert field is not None
    assert field['type'] == 'boolean'
    assert field.get('default') is False


# ────────────────────────────────────────
# 守卫层（纯函数，无 DB）
# ────────────────────────────────────────
def _ctx(params=None, old=None, declaration=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_create',
        params=params or {}, old_data=old or {},
        declaration=declaration or {})


def test_location_class_requires_bin_guard():
    from meta.core.guard_registry import location_class_requires_bin

    assert location_class_requires_bin(
        _ctx({'location_class_id': 1, 'location_type': 'bin'})).ok
    assert location_class_requires_bin(_ctx({})).ok

    failed = location_class_requires_bin(
        _ctx({'location_class_id': 1, 'location_type': 'zone'}))
    assert not failed.ok
    assert failed.field_name == 'location_class_id'

    # 局部更新：旧行是 warehouse，本次只传 class
    failed = location_class_requires_bin(
        _ctx({'location_class_id': 1}, old={'location_type': 'warehouse'}))
    assert not failed.ok


def test_warehouse_role_requires_warehouse_guard():
    from meta.core.guard_registry import warehouse_role_requires_warehouse

    assert warehouse_role_requires_warehouse(
        _ctx({'warehouse_role': 'plant', 'location_type': 'warehouse'})).ok
    assert warehouse_role_requires_warehouse(_ctx({})).ok

    failed = warehouse_role_requires_warehouse(
        _ctx({'warehouse_role': 'plant', 'location_type': 'site'}))
    assert not failed.ok
    assert failed.field_name == 'warehouse_role'


def test_location_class_policy_invariants_guard():
    from meta.core.guard_registry import location_class_policy_invariants

    assert location_class_policy_invariants(
        _ctx({'hu_policy': 'required', 'allow_negative': False})).ok
    assert location_class_policy_invariants(
        _ctx({'hu_policy': 'optional', 'allow_negative': True})).ok

    failed = location_class_policy_invariants(
        _ctx({'hu_policy': 'required', 'allow_negative': True}))
    assert not failed.ok
    assert failed.field_name == 'allow_negative'
