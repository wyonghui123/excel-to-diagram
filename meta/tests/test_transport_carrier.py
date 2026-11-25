# -*- coding: utf-8 -*-
"""运输域 P1 · Stage A（2026-11-24）

依据: docs/specs/spec-transport-foundation-p1-2026-11-24.md
      §2.1 carrier / §2.2 carrier_external_codes / §2.3 carrier_transport_modes
      §2.4 transport_modes / §4 守卫 / §9 单一事实审计

口径:
  - 承运商 = party(organization) 1:1 档案，多外部编码
  - SCAC 全局唯一用守卫（生成器不支持部分索引）
  - 不新建 transport_location / dock_door / work_center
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
class _StubSource:
    """按 SQL 前缀返回预置行；未命中即断言，防止守卫静默写错查询。"""

    def __init__(self, parties=None, carriers_by_party=None,
                 primary_codes=None, scac_codes=None):
        self.parties = parties or {}
        self.carriers_by_party = carriers_by_party or {}
        self.primary_codes = primary_codes or {}
        self.scac_codes = scac_codes or {}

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
        raise AssertionError('unexpected sql: {0}'.format(sql))


def _ctx(params=None, row_id=None, source=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_create',
        params=params or {}, old_data={}, data_source=source,
        row_id=row_id)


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
