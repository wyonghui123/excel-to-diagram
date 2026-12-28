# -*- coding: utf-8 -*-
"""[P0-A 2026-11-21] 客户寄售 3 个 BO schema 单源校验

依据: docs/specs/spec-customer-consignment-2026-11-21.md §19.1 / §19.2

覆盖:
  1. 表名与 spec §19.1 一致（sites / consumptions / consumption_lines）；
  2. 关键字段、display_name_field、audit_aspect 声明；
  3. status / source_type 枚举；
  4. state_transition 规则（draft→confirmed / confirmed→reversed）；
  5. 行 qty > 0 与头行唯一键。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

pytestmark = pytest.mark.unit

from meta import get_meta_object, registry  # noqa: E402
from meta.core.yaml_loader import (  # noqa: E402
    get_yaml_schema_dir,
    register_from_directory,
)


@pytest.fixture(scope='module', autouse=True)
def _load_meta():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())


def _obj(obj_id):
    obj = get_meta_object(obj_id)
    assert obj is not None, '元对象未加载: %s' % obj_id
    return obj


def _fields(obj):
    return {field.id: field for field in obj.fields}


def test_table_names_match_spec():
    assert _obj('customer_consignment_site').table_name == \
        'customer_consignment_sites'
    assert _obj('customer_consignment_consumption').table_name == \
        'customer_consignment_consumptions'
    assert _obj('customer_consignment_consumption_line').table_name == \
        'customer_consignment_consumption_lines'


def test_site_fields_and_keys():
    obj = _obj('customer_consignment_site')
    fields = _fields(obj)
    for name in ('org_id', 'code', 'customer_account_id', 'location_id',
                 'effective_from', 'effective_to', 'is_active', 'remark'):
        assert name in fields, '地点缺字段 %s' % name
    assert obj.display_name_field == 'code'
    assert 'audit_aspect' in (obj.aspects or [])

    unique_groups = {
        frozenset(index.fields)
        for index in (obj.indexes or [])
        if index.unique
    }
    assert frozenset({'org_id', 'customer_account_id', 'location_id'}) \
        in unique_groups
    assert frozenset({'location_id'}) in unique_groups


def test_consumption_header_fields_and_enums():
    obj = _obj('customer_consignment_consumption')
    fields = _fields(obj)
    for name in ('consumption_no', 'org_id', 'customer_account_id', 'site_id',
                 'consumption_date', 'period_start', 'period_end',
                 'source_type', 'source_ref', 'idempotency_key', 'total_qty',
                 'total_amount', 'status', 'confirmed_at', 'confirmed_by',
                 'reversed_at', 'reversed_by', 'reverse_reason', 'remark'):
        assert name in fields, '消耗头缺字段 %s' % name
    assert obj.display_name_field == 'consumption_no'
    assert 'audit_aspect' in (obj.aspects or [])

    status_values = {e['value'] for e in fields['status'].enum_values}
    assert status_values == {'draft', 'confirmed', 'reversed'}
    assert fields['status'].default == 'draft'

    source_values = {e['value'] for e in fields['source_type'].enum_values}
    assert source_values == {'manual', 'delivery_match', 'import'}
    assert fields['source_type'].default == 'manual'


def test_consumption_header_state_transitions():
    obj = _obj('customer_consignment_consumption')
    transitions = {rule.id: rule for rule in obj.get_state_transitions()}

    confirm = transitions.get('confirm_customer_consignment_consumption')
    assert confirm is not None
    assert confirm.from_states == ['draft']
    assert confirm.to_state == 'confirmed'
    assert confirm.state_field == 'status'
    assert confirm.action_ref == 'customer_consignment_consumption:confirm'

    reverse = transitions.get('reverse_customer_consignment_consumption')
    assert reverse is not None
    assert reverse.from_states == ['confirmed']
    assert reverse.to_state == 'reversed'
    assert reverse.state_field == 'status'
    assert reverse.action_ref == 'customer_consignment_consumption:reverse'

    profile = obj.document_profile
    assert profile is not None
    assert profile.line_object == 'customer_consignment_consumption_line'
    assert profile.line_parent_field == 'consumption_id'
    # 平台只认 posting_state（单数）；写成 posting_states 会静默失效
    assert profile.posting_state == 'confirmed'
    assert {s.code for s in obj.states} == {'draft', 'confirmed', 'reversed'}
    assert profile.numbering.get('fallback_sequence_code') == 'CCC'


def test_consumption_line_fields_and_constraints():
    obj = _obj('customer_consignment_consumption_line')
    fields = _fields(obj)
    for name in ('consumption_id', 'line_no', 'item_id', 'uom_id', 'qty',
                 'lot_no', 'batch_id', 'unit_price', 'price_source',
                 'price_ref_id', 'amount', 'remark'):
        assert name in fields, '消耗行缺字段 %s' % name
    assert obj.parent_object == 'customer_consignment_consumption'

    qty_constraint = fields['qty'].constraints[0]
    assert qty_constraint.get('gt') == 0
    unit_price_constraint = fields['unit_price'].constraints[0]
    assert unit_price_constraint.get('gte') == 0

    unique_groups = {
        frozenset(index.fields)
        for index in (obj.indexes or [])
        if index.unique
    }
    assert frozenset({'consumption_id', 'line_no'}) in unique_groups
