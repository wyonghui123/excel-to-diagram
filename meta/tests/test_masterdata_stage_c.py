# -*- coding: utf-8 -*-
"""主数据 P1 · Stage C 声明与守卫（2026-11-24）

依据: docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md
      §4.3 容器类型 / §4.4 编码格式 / §4.5 物料 P1 字段 / §4.7 锁定
      MD-22 / MD-23 / MD-24 / MD-25
"""
import os
import sys

import pytest
import yaml

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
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


def _guards(schema):
    return {item['name'] for item in schema.get('guards') or []}


# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_container_type_declared():
    schema = _load('container_type')
    assert schema['table_name'] == 'container_types'
    assert schema['deletion_policy']['mode'] == 'restrict'

    # MD-22 前置：category 必须与 handling_unit.hu_type 同值域
    hu = _load('handling_unit')
    assert _enum_values(_field(schema, 'category')) == \
        _enum_values(_field(hu, 'hu_type'))

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['idx_container_type_code']['unique'] is True

    restrict_targets = {
        item['table'] for item in schema['deletion_policy']['restrict_on']}
    assert {'handling_units', 'location_class_container_types'} <= restrict_targets


def test_handling_unit_container_type_ref():
    schema = _load('handling_unit')
    field = _field(schema, 'container_type_id')
    assert field is not None
    assert field['nullable'] is True
    assert 'container_type_matches_hu_type' in _guards(schema)
    relations = {item['id']: item for item in schema['relations']}
    assert relations['handling_unit_to_container_type']['target'] == 'container_type'


def test_pack_spec_line_container_type_ref():
    """B5 pack_spec_line.container_type_id 引用存在性校验（spec §6.1）。"""
    schema = _load('pack_spec_line')
    field = _field(schema, 'container_type_id')
    assert field is not None
    assert field['nullable'] is True
    source = (field.get('value_help') or {}).get('source') or {}
    assert source.get('type') == 'bo'
    assert source.get('target_bo') == 'container_type'
    relations = {item['id']: item for item in schema['relations']}
    ref = relations['pack_spec_line_to_container_type']
    assert ref['target'] == 'container_type'
    assert ref['source_field'] == 'container_type_id'
    assert ref['cardinality'] == 'N:1'


def test_location_class_container_type_declared():
    schema = _load('location_class_container_type')
    assert schema['table_name'] == 'location_class_container_types'
    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_location_class_container_type']['unique'] is True
    assert indexes['uq_location_class_container_type']['fields'] == [
        'location_class_id', 'container_type_id']


def test_location_format_declared():
    schema = _load('location_format')
    assert schema['table_name'] == 'location_formats'
    assert _field(schema, 'warehouse_id')['nullable'] is True
    assert 'warehouse_reference_is_warehouse' in _guards(schema)
    assert schema['deletion_policy']['cascade_delete'] == [
        'location_format_segments']

    segment = _load('location_format_segment')
    assert segment['table_name'] == 'location_format_segments'
    assert _field(segment, 'length')['required'] is True
    assert _field(segment, 'pad_char')['default'] == '0'
    indexes = {item['name']: item for item in segment['indexes']}
    assert indexes['uq_location_format_segment_seq']['unique'] is True


def test_items_stage_c_fields():
    schema = _load('items')
    assert _field(schema, 'batch_tracked')['required'] is True
    assert _field(schema, 'shelf_life_days')['nullable'] is True
    assert _enum_values(_field(schema, 'abc_class')) == ['A', 'B', 'C']
    assert _field(schema, 'volume')['nullable'] is True
    assert 'items_batch_tracked_requires_batches' in _guards(schema)


def test_derived_fields_readonly():
    """§4.1 object_level 与 §4.9 root_hu_id 均为服务派生只读。"""
    level = _field(_load('location'), 'object_level')
    assert level['semantics'].get('derived') is True
    assert level['semantics'].get('readonly') is True

    root = _field(_load('handling_unit'), 'root_hu_id')
    assert root['semantics'].get('derived') is True
    assert root['semantics'].get('readonly') is True


def test_master_data_ui_three_layers_and_permissions():
    """meta-ui-view-config：主数据对象必须同时声明 list / form / detail 与权限码。"""
    for bo_id in ('location_class', 'work_area', 'container_type',
                  'location_format', 'lock_code', 'inventory_lock'):
        schema = _load(bo_id)
        view = schema.get('ui_view_config') or {}
        assert 'list' in view, bo_id
        assert 'form' in view, bo_id
        assert 'detail' in view, bo_id

        permissions = schema.get('category_config') or {}
        assert permissions.get('create_permission') == bo_id + ':create', bo_id
        assert permissions.get('update_permission') == bo_id + ':update', bo_id
        assert permissions.get('delete_permission') == bo_id + ':delete', bo_id


def test_lock_code_declared():
    schema = _load('lock_code')
    assert schema['table_name'] == 'lock_codes'
    assert _enum_values(_field(schema, 'scope_level')) == [
        'org', 'warehouse', 'location', 'hu', 'item', 'batch']
    for flag in ('block_planning', 'block_reservation', 'block_pick',
                 'block_ship', 'block_receipt', 'block_count'):
        assert _field(schema, flag)['required'] is True, flag


def test_inventory_lock_declared():
    schema = _load('inventory_lock')
    assert schema['table_name'] == 'inventory_locks'
    assert schema['org_scope']['field'] == 'org_id'
    assert 'inventory_lock_requires_scope' in _guards(schema)
    assert _enum_values(_field(schema, 'status')) == [
        'active', 'released', 'expired']

    transitions = {item['action']: item for item in schema['transitions']}
    assert transitions['release']['to'] == 'released'


# ────────────────────────────────────────
# 守卫层（桩数据源）
# ────────────────────────────────────────
class _StubSource:
    def __init__(self, container_types=None, locations=None,
                 classes=None, unbalanced=0):
        self.container_types = container_types or {}
        self.locations = locations or {}
        self.classes = classes or {}
        self.unbalanced = unbalanced

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        key = params[0] if params else None
        if text.startswith('select id, category from container_types'):
            row = self.container_types.get(key)
            return [row] if row else []
        if text.startswith('select id, location_type from locations'):
            row = self.locations.get(key)
            return [row] if row else []
        if text.startswith('select id, allow_mixed_org from location_classes'):
            row = self.classes.get(key)
            return [row] if row else []
        if text.startswith('select count(*) as cnt from inventory_balances'):
            return [{'cnt': self.unbalanced}]
        raise AssertionError('unexpected sql: {0}'.format(sql))


def _ctx(params=None, old=None, source=None, declaration=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_update',
        params=params or {}, old_data=old or {},
        data_source=source, declaration=declaration or {})


def test_container_type_matches_hu_type_guard():
    from meta.core.guard_registry import container_type_matches_hu_type

    source = _StubSource(container_types={
        1: {'id': 1, 'category': 'pallet'},
        2: {'id': 2, 'category': 'carton'},
    })

    assert container_type_matches_hu_type(_ctx(
        {'container_type_id': 1, 'hu_type': 'pallet'}, source=source)).ok
    assert container_type_matches_hu_type(_ctx(
        {'hu_type': 'carton'}, source=source)).ok  # 未指定类型

    failed = container_type_matches_hu_type(_ctx(
        {'container_type_id': 2, 'hu_type': 'pallet'}, source=source))
    assert not failed.ok
    assert failed.field_name == 'container_type_id'

    missing = container_type_matches_hu_type(_ctx(
        {'container_type_id': 99, 'hu_type': 'pallet'}, source=source))
    assert not missing.ok

    # 局部更新：hu_type 来自旧行
    assert container_type_matches_hu_type(_ctx(
        {'container_type_id': 1}, old={'hu_type': 'pallet'},
        source=source)).ok


def test_inventory_lock_requires_scope_guard():
    from meta.core.guard_registry import inventory_lock_requires_scope

    failed = inventory_lock_requires_scope(_ctx({}))
    assert not failed.ok
    assert failed.field_name == 'item_id'

    assert inventory_lock_requires_scope(_ctx({'item_id': 5})).ok
    assert inventory_lock_requires_scope(_ctx({'serial_id': 7})).ok
    assert inventory_lock_requires_scope(_ctx(
        {'hu_id': 3}, old={'item_id': None})).ok


def test_items_batch_tracked_requires_batches_guard():
    from meta.core.guard_registry import items_batch_tracked_requires_batches

    # 有未带批次库存 → 拒绝开启
    failed = items_batch_tracked_requires_batches(_ctx(
        {'batch_tracked': True}, old={'id': 10, 'batch_tracked': False},
        source=_StubSource(unbalanced=3)))
    assert not failed.ok
    assert failed.field_name == 'batch_tracked'

    # 存量全部带批次 → 放行
    assert items_batch_tracked_requires_batches(_ctx(
        {'batch_tracked': True}, old={'id': 10, 'batch_tracked': False},
        source=_StubSource(unbalanced=0))).ok

    # 本就开启（未发生变化）→ 不重查
    assert items_batch_tracked_requires_batches(_ctx(
        {'name': 'x'}, old={'id': 10, 'batch_tracked': True},
        source=_StubSource(unbalanced=3))).ok

    # 缺数据源（精简夹具）→ fail-open
    assert items_batch_tracked_requires_batches(_ctx(
        {'batch_tracked': True}, old={'id': 10})).ok


def test_mixed_org_class_requires_null_location_org_guard():
    from meta.core.guard_registry import mixed_org_class_requires_null_location_org

    source = _StubSource(classes={
        1: {'id': 1, 'allow_mixed_org': True},
        2: {'id': 2, 'allow_mixed_org': False},
    })

    failed = mixed_org_class_requires_null_location_org(_ctx(
        {'location_class_id': 1, 'org_id': 9}, source=source))
    assert not failed.ok
    assert failed.field_name == 'org_id'

    assert mixed_org_class_requires_null_location_org(_ctx(
        {'location_class_id': 1}, old={'org_id': None}, source=source)).ok
    assert mixed_org_class_requires_null_location_org(_ctx(
        {'location_class_id': 2, 'org_id': 9}, source=source)).ok


def test_warehouse_reference_guard_supports_field_param():
    from meta.core.guard_registry import warehouse_reference_is_warehouse

    source = _StubSource(locations={
        1: {'id': 1, 'location_type': 'warehouse'},
        2: {'id': 2, 'location_type': 'zone'},
    })

    assert warehouse_reference_is_warehouse(_ctx(
        {'warehouse_id': 1}, source=source)).ok

    failed = warehouse_reference_is_warehouse(_ctx(
        {'wh_id': 2}, source=source,
        declaration={'params': {'warehouse_field': 'wh_id'}}))
    assert not failed.ok
    assert failed.field_name == 'wh_id'
