# -*- coding: utf-8 -*-
"""M9-0a：schema_metadata 只读元数据 helper 单测（spec-rule-model-evolution §15.11.3）。"""
import pytest

from meta.core import schema_metadata as sm

pytestmark = pytest.mark.unit


def test_field_map_and_spec_are_deep_copies_from_schema():
    fields = sm.schema_field_map('decision_table')
    assert {'code', 'name', 'object_id', 'decision_type', 'hit_policy'} <= set(fields)
    fields['code']['name'] = '被篡改'
    assert sm.schema_field_map('decision_table')['code']['name'] == '决策表编码'
    spec = sm.schema_field_spec('decision_table', 'code')
    assert spec['required'] is True
    spec['name'] = '被篡改'
    assert sm.schema_field_spec('decision_table', 'code')['name'] == '决策表编码'
    assert sm.schema_field_spec('decision_table', 'no_such_field') is None


def test_labels_types_and_field_meta_are_schema_derived():
    labels = sm.schema_field_labels('decision_table')
    types = sm.schema_field_types('decision_table')
    assert labels['code'] == '决策表编码'
    assert types['code'] == 'string'
    assert types['object_id'] == 'string'

    code_meta = sm.schema_field_meta('decision_table', 'code')
    assert code_meta == {
        'field_id': 'code',
        'db_column': 'code',
        'label': '决策表编码',
        'type': 'string',
        'required': True,
        'nullable': False,
        'max_length': 64,
        'default': None,
        'enum_values': (),
    }
    hit_meta = sm.schema_field_meta('decision_table', 'hit_policy')
    assert hit_meta['default'] == 'first'
    assert hit_meta['required'] is True
    assert sm.schema_field_meta('decision_table', 'no_such_field') is None


def test_static_enum_values_only_from_schema_and_no_dynamic_enum_in_new_schema():
    assert sm.schema_enum_values('control_parameter_def', 'value_type') == (
        'bool', 'enum', 'int', 'decimal', 'number', 'string', 'ref')
    assert sm.schema_enum_values('decision_table', 'hit_policy') == ()
    assert sm.schema_enum_values('decision_table', 'no_such_field') == ()
    # M9 新 schema（若已落地）owner 动态枚举不得在 schema 写第二份 enum_values
    for schema_name, field_ids in (
            ('decision_variant', ('target_type', 'status')),
            ('rule_custom_field', ('status',)),
            ('rule_package', ('layer', 'status')),
            ('rule_package_component', ('target',))):
        try:
            sm.load_schema_document(schema_name)
        except FileNotFoundError:
            continue
        for field_id in field_ids:
            assert sm.schema_enum_values(schema_name, field_id) == ()


def test_business_value_fields_and_required_fields_unchanged():
    assert sm.business_value_fields(
        'decision_table', natural_key='code') == tuple(
            name for name in sm.schema_field_names('decision_table')
            if name not in {'id', 'status', 'code'})
    assert 'code' in sm.schema_required_fields('decision_table')
    assert sm.schema_field_defaults('decision_table')['hit_policy'] == 'first'


def test_unknown_schema_raises_file_not_found():
    with pytest.raises(FileNotFoundError):
        sm.schema_field_map('no_such_schema_for_test')
