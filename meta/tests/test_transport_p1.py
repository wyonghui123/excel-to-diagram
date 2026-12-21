# -*- coding: utf-8 -*-
"""运输域 P1 合并测试（2026-11-24）

依据: docs/specs/spec-transport-foundation-p1-2026-11-24.md
  §0 D10 / §2.1 carrier / §2.2 carrier_external_codes / §2.3 carrier_transport_modes
  §2.4 transport_modes / §2.5 transport_service / §2.6 transport_lane
  §2.7-2.9 运价复用 / §2.10 location 扩展 / §3.1-3.2 / §4 守卫 / §9 单一事实审计

合并来源（断言原样保留，仅共享 helper）:
  - test_transport_carrier.py
  - test_transport_lane.py
  - test_transport_pricing_reuse.py

口径:
  - 承运商 = party(organization) 1:1 档案，多外部编码；SCAC 全局唯一用守卫
  - 不新建 transport_location / dock_door / work_center
  - 端点 = 层级 + 编码，不硬绑 location 外键
  - 运输采购运价复用 pricing 条件技术，不新建运价表
"""
import glob
import os
import re
import sys

import pytest
import yaml

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
sys.path.insert(0, _PROJECT_ROOT)

_META_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCHEMA_DIR = os.path.join(_META_DIR, 'schemas')
_SEED_FILE = os.path.join(_META_DIR, 'seeds', 'pricing.yaml')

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


_TABLE_NAME_LINE = re.compile(r'^table_name\s*:\s*([^\s#]+)', re.MULTILINE)


def _declared_table_name(path):
    """只取 schema 顶层 table_name（不整文件 yaml 解析）。"""
    with open(path, 'r', encoding='utf-8') as f:
        match = _TABLE_NAME_LINE.search(f.read())
    return match.group(1).strip('"\'') if match else None


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _seed():
    with open(_SEED_FILE, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


# ════════════════════════════════════════
# 源: test_transport_carrier.py（Stage A）
# ════════════════════════════════════════

# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_transport_mode_declared():
    schema = _load('transport_mode')
    assert schema['table_name'] == 'transport_modes'
    assert schema['semantics']['category'] == 'configuration'

    fields = {item['id'] for item in schema['fields']}
    assert {'id', 'code', 'name', 'mode_group', 'status',
            'sort_order', 'description',
            'created_at', 'updated_at'} == fields
    assert _field(schema, 'code')['required'] is True
    assert _field(schema, 'code')['unique'] is True
    assert _field(schema, 'mode_group')['required'] is True

    values = {item['value'] for item in _field(schema, 'mode_group')['enum_values']}
    assert {'truck', 'rail', 'air', 'ocean', 'parcel', 'intermodal'} == values

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_transport_mode_code']['unique'] is True


def test_carrier_declared():
    schema = _load('carrier')
    assert schema['table_name'] == 'carriers'
    assert schema['semantics']['category'] == 'core_entity'
    assert schema['display_name_field'] == 'code'

    assert _field(schema, 'party_id')['required'] is True
    assert _field(schema, 'code')['unique'] is True

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_carrier_party']['unique'] is True
    assert indexes['uq_carrier_party']['fields'] == ['party_id']
    assert indexes['uq_carrier_code']['unique'] is True

    targets = {item['target'] for item in schema['relations']}
    assert {'party', 'currency'} == targets

    guards = {item['name'] for item in schema['guards']}
    assert guards == {'carrier_party_is_organization'}


def test_carrier_external_code_declared():
    schema = _load('carrier_external_code')
    assert schema['table_name'] == 'carrier_external_codes'
    assert schema['hierarchy']['parent_field'] == 'carrier_id'
    assert schema['semantics']['category'] == 'auxiliary'

    fields = {item['id'] for item in schema['fields']}
    assert {'id', 'carrier_id', 'code_type', 'code_value',
            'is_primary', 'created_at', 'updated_at'} == fields
    assert _field(schema, 'is_primary')['default'] is False

    guards = {item['name'] for item in schema['guards']}
    assert guards == {'carrier_external_code_primary', 'carrier_scac_unique'}
    for guard in schema['guards']:
        assert 'crud_create' in guard['actions']
        assert 'crud_update' in guard['actions']

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_carrier_external_code']['fields'] == [
        'carrier_id', 'code_type', 'code_value']


def test_carrier_transport_mode_declared():
    schema = _load('carrier_transport_mode')
    assert schema['table_name'] == 'carrier_transport_modes'
    assert schema['hierarchy']['parent_field'] == 'carrier_id'

    indexes = {item['name']: item for item in schema['indexes']}
    assert indexes['uq_carrier_transport_mode']['unique'] is True

    targets = {item['target'] for item in schema['relations']}
    assert {'carrier', 'transport_mode'} == targets


def test_guards_registered():
    from meta.core import guard_registry  # noqa: F401
    from meta.core.guard_registry import GUARDS

    for name in ('carrier_party_is_organization',
                 'carrier_external_code_primary',
                 'carrier_scac_unique'):
        assert name in GUARDS


def test_ui_three_layers_and_permissions():
    for bo_id in ('carrier', 'transport_mode'):
        schema = _load(bo_id)
        view = schema.get('ui_view_config') or {}
        assert {'list', 'form', 'detail'}.issubset(view), bo_id

        permissions = schema.get('category_config') or {}
        assert permissions.get('create_permission') == bo_id + ':create'
        assert permissions.get('update_permission') == bo_id + ':update'
        assert permissions.get('delete_permission') == bo_id + ':delete'

    for bo_id in ('carrier_external_code', 'carrier_transport_mode'):
        view = _load(bo_id)['ui_view_config']
        assert view['skip_auto_menu'] is True
        assert {'list', 'form', 'detail'}.issubset(view), bo_id


def test_no_duplicate_transport_objects():
    """§3.1 / §9：不新建位置、门、工作中心等重复对象。"""
    for bo_id in ('transport_location', 'dock_door', 'work_center'):
        assert not os.path.exists(
            os.path.join(_SCHEMA_DIR, bo_id + '.yaml')), bo_id


# ────────────────────────────────────────
# 守卫层（桩数据源）
# ────────────────────────────────────────
def test_carrier_party_guard():
    from meta.core.guard_registry import carrier_party_is_organization

    source = _StubSource(
        parties={
            1: {'id': 1, 'party_type': 'organization'},
            2: {'id': 2, 'party_type': 'person'},
        },
        carriers_by_party={3: [88]})

    assert carrier_party_is_organization(
        _ctx({'party_id': 1}, source=source)).ok
    assert carrier_party_is_organization(_ctx({})).ok  # 必填由元数据管

    failed = carrier_party_is_organization(
        _ctx({'party_id': 2}, source=source))
    assert not failed.ok
    assert failed.field_name == 'party_id'

    missing = carrier_party_is_organization(
        _ctx({'party_id': 99}, source=source))
    assert not missing.ok
    assert missing.field_name == 'party_id'

    occupied = carrier_party_is_organization(
        _ctx({'party_id': 3}, source=source))
    assert not occupied.ok
    assert occupied.field_name == 'party_id'

    # 缺表（夹具）时 fail-open
    assert carrier_party_is_organization(_ctx({'party_id': 1})).ok


def test_external_code_primary_guard():
    from meta.core.guard_registry import carrier_external_code_primary

    source = _StubSource(primary_codes={(1, 'scac'): [10]})

    assert carrier_external_code_primary(
        _ctx({'carrier_id': 1, 'code_type': 'scac', 'is_primary': True},
             row_id=10, source=source)).ok  # 自身不算冲突
    assert carrier_external_code_primary(
        _ctx({'carrier_id': 1, 'code_type': 'scac', 'is_primary': False},
             source=source)).ok

    failed = carrier_external_code_primary(
        _ctx({'carrier_id': 1, 'code_type': 'scac', 'is_primary': True},
             row_id=11, source=source))
    assert not failed.ok
    assert failed.field_name == 'is_primary'

    assert carrier_external_code_primary(
        _ctx({'carrier_id': 1, 'code_type': 'scac', 'is_primary': True})).ok


def test_scac_unique_guard():
    from meta.core.guard_registry import carrier_scac_unique

    source = _StubSource(scac_codes={'ABCD': [10]})

    assert carrier_scac_unique(
        _ctx({'code_type': 'scac', 'code_value': 'ABCD'}, row_id=10,
             source=source)).ok
    assert carrier_scac_unique(
        _ctx({'code_type': 'scac', 'code_value': 'WXYZ'},
             row_id=11, source=source)).ok
    # 非 SCAC 类型不做全局唯一判定
    assert carrier_scac_unique(
        _ctx({'code_type': 'edi', 'code_value': 'ABCD'},
             row_id=11, source=source)).ok

    failed = carrier_scac_unique(
        _ctx({'code_type': 'scac', 'code_value': 'abcd'},
             row_id=11, source=source))
    assert not failed.ok
    assert failed.field_name == 'code_value'


# ════════════════════════════════════════
# 源: test_transport_lane.py（Stage B）
# ════════════════════════════════════════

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
            'service_id', 'status', 'valid_from', 'valid_to', 'description',
            'created_at', 'updated_at'} == fields
    assert schema['semantics']['business_key'][-2:] == ['valid_from', 'valid_to']
    assert _field(schema, 'from_code')['required'] is True
    assert _field(schema, 'service_id')['nullable'] is True

    levels = {item['value'] for item in _field(schema, 'from_level')['enum_values']}
    assert levels == {'location', 'postal3', 'postal5', 'city',
                      'state', 'country', 'zone'}

    guards = {item['name'] for item in schema['guards']}
    assert guards == {'transport_lane_endpoints_valid',
                      'transport_lane_endpoint_code_exists',
                      'transport_lane_service_mode_matches',
                      'transport_lane_no_duplicate',
                      'transport_lane_period_valid'}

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
                 'transport_lane_no_duplicate',
                 'transport_lane_period_valid',
                 'transport_zone_member_code_exists',
                 'transport_zone_member_no_overlap'):
        assert name in GUARDS, name


def test_transport_lane_ui_three_layers_and_permissions():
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
        regions={'310000': {'id': 10}},
        zones={
            'Z1': {'id': 1, 'status': 'active'},
            'Z2': {'id': 2, 'status': 'inactive'},
        })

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

    # postal 格式校验 + zone 字典校验（MD-T4 升级）
    assert guard(_ctx({
        'from_level': 'postal5', 'from_code': '20000',
        'to_level': 'zone', 'to_code': 'Z1'}, source=source)).ok
    assert guard(_ctx({
        'from_level': 'postal3', 'from_code': '200',
        'to_level': 'city', 'to_code': '310000'}, source=source)).ok
    bad_postal3 = guard(_ctx({
        'from_level': 'postal3', 'from_code': '20',
        'to_level': 'city', 'to_code': '310000'}, source=source))
    assert not bad_postal3.ok and bad_postal3.field_name == 'from_code'
    bad_postal5 = guard(_ctx({
        'from_level': 'city', 'from_code': '310000',
        'to_level': 'postal5', 'to_code': '2000A'}, source=source))
    assert not bad_postal5.ok and bad_postal5.field_name == 'to_code'
    missing_zone = guard(_ctx({
        'from_level': 'postal5', 'from_code': '20000',
        'to_level': 'zone', 'to_code': 'NOZONE'}, source=source))
    assert not missing_zone.ok and missing_zone.field_name == 'to_code'
    inactive_zone = guard(_ctx({
        'from_level': 'postal5', 'from_code': '20000',
        'to_level': 'zone', 'to_code': 'Z2'}, source=source))
    assert not inactive_zone.ok and inactive_zone.field_name == 'to_code'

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


# ════════════════════════════════════════
# 源: test_transport_pricing_reuse.py
# ════════════════════════════════════════

# ────────────────────────────────────────
# 不得重复建表
# ────────────────────────────────────────
def test_no_duplicate_transport_rate_tables():
    """运价必须落在 pricing 引擎表上，禁止再建 transport_* 运价表。

    [TEST-EFF 2026-12-12] 原先对全量 schemas 逐个 yaml.safe_load（500+ 文件，
    单例约 26s），改为只读首行 table_name 声明（轻量正则），断言口径不变。
    """
    forbidden_tables = {
        'transport_charge_types',
        'transport_rate_offerings',
        'transport_rate_records',
    }
    found = set()
    for path in glob.glob(os.path.join(_SCHEMA_DIR, '*.yaml')):
        if os.path.basename(path).startswith('_'):
            continue
        table = _declared_table_name(path)
        if table in forbidden_tables:
            found.add(table)
    assert not found, '运价表重复建设: {0}'.format(sorted(found))


def test_transport_lane_still_exists():
    """线路是域对象（维度来源），必须保留；它不是运价表。"""
    schema = _load('transport_lane')
    assert schema['table_name'] == 'transport_lanes'


# ────────────────────────────────────────
# 引擎能力覆盖运输需求
# ────────────────────────────────────────
def test_rate_table_has_party_scope():
    schema = _load('rate_table')
    party = _field(schema, 'party_id')
    assert party is not None, 'rate_tables 缺少 party_id（协议对方）'
    assert party['nullable'] is True
    assert party['db_column'] == 'party_id'

    relations = {item['id']: item for item in schema.get('relations') or []}
    assert relations['rate_table_to_party']['target'] == 'party'
    assert relations['rate_table_to_party']['source_field'] == 'party_id'

    indexes = {item['name']: item for item in schema.get('indexes') or []}
    assert indexes['idx_rate_table_party']['fields'] == ['party_id']


def test_rate_record_supports_transport_needs():
    """键 / 阶梯 / 有效期 / 币种 / 计量单位 / 优先级 全部由引擎原生提供。"""
    schema = _load('rate_record')
    required = {
        'rate_table_id', 'key_schema_id', 'keys', 'rate_type_id',
        'rate', 'value', 'valid_from', 'valid_to', 'currency',
        'rate_unit', 'rate_qty', 'scale', 'scale_semantic',
        'scale_divisor', 'priority', 'status',
    }
    fields = {item['id'] for item in schema['fields']}
    missing = required - fields
    assert not missing, 'rate_records 能力缺口: {0}'.format(sorted(missing))


# ────────────────────────────────────────
# 种子声明
# ────────────────────────────────────────
def test_seed_declares_transport_factors():
    records = _seed()['records']
    factors = {(item['object_type'], item['field_id'])
               for item in records['factor_catalog']}
    assert ('carrier', 'carrier_id') in factors
    assert ('transport_lane', 'lane_id') in factors


def test_seed_declares_transport_key_schema():
    records = _seed()['records']
    schemas = {item['code']: item for item in records['key_schema']}
    assert schemas['KS_TRANSPORT']['key_fields'] == ['carrier_id', 'lane_id']

    sequences = {item['code']: item for item in records['lookup_sequence']}
    steps = sequences['LK_TRANSPORT']['steps']
    assert steps[0]['key_schema'] == {'bo': 'key_schema',
                                      'code': 'KS_TRANSPORT'}


def test_seed_declares_transport_rate_types():
    records = _seed()['records']
    rate_types = {item['code']: item for item in records['rate_type']}

    expected = {
        'RT_FREIGHT': 'freight',
        'RT_FUEL': 'discount_surcharge',
        'RT_WAITING': 'discount_surcharge',
        'RT_LIFTING': 'discount_surcharge',
        'RT_ACCESSORIAL': 'discount_surcharge',
    }
    for code, rate_class in expected.items():
        assert code in rate_types, code
        item = rate_types[code]
        assert item['rate_class'] == rate_class, code
        assert item['lookup_sequence'] == {'bo': 'lookup_sequence',
                                           'code': 'LK_TRANSPORT'}, code
        assert item['rate_source'] == 'rate_record', code


# ────────────────────────────────────────
# 已撤回的守卫不得残留
# ────────────────────────────────────────
def test_removed_transport_rate_guards_absent():
    from meta.core.guard_registry import GUARDS

    removed = {
        'rate_offering_valid_range',
        'rate_record_within_offering',
        'rate_record_basis_valid',
        'rate_record_no_overlap',
    }
    assert not (removed & set(GUARDS)), sorted(removed & set(GUARDS))


# ════════════════════════════════════════
# 共享桩数据源 / 上下文
# ════════════════════════════════════════
class _StubSource:
    """按 SQL 前缀返回预置行；未命中即断言，防止守卫静默写错查询。"""

    def __init__(self, parties=None, carriers_by_party=None,
                 primary_codes=None, scac_codes=None,
                 locations=None, regions=None,
                 services=None, carrier_modes=None, lanes=None,
                 zones=None):
        self.parties = parties or {}
        self.carriers_by_party = carriers_by_party or {}
        self.primary_codes = primary_codes or {}
        self.scac_codes = scac_codes or {}
        self.locations = locations or {}
        self.regions = regions or {}
        self.services = services or {}
        self.carrier_modes = carrier_modes or {}
        self.lanes = lanes or {}
        self.zones = zones or {}

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        if text.startswith('select id, party_type from parties'):
            row = self.parties.get(params[0])
            return [row] if row else []
        if text.startswith('select id from carriers where party_id'):
            party_id, row_id = params
            ids = [i for i in self.carriers_by_party.get(party_id, [])
                   if i != row_id]
            return [{'id': i} for i in ids]
        if text.startswith('select id from carrier_external_codes where carrier_id'):
            carrier_id, code_type, row_id = params
            ids = [i for i in self.primary_codes.get((carrier_id, code_type), [])
                   if i != row_id]
            return [{'id': i} for i in ids]
        if "lower(code_type) = 'scac'" in text:
            value, row_id = params
            ids = [i for i in self.scac_codes.get(str(value).upper(), [])
                   if i != row_id]
            return [{'id': i} for i in ids]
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
        if text.startswith("select id from transport_zones where code = ? and status = 'active'"):
            zone = self.zones.get(params[0])
            return [zone] if zone and zone.get('status') == 'active' else []
        if text.startswith('select id, service_id, valid_from, valid_to from transport_lanes'):
            key = tuple(params[:5])
            row_id = params[5]
            rows = []
            for item in self.lanes.get(key, []):
                if isinstance(item, dict):
                    if item.get('id') == row_id:
                        continue
                    rows.append(item)
                else:
                    if item == row_id:
                        continue
                    rows.append({'id': item, 'service_id': None,
                                 'valid_from': None, 'valid_to': None})
            return rows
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