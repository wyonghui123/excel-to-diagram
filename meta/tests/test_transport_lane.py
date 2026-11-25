# -*- coding: utf-8 -*-
"""运输域 P1 · Stage B（2026-11-24）

依据: docs/specs/spec-transport-foundation-p1-2026-11-24.md
      §2.5 transport_service / §2.6 transport_lane / §2.10 location 扩展
      §3.2 端点解析 / §4 守卫

口径:
  - 端点 = 层级 + 编码，不硬绑 location 外键
  - location 层级校验库位存在且启用；城市/省/国家校验 region 编码
  - postal3 / postal5 / zone 在 P1 不校验字典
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


# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_transport_service_declared():
    schema = _load('transport_service')
    assert schema['table_name'] == 'transport_services'
    assert schema['semantics']['category'] == 'core_entity'

    fields = {item['id'] for item in schema['fields']}
    assert {'id', 'code', 'name', 'transport_mode_id', 'carrier_id',
            'transit_days', 'transit_hours', 'cutoff_time', 'calendar_id',
            'status', 'description',
            'created_at', 'updated_at'} == fields
    assert _field(schema, 'code')['unique'] is True
    assert _field(schema, 'carrier_id')['nullable'] is True

    guards = {item['name'] for item in schema['guards']}
    assert guards == {'carrier_transport_mode_supported',
                      'transport_service_transit_valid'}

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_transport_service_code']['unique'] is True


def test_transport_lane_declared():
    schema = _load('transport_lane')
    assert schema['table_name'] == 'transport_lanes'
    assert schema['semantics']['category'] == 'core_entity'

    fields = {item['id'] for item in schema['fields']}
    assert {'id', 'code', 'from_level', 'from_code', 'to_level', 'to_code',
            'transport_mode_id', 'distance_km', 'distance_source',
            'service_id', 'status', 'description',
            'created_at', 'updated_at'} == fields
    assert _field(schema, 'from_code')['required'] is True
    assert _field(schema, 'service_id')['nullable'] is True

    levels = {item['value'] for item in _field(schema, 'from_level')['enum_values']}
    assert levels == {'location', 'postal3', 'postal5', 'city',
                      'state', 'country', 'zone'}

    guards = {item['name'] for item in schema['guards']}
    assert guards == {'transport_lane_endpoints_valid',
                      'transport_lane_endpoint_code_exists',
                      'transport_lane_service_mode_matches',
                      'transport_lane_no_duplicate'}

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['idx_lane_from']['fields'] == ['from_level', 'from_code']
    assert indexes['idx_lane_to']['fields'] == ['to_level', 'to_code']

    # 不允许用库位外键硬绑端点
    assert _field(schema, 'from_location_id') is None
    assert _field(schema, 'to_location_id') is None


def test_location_geo_fields_declared():
    schema = _load('location')
    for field_id in ('latitude', 'longitude', 'geo_precision', 'time_zone'):
        field = _field(schema, field_id)
        assert field is not None, field_id
        assert field.get('nullable') is True, field_id

    guards = {item['name'] for item in schema['guards']}
    assert 'location_geo_consistency' in guards
    assert 'location_class_requires_bin' in guards


def test_stage_b_guards_registered():
    from meta.core import guard_registry  # noqa: F401
    from meta.core.guard_registry import GUARDS

    for name in ('location_geo_consistency',
                 'transport_service_transit_valid',
                 'carrier_transport_mode_supported',
                 'transport_lane_endpoints_valid',
                 'transport_lane_endpoint_code_exists',
                 'transport_lane_service_mode_matches',
                 'transport_lane_no_duplicate'):
        assert name in GUARDS, name


def test_ui_three_layers_and_permissions():
    for bo_id in ('transport_service', 'transport_lane'):
        schema = _load(bo_id)
        view = schema.get('ui_view_config') or {}
        assert {'list', 'form', 'detail'}.issubset(view), bo_id

        permissions = schema.get('category_config') or {}
        assert permissions.get('create_permission') == bo_id + ':create'
        assert permissions.get('update_permission') == bo_id + ':update'
        assert permissions.get('delete_permission') == bo_id + ':delete'


# ────────────────────────────────────────
# 守卫层（桩数据源）
# ────────────────────────────────────────
class _StubSource:
    def __init__(self, locations=None, regions=None,
                 services=None, carrier_modes=None, lanes=None):
        self.locations = locations or {}
        self.regions = regions or {}
        self.services = services or {}
        self.carrier_modes = carrier_modes or {}
        self.lanes = lanes or {}

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        if text.startswith('select id, status from locations'):
            row = self.locations.get(params[0])
            return [row] if row else []
        if text.startswith('select id from regions'):
            row = self.regions.get(params[0])
            return [row] if row else []
        if text.startswith('select id, transport_mode_id from transport_services'):
            row = self.services.get(params[0])
            return [row] if row else []
        if text.startswith('select id from carrier_transport_modes'):
            carrier_id, mode_id = params
            rows = self.carrier_modes.get((carrier_id, mode_id)) or []
            return [{'id': i} for i in rows]
        if text.startswith('select id from transport_lanes'):
            key = tuple(params[:5])
            row_id = params[5]
            ids = [i for i in self.lanes.get(key, []) if i != row_id]
            return [{'id': i} for i in ids]
        raise AssertionError('unexpected sql: {0}'.format(sql))


def _ctx(params=None, row_id=None, source=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_create',
        params=params or {}, old_data={}, data_source=source,
        row_id=row_id)


def test_location_geo_guard():
    from meta.core.guard_registry import location_geo_consistency as guard

    assert guard(_ctx({})).ok
    assert guard(_ctx({
        'latitude': 31.2, 'longitude': 121.5,
        'geo_precision': 'street'})).ok

    only_lat = guard(_ctx({'latitude': 31.2}))
    assert not only_lat.ok and only_lat.field_name == 'longitude'

    out_of_range = guard(_ctx({
        'latitude': 91, 'longitude': 121.5, 'geo_precision': 'city'}))
    assert not out_of_range.ok and out_of_range.field_name == 'latitude'

    no_precision = guard(_ctx({'latitude': 31.2, 'longitude': 121.5}))
    assert not no_precision.ok and no_precision.field_name == 'geo_precision'

    no_coords = guard(_ctx({'geo_precision': 'city'}))
    assert not no_coords.ok and no_coords.field_name == 'geo_precision'


def test_service_transit_guard():
    from meta.core.guard_registry import transport_service_transit_valid as guard

    assert guard(_ctx({'transit_days': 2, 'transit_hours': 6,
                       'cutoff_time': '17:30'})).ok
    assert guard(_ctx({'transit_days': 0})).ok

    negative = guard(_ctx({'transit_days': -1}))
    assert not negative.ok and negative.field_name == 'transit_days'

    bad_hours = guard(_ctx({'transit_days': 1, 'transit_hours': 24}))
    assert not bad_hours.ok and bad_hours.field_name == 'transit_hours'

    for value in ('25:00', '9:30', '0930', '12:60'):
        failed = guard(_ctx({'transit_days': 1, 'cutoff_time': value}))
        assert not failed.ok, value
        assert failed.field_name == 'cutoff_time'


def test_carrier_mode_supported_guard():
    from meta.core.guard_registry import carrier_transport_mode_supported as guard

    source = _StubSource(carrier_modes={(1, 5): [9]})

    assert guard(_ctx({'carrier_id': 1, 'transport_mode_id': 5},
                      source=source)).ok
    # 通用时效档（无承运商）直接放行
    assert guard(_ctx({'transport_mode_id': 5}, source=source)).ok

    failed = guard(_ctx({'carrier_id': 1, 'transport_mode_id': 6},
                        source=source))
    assert not failed.ok and failed.field_name == 'transport_mode_id'

    # 缺表 fail-open
    assert guard(_ctx({'carrier_id': 1, 'transport_mode_id': 5})).ok


def test_lane_endpoints_valid_guard():
    from meta.core.guard_registry import transport_lane_endpoints_valid as guard

    assert guard(_ctx({
        'from_level': 'location', 'from_code': 'WH01-D01',
        'to_level': 'city', 'to_code': '310000'})).ok

    same = guard(_ctx({
        'from_level': 'location', 'from_code': 'A',
        'to_level': 'location', 'to_code': 'A'}))
    assert not same.ok and same.field_name == 'to_code'

    bad_level = guard(_ctx({
        'from_level': 'warehouse', 'from_code': 'A',
        'to_level': 'city', 'to_code': 'B'}))
    assert not bad_level.ok and bad_level.field_name == 'from_level'

    empty = guard(_ctx({
        'from_level': 'city', 'from_code': '',
        'to_level': 'city', 'to_code': 'B'}))
    assert not empty.ok and empty.field_name == 'from_code'


def test_lane_endpoint_code_exists_guard():
    from meta.core.guard_registry import transport_lane_endpoint_code_exists as guard

    source = _StubSource(
        locations={
            'WH01-D01': {'id': 1, 'status': 'active'},
            'WH01-D02': {'id': 2, 'status': 'inactive'},
        },
        regions={'310000': {'id': 10}})

    assert guard(_ctx({
        'from_level': 'location', 'from_code': 'WH01-D01',
        'to_level': 'city', 'to_code': '310000'}, source=source)).ok

    missing = guard(_ctx({
        'from_level': 'location', 'from_code': 'NOPE',
        'to_level': 'city', 'to_code': '310000'}, source=source))
    assert not missing.ok and missing.field_name == 'from_code'

    inactive = guard(_ctx({
        'from_level': 'location', 'from_code': 'WH01-D02',
        'to_level': 'city', 'to_code': '310000'}, source=source))
    assert not inactive.ok and inactive.field_name == 'from_code'

    no_region = guard(_ctx({
        'from_level': 'city', 'from_code': '999999',
        'to_level': 'city', 'to_code': '310000'}, source=source))
    assert not no_region.ok and no_region.field_name == 'from_code'

    # postal / zone 在 P1 不校验字典
    assert guard(_ctx({
        'from_level': 'postal5', 'from_code': '200000',
        'to_level': 'zone', 'to_code': 'Z1'}, source=source)).ok

    # 缺表 fail-open
    assert guard(_ctx({
        'from_level': 'location', 'from_code': 'WH01-D01',
        'to_level': 'city', 'to_code': '310000'})).ok


def test_lane_service_mode_guard():
    from meta.core.guard_registry import transport_lane_service_mode_matches as guard

    source = _StubSource(services={7: {'id': 7, 'transport_mode_id': 5}})

    assert guard(_ctx({'service_id': 7, 'transport_mode_id': 5},
                      source=source)).ok
    assert guard(_ctx({'transport_mode_id': 5}, source=source)).ok

    mismatch = guard(_ctx({'service_id': 7, 'transport_mode_id': 6},
                          source=source))
    assert not mismatch.ok and mismatch.field_name == 'service_id'

    missing = guard(_ctx({'service_id': 99, 'transport_mode_id': 5},
                         source=source))
    assert not missing.ok and missing.field_name == 'service_id'


def test_lane_no_duplicate_guard():
    from meta.core.guard_registry import transport_lane_no_duplicate as guard

    key = ('location', 'A', 'city', '310000', 5)
    source = _StubSource(lanes={key: [11]})
    params = {
        'from_level': 'location', 'from_code': 'A',
        'to_level': 'city', 'to_code': '310000',
        'transport_mode_id': 5}

    assert guard(_ctx(params, row_id=11, source=source)).ok  # 自身更新
    assert guard(_ctx(dict(params, transport_mode_id=6),
                      source=source)).ok  # 不同方式

    failed = guard(_ctx(params, row_id=12, source=source))
    assert not failed.ok and failed.field_name == 'to_code'

    assert guard(_ctx(params)).ok  # 缺表 fail-open
