# -*- coding: utf-8 -*-
"""主数据 WMS 域合并测试（2026-11-24）

依据: docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md
  §2.5 items.batch_tracked / §4.1 location 字段 / §4.2 location_class
  §4.3 容器类型 / §4.4 编码格式 / §4.5 物料 P1 字段 / §4.6 work_area
  §4.7 锁定 / §4.9 root_hu_id / §4.10 工作中心与资源
  MD-21 / MD-22 / MD-23 / MD-24 / MD-25 / MD-27 / MD-28 / MD-29 / MD-30 / MD-32

合并来源（断言原样保留，仅共享 helper）:
  - test_masterdata_location_class.py
  - test_masterdata_stage_c.py
  - test_masterdata_work_area.py
  - test_masterdata_work_area_resource_group.py

口径:
  - location_class 是 bin 的行为/容量模板；资格判定只看其布尔字段（SOT-19）
  - location_class_id 仅 bin、warehouse_role 仅 warehouse（MD-30）
  - hu_policy=required 与 allow_negative 互斥（MD-21）
  - work_area 只挂单一 warehouse；成员关系唯一写点 = work_area_locations（MD-27/28）
  - 工作中心 = resource_group.group_kind='work_center'，不建独立 work_center 表；
    只允许挂叶子工作中心（C1/MD-32）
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

from meta.core.tenant_context import tenant_scope


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield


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


# ════════════════════════════════════════
# 源: test_masterdata_location_class.py
# ════════════════════════════════════════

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


# ════════════════════════════════════════
# 源: test_masterdata_stage_c.py
# ════════════════════════════════════════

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
def test_container_type_matches_hu_type_guard():
    from meta.core.guard_registry import container_type_matches_hu_type

    source = _StubSource(container_types={
        1: {'id': 1, 'category': 'pallet'},
        2: {'id': 2, 'category': 'carton'},
    })

    assert container_type_matches_hu_type(_ctx_update(
        {'container_type_id': 1, 'hu_type': 'pallet'}, source=source)).ok
    assert container_type_matches_hu_type(_ctx_update(
        {'hu_type': 'carton'}, source=source)).ok  # 未指定类型

    failed = container_type_matches_hu_type(_ctx_update(
        {'container_type_id': 2, 'hu_type': 'pallet'}, source=source))
    assert not failed.ok
    assert failed.field_name == 'container_type_id'

    missing = container_type_matches_hu_type(_ctx_update(
        {'container_type_id': 99, 'hu_type': 'pallet'}, source=source))
    assert not missing.ok

    # 局部更新：hu_type 来自旧行
    assert container_type_matches_hu_type(_ctx_update(
        {'container_type_id': 1}, old={'hu_type': 'pallet'},
        source=source)).ok


def test_inventory_lock_requires_scope_guard():
    from meta.core.guard_registry import inventory_lock_requires_scope

    failed = inventory_lock_requires_scope(_ctx_update({}))
    assert not failed.ok
    assert failed.field_name == 'item_id'

    assert inventory_lock_requires_scope(_ctx_update({'item_id': 5})).ok
    assert inventory_lock_requires_scope(_ctx_update({'serial_id': 7})).ok
    assert inventory_lock_requires_scope(_ctx_update(
        {'hu_id': 3}, old={'item_id': None})).ok


def test_items_batch_tracked_requires_batches_guard():
    from meta.core.guard_registry import items_batch_tracked_requires_batches

    # 有未带批次库存 → 拒绝开启
    failed = items_batch_tracked_requires_batches(_ctx_update(
        {'batch_tracked': True}, old={'id': 10, 'batch_tracked': False},
        source=_StubSource(unbalanced=3)))
    assert not failed.ok
    assert failed.field_name == 'batch_tracked'

    # 存量全部带批次 → 放行
    assert items_batch_tracked_requires_batches(_ctx_update(
        {'batch_tracked': True}, old={'id': 10, 'batch_tracked': False},
        source=_StubSource(unbalanced=0))).ok

    # 本就开启（未发生变化）→ 不重查
    assert items_batch_tracked_requires_batches(_ctx_update(
        {'name': 'x'}, old={'id': 10, 'batch_tracked': True},
        source=_StubSource(unbalanced=3))).ok

    # 缺数据源（精简夹具）→ fail-open
    assert items_batch_tracked_requires_batches(_ctx_update(
        {'batch_tracked': True}, old={'id': 10})).ok


def test_mixed_org_class_requires_null_location_org_guard():
    from meta.core.guard_registry import mixed_org_class_requires_null_location_org

    source = _StubSource(classes={
        1: {'id': 1, 'allow_mixed_org': True},
        2: {'id': 2, 'allow_mixed_org': False},
    })

    failed = mixed_org_class_requires_null_location_org(_ctx_update(
        {'location_class_id': 1, 'org_id': 9}, source=source))
    assert not failed.ok
    assert failed.field_name == 'org_id'

    assert mixed_org_class_requires_null_location_org(_ctx_update(
        {'location_class_id': 1}, old={'org_id': None}, source=source)).ok
    assert mixed_org_class_requires_null_location_org(_ctx_update(
        {'location_class_id': 2, 'org_id': 9}, source=source)).ok


def test_warehouse_reference_guard_supports_field_param():
    from meta.core.guard_registry import warehouse_reference_is_warehouse

    source = _StubSource(locations={
        1: {'id': 1, 'location_type': 'warehouse'},
        2: {'id': 2, 'location_type': 'zone'},
    })

    assert warehouse_reference_is_warehouse(_ctx_update(
        {'warehouse_id': 1}, source=source)).ok

    failed = warehouse_reference_is_warehouse(_ctx_update(
        {'wh_id': 2}, source=source,
        declaration={'params': {'warehouse_field': 'wh_id'}}))
    assert not failed.ok
    assert failed.field_name == 'wh_id'


# ════════════════════════════════════════
# 源: test_masterdata_work_area.py
# ════════════════════════════════════════

# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_work_area_schema_declared():
    schema = _load('work_area')
    assert schema['table_name'] == 'work_areas'
    assert schema['deletion_policy']['mode'] == 'restrict'

    fields = {item['id'] for item in schema['fields']}
    assert {'code', 'name', 'warehouse_id', 'area_type',
            'priority', 'status'} .issubset(fields)

    # warehouse_id 必填且不扩到 site
    warehouse = _field(schema, 'warehouse_id')
    assert warehouse['required'] is True
    assert warehouse['type'] == 'integer'
    assert 'nullable' not in warehouse

    # area_type 八值（SAP Activity Area 校准）
    assert _enum_values(_field(schema, 'area_type')) == [
        'pick', 'putaway', 'replenish', 'count',
        'quarantine', 'line_side', 'vas', 'staging']
    assert _field(schema, 'priority').get('default') == 100

    declared_guards = {item['name'] for item in schema.get('guards') or []}
    assert 'work_area_warehouse_is_warehouse' in declared_guards

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_work_area_code']['unique'] is True
    assert indexes['uq_work_area_code']['fields'] == ['warehouse_id', 'code']
    assert indexes['idx_work_area_type']['fields'] == [
        'warehouse_id', 'area_type', 'status']


def test_work_area_has_no_org_id():
    """SOT-20：作业区组织归属由 warehouse 派生，不建 org_id。"""
    schema = _load('work_area')
    assert _field(schema, 'org_id') is None
    assert 'org_scope' not in schema


def test_work_area_locations_schema_declared():
    schema = _load('work_area_locations')
    assert schema['table_name'] == 'work_area_locations'

    fields = {item['id'] for item in schema['fields']}
    assert {'work_area_id', 'location_id'}.issubset(fields)

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_work_area_location']['unique'] is True
    assert indexes['uq_work_area_location']['fields'] == [
        'work_area_id', 'location_id']
    assert indexes['idx_work_area_location_location']['fields'] == ['location_id']

    declared_guards = {item['name'] for item in schema.get('guards') or []}
    assert 'work_area_member_same_warehouse' in declared_guards

    relations = {item['id']: item for item in schema['relations']}
    assert relations['work_area_location_to_work_area']['target'] == 'work_area'
    assert relations['work_area_location_to_location']['target'] == 'location'


def test_location_has_no_work_area_backref():
    """MD-28：禁止 location.work_area_id 反向列（成员关系只在 work_area_locations）。"""
    schema = _load('location')
    fields = {item['id'] for item in schema.get('fields') or []}
    assert 'work_area_id' not in fields
    assert 'work_area' not in fields


# ────────────────────────────────────────
# 守卫层（桩数据源）
# ────────────────────────────────────────
def test_work_area_warehouse_guard():
    from meta.core.guard_registry import work_area_warehouse_is_warehouse

    source = _StubSource(locations={
        1: {'id': 1, 'parent_id': None, 'location_type': 'warehouse'},
        2: {'id': 2, 'parent_id': 1, 'location_type': 'zone'},
    })

    assert work_area_warehouse_is_warehouse(
        _ctx({'warehouse_id': 1}, source=source)).ok
    assert work_area_warehouse_is_warehouse(_ctx({})).ok  # 必填由元数据管

    failed = work_area_warehouse_is_warehouse(
        _ctx({'warehouse_id': 2}, source=source))
    assert not failed.ok
    assert failed.field_name == 'warehouse_id'

    missing = work_area_warehouse_is_warehouse(
        _ctx({'warehouse_id': 99}, source=source))
    assert not missing.ok
    assert missing.field_name == 'warehouse_id'

    # 缺表（夹具）时 fail-open
    assert work_area_warehouse_is_warehouse(
        _ctx({'warehouse_id': 1})).ok


def test_work_area_member_same_warehouse_guard():
    from meta.core.guard_registry import work_area_member_same_warehouse

    source = _StubSource(
        work_areas={10: {'id': 10, 'warehouse_id': 1}},
        locations={
            1: {'id': 1, 'parent_id': None, 'location_type': 'warehouse'},
            2: {'id': 2, 'parent_id': 1, 'location_type': 'warehouse'},
            100: {'id': 100, 'parent_id': 1, 'location_type': 'zone'},
            101: {'id': 101, 'parent_id': 100, 'location_type': 'bin'},
            201: {'id': 201, 'parent_id': 2, 'location_type': 'bin'},
        })

    # bin 沿 zone 上溯到 warehouse 1 == 作业区仓库 1
    assert work_area_member_same_warehouse(
        _ctx({'work_area_id': 10, 'location_id': 101}, source=source)).ok
    # zone 直接挂 warehouse 也合法
    assert work_area_member_same_warehouse(
        _ctx({'work_area_id': 10, 'location_id': 100}, source=source)).ok
    # 必填缺失不拦
    assert work_area_member_same_warehouse(_ctx({}, source=source)).ok

    # 跨仓成员被拒
    failed = work_area_member_same_warehouse(
        _ctx({'work_area_id': 10, 'location_id': 201}, source=source))
    assert not failed.ok
    assert failed.field_name == 'location_id'

    # 作业区不存在
    failed = work_area_member_same_warehouse(
        _ctx({'work_area_id': 99, 'location_id': 101}, source=source))
    assert not failed.ok
    assert failed.field_name == 'work_area_id'

    # 库位不存在 / 未接仓库
    failed = work_area_member_same_warehouse(
        _ctx({'work_area_id': 10, 'location_id': 999}, source=source))
    assert not failed.ok
    assert failed.field_name == 'location_id'

    # 局部更新：只传 location_id，work_area_id 来自旧行
    ok = work_area_member_same_warehouse(
        _ctx({'location_id': 101}, old={'work_area_id': 10}, source=source))
    assert ok.ok


def test_work_area_member_guard_fail_open_without_tables():
    from meta.core.guard_registry import work_area_member_same_warehouse

    # 无 data_source（精简夹具）→ 放行，不抛异常
    assert work_area_member_same_warehouse(
        _ctx({'work_area_id': 10, 'location_id': 101})).ok


# ════════════════════════════════════════
# 源: test_masterdata_work_area_resource_group.py
# ════════════════════════════════════════

# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_schema_declared():
    schema = _load('work_area_resource_group')
    assert schema['table_name'] == 'work_area_resource_groups'
    assert schema['hierarchy']['parent_field'] == 'work_area_id'
    assert schema['semantics']['category'] == 'auxiliary'

    fields = {item['id'] for item in schema['fields']}
    assert {'id', 'work_area_id', 'resource_group_id',
            'created_at', 'updated_at'} == fields

    assert _field(schema, 'work_area_id')['required'] is True
    assert _field(schema, 'resource_group_id')['required'] is True


def test_indexes_and_relations():
    schema = _load('work_area_resource_group')
    indexes = {item['name']: item for item in schema['indexes']}

    assert indexes['uq_work_area_resource_group']['unique'] is True
    assert indexes['uq_work_area_resource_group']['fields'] == [
        'work_area_id', 'resource_group_id']
    assert indexes['idx_war_group_resource_group']['fields'] == [
        'resource_group_id']

    targets = {item['target'] for item in schema['relations']}
    assert {'work_area', 'resource_group'} == targets


def test_guards_declared():
    schema = _load('work_area_resource_group')
    guards = {item['name']: item for item in schema['guards']}
    assert set(guards) == {
        'work_area_resource_group_is_leaf_work_center',
        'work_area_resource_group_same_warehouse',
    }
    for guard in guards.values():
        assert 'crud_create' in guard['actions']
        assert 'crud_update' in guard['actions']


def test_guard_registered():
    """守卫必须在 registry 中注册，否则 schema 校验会失败。"""
    from meta.core import guard_registry  # noqa: F401
    from meta.core.guard_registry import GUARDS

    for name in ('work_area_resource_group_is_leaf_work_center',
                 'work_area_resource_group_same_warehouse'):
        assert name in GUARDS


def test_ui_three_layers():
    schema = _load('work_area_resource_group')
    ui = schema['ui_view_config']
    assert ui['skip_auto_menu'] is True
    assert set(['list', 'form', 'detail']).issubset(ui)

    column = ui['list']['columns'][0]
    assert column['field'] == 'resource_group_id'
    assert column['render_as'] == 'association'
    assert column['target_type'] == 'resource_group'


# ────────────────────────────────────────
# C1 / C2 裁决层
# ────────────────────────────────────────
def test_no_standalone_work_center_schema():
    """C1：不建独立 work_center 表，工作中心由 resource_group 承载。"""
    assert not os.path.exists(os.path.join(_SCHEMA_DIR, 'work_center.yaml'))

    group = _load('resource_group')
    assert group['table_name'] == 'resource_groups'
    assert '工作中心' in group['description'] or \
        '工作中心' in (group.get('semantics', {}).get('aliases') or [])


def test_task_has_executor_resource_id():
    """C2：任务执行人可关联资源主数据（弱引用，不建外键）。"""
    task = _load('task')
    field = _field(task, 'executor_resource_id')
    assert field is not None
    assert field['type'] == 'integer'
    assert field.get('nullable') is True

    relation_sources = {item['source_field']
                        for item in task.get('relations') or []}
    assert 'executor_resource_id' not in relation_sources


# ════════════════════════════════════════
# 共享桩数据源
# ════════════════════════════════════════
class _StubSource:
    """按 SQL 前缀返回预置行；未命中即断言，防止守卫静默写错查询。"""

    def __init__(self, container_types=None, locations=None,
                 classes=None, unbalanced=0, work_areas=None):
        self.container_types = container_types or {}
        self.locations = locations or {}
        self.classes = classes or {}
        self.unbalanced = unbalanced
        self.work_areas = work_areas or {}

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        key = params[0] if params else None
        if text.startswith('select id, category from container_types'):
            row = self.container_types.get(key)
            return [row] if row else []
        if text.startswith('select id, parent_id, location_type from locations'):
            row = self.locations.get(key)
            return [row] if row else []
        if text.startswith('select id, location_type from locations'):
            row = self.locations.get(key)
            return [row] if row else []
        if text.startswith('select id, allow_mixed_org from location_classes'):
            row = self.classes.get(key)
            return [row] if row else []
        if text.startswith('select id, warehouse_id from work_areas'):
            row = self.work_areas.get(key)
            return [row] if row else []
        if text.startswith('select count(*) as cnt from inventory_balances'):
            return [{'cnt': self.unbalanced}]
        raise AssertionError('unexpected sql: {0}'.format(sql))


def _ctx(params=None, old=None, source=None, declaration=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_create',
        params=params or {}, old_data=old or {},
        data_source=source, declaration=declaration or {})


def _ctx_update(params=None, old=None, source=None, declaration=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_update',
        params=params or {}, old_data=old or {},
        data_source=source, declaration=declaration or {})