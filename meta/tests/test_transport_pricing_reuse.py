# -*- coding: utf-8 -*-
"""运输域 P1 · 运价复用定价引擎（2026-11-24）

依据: docs/specs/spec-transport-foundation-p1-2026-11-24.md §0 D10 / §2.7-2.9

口径:
  - 运输采购运价复用 pricing 条件技术（rate_type / rate_table / rate_record /
    factor_catalog / key_schema / lookup_sequence），不新建运价表
  - 承运商归属 = rate_tables.party_id（通用「协议对方」维度）
  - 线路/承运商 = factor_catalog 因子 + key_schema KS_TRANSPORT
  - 费用类型 = rate_type（rate_class ∈ {freight, discount_surcharge}）
"""
import glob
import os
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


def _load(bo_id):
    with open(os.path.join(_SCHEMA_DIR, bo_id + '.yaml'), 'r',
              encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _seed():
    with open(_SEED_FILE, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


# ────────────────────────────────────────
# 不得重复建表
# ────────────────────────────────────────
def test_no_duplicate_transport_rate_tables():
    """运价必须落在 pricing 引擎表上，禁止再建 transport_* 运价表。"""
    forbidden_tables = {
        'transport_charge_types',
        'transport_rate_offerings',
        'transport_rate_records',
    }
    found = set()
    for path in glob.glob(os.path.join(_SCHEMA_DIR, '*.yaml')):
        if os.path.basename(path).startswith('_'):
            continue
        with open(path, 'r', encoding='utf-8') as f:
            schema = yaml.safe_load(f) or {}
        table = schema.get('table_name')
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
