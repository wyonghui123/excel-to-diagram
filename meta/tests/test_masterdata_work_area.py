# -*- coding: utf-8 -*-
"""主数据 P1 · 作业区 work_area / work_area_locations（2026-11-24）

依据: docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md
      §4.6 work_area 字段与约束 / MD-27 成员同仓 / MD-28 禁反向列

口径:
  - work_area 只挂单一 warehouse（warehouse_id 必填，引用 location_type='warehouse'）
  - 成员关系唯一写点 = work_area_locations；禁止 location.work_area_id
  - 成员库位派生 warehouse 必须等于 work_area.warehouse_id（MD-27）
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
class _StubSource:
    """按 SQL 前缀返回预置行；未命中即断言，防止守卫静默写错查询。"""

    def __init__(self, locations=None, work_areas=None):
        self.locations = locations or {}
        self.work_areas = work_areas or {}

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        key = params[0] if params else None
        if text.startswith('select id, parent_id, location_type from locations'):
            row = self.locations.get(key)
            return [row] if row else []
        if text.startswith('select id, location_type from locations'):
            row = self.locations.get(key)
            return [row] if row else []
        if text.startswith('select id, warehouse_id from work_areas'):
            row = self.work_areas.get(key)
            return [row] if row else []
        raise AssertionError('unexpected sql: {0}'.format(sql))


def _ctx(params=None, old=None, source=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_create',
        params=params or {}, old_data=old or {},
        data_source=source)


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
