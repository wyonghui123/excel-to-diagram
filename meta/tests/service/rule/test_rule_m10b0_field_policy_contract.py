# -*- coding: utf-8 -*-
"""M10b-0 字段策略输出纯契约测试（不接 API/UI/决策执行器）。"""
import pytest

from meta.core import rule_action_matrix as ram
from meta.core import rule_decisions as rd
from meta.core import rule_field_policy_contract as fpc


def test_field_policy_not_registered_in_decision_types_or_action_matrix():
    assert fpc.FIELD_POLICY_DECISION_TYPE == 'field_policy'
    assert fpc.FIELD_POLICY_DECISION_TYPE not in rd.DECISION_TYPES
    assert fpc.FIELD_POLICY_DECISION_TYPE not in rd.DECISION_TABLE_DECISION_TYPES
    assert fpc.FIELD_POLICY_DECISION_TYPE not in ram.RULE_ACTION_MATRIX
    assert set(fpc.FIELD_POLICY_OUTPUT_FIELDS) == {
        'field_id', 'visibility', 'required', 'read_only',
        'default_value', 'reason'}


def test_field_policy_output_whitelist_and_types():
    payload = fpc.validate_field_policy_output({
        'field_id': ' amount ',
        'visibility': 'hidden',
        'required': True,
        'read_only': False,
        'default_value': 10,
        'reason': 'context',
    })
    assert payload['field_id'] == 'amount'
    assert payload['visibility'] == 'hidden'

    with pytest.raises(ValueError, match=fpc.RULE_FIELD_POLICY_OUTPUT_INVALID):
        fpc.validate_field_policy_output({
            'field_id': 'amount', 'visibility': 'visible', 'extra': 1})
    with pytest.raises(ValueError, match=fpc.RULE_FIELD_POLICY_FIELD_INVALID):
        fpc.validate_field_policy_output({'field_id': '', 'visibility': 'visible'})
    with pytest.raises(ValueError, match=fpc.RULE_FIELD_POLICY_OUTPUT_INVALID):
        fpc.validate_field_policy_output({
            'field_id': 'amount', 'visibility': 'visible', 'required': 'yes'})
    with pytest.raises(ValueError, match=fpc.RULE_FIELD_POLICY_OUTPUT_INVALID):
        fpc.validate_field_policy_output({
            'field_id': 'amount', 'visibility': 'visible',
            'default_value': {'a': 1}})
    with pytest.raises(ValueError, match=fpc.RULE_FIELD_POLICY_OUTPUT_INVALID):
        fpc.validate_field_policy_output({
            'field_id': 'amount', 'visibility': 'visible',
            'reason': 'x' * 201})


def test_override_only_narrows_engine_policy():
    engine = {'visible': True, 'editable': True, 'required': False}
    result = fpc.apply_field_policy_override(engine, {
        'field_id': 'amount',
        'visibility': 'hidden',
        'required': True,
        'read_only': True,
        'default_value': 123,
        'reason': 'ctx',
    })
    assert result['visible'] is False
    assert result['editable'] is False
    assert result['required'] is True
    assert 'default_value' not in result
    assert result['reason'] == 'ctx'

    locked = {'visible': False, 'editable': False, 'required': True}
    widened = fpc.apply_field_policy_override(locked, {
        'field_id': 'amount',
        'visibility': 'visible',
        'required': False,
        'read_only': False,
    })
    assert widened['visible'] is False
    assert widened['editable'] is False
    assert widened['required'] is True

    default_ok = fpc.apply_field_policy_override(engine, {
        'field_id': 'amount',
        'visibility': 'visible',
        'default_value': 5,
    })
    assert default_ok['default_value'] == 5


def test_permission_filter_precedes_return():
    outputs = {
        'a': {'visible': True},
        'b': {'visible': True},
    }
    filtered = fpc.restrict_to_permitted_fields(outputs, ['a'])
    assert list(filtered) == ['a']
    assert fpc.restrict_to_permitted_fields(outputs, []) == {}
    assert set(outputs) == {'a', 'b'}


def test_precedence_documented():
    assert fpc.FIELD_POLICY_HARD_GUARD_ORDER == (
        'readonly_always', 'immutable', 'computed', 'ui_editable_false')
    assert fpc.FIELD_POLICY_PRECEDENCE[0] == 'permission'
    assert fpc.FIELD_POLICY_PRECEDENCE.index('readonly_always') < \
        fpc.FIELD_POLICY_PRECEDENCE.index('rule_field_policy')
    assert fpc.FIELD_POLICY_PRECEDENCE.index('rule_field_policy') < \
        fpc.FIELD_POLICY_PRECEDENCE.index('field_definition')
