# -*- coding: utf-8 -*-
"""结构化条件 AST 归一/校验/求值测试（spec-rule-model-evolution M1 / FR-002）。"""
import pytest

from meta.core.rule_predicate import (
    CONDITION_INVALID,
    FACT_UNKNOWN,
    OPERATOR_INVALID,
    evaluate,
    evaluate_conditions,
    normalize_condition,
    resolve_fact,
    validate_condition,
)


def test_normalize_legacy_atom_and_list_to_canonical_ast():
    legacy = {'field_id': 'amount', 'operator': '>=', 'value_number': 1000}
    assert normalize_condition(legacy) == {
        'field': 'amount', 'op': 'ge', 'value': 1000,
    }
    assert normalize_condition([
        {'field': 'status', 'op': 'IN', 'value_text': 'draft,submitted'},
    ]) == {
        'logic': 'and',
        'children': [
            {'field': 'status', 'op': 'in', 'value': 'draft,submitted'},
        ],
    }


def test_normalize_nested_composite_and_value_fallback():
    node = {
        'logic': 'and',
        'conditions': [
            {'field_id': 'amount', 'operator': '>=', 'value': 100},
            {'logic': 'or', 'children': [
                {'field': 'kind', 'op': '=', 'value': 'A'},
                {'logic': 'not', 'children': [
                    {'field': 'locked', 'op': 'eq', 'value_text': '1'},
                ]},
            ]},
        ],
    }
    canonical = normalize_condition(node)
    assert canonical == {
        'logic': 'and',
        'children': [
            {'field': 'amount', 'op': 'ge', 'value': 100},
            {'logic': 'or', 'children': [
                {'field': 'kind', 'op': 'eq', 'value': 'A'},
                {'logic': 'not', 'children': [
                    {'field': 'locked', 'op': 'eq', 'value': '1'},
                ]},
            ]},
        ],
    }
    # original node not mutated
    assert node['logic'] == 'and'
    assert node['conditions'][0]['field_id'] == 'amount'


def test_canonical_value_key_works_in_evaluate_and_explain():
    result = evaluate({'amount': 1000}, {'field': 'amount', 'op': 'ge', 'value': 1000})
    assert result.passed is True
    assert result.explain == [{
        'field': 'amount', 'op': 'ge', 'expected': 1000,
        'actual': 1000, 'passed': True,
    }]
    # legacy keys keep precedence and explain expected
    legacy = evaluate(
        {'amount': 1000},
        {'field_id': 'amount', 'operator': '>=', 'value_number': 1000,
         'value_text': '999', 'value': 1})
    assert legacy.passed is True
    assert legacy.explain[0]['expected'] == 1000


def test_normalized_condition_matches_approval_evaluate_conditions():
    record = {'amount': 12000, 'status': 'active', 'org_id': 7}
    conditions = [
        {'field_id': 'amount', 'operator': '>=', 'value_number': 10000},
        {'field_id': 'status', 'operator': '=', 'value_text': 'frozen'},
    ]
    approval_result = evaluate_conditions(record, conditions)
    ast_result = evaluate(record, normalize_condition(conditions))
    assert approval_result.passed == ast_result.passed is False
    assert approval_result.explain == ast_result.explain
    assert [item['field'] for item in ast_result.explain] == ['amount', 'status']


def test_validate_condition_accepts_valid_and_reports_stable_codes():
    assert validate_condition(None) == []
    assert validate_condition([]) == []
    assert validate_condition(
        {'field': 'amount', 'op': 'ge', 'value': 100}, allowed_fields={'amount'}) == []

    errors = validate_condition(
        {'logic': 'xor', 'children': [{'field': 'x', 'op': 'reject', 'value': 1}]})
    codes = [item['code'] for item in errors]
    assert CONDITION_INVALID in codes
    assert OPERATOR_INVALID in codes

    empty_errors = validate_condition({'logic': 'and', 'children': []})
    assert [item['code'] for item in empty_errors] == [CONDITION_INVALID]

    fact_errors = validate_condition(
        {'field': 'unknown_field', 'op': 'eq', 'value': 1},
        allowed_fields={'amount'})
    assert [item['code'] for item in fact_errors] == [FACT_UNKNOWN]

    missing_op = validate_condition({'field': 'amount', 'value': 1})
    assert [item['code'] for item in missing_op] == [OPERATOR_INVALID]


def test_normalize_rejects_invalid_node_types_and_missing_fields():
    with pytest.raises(ValueError):
        normalize_condition('amount > 1')
    with pytest.raises(ValueError):
        normalize_condition({'op': 'eq', 'value': 1})
    with pytest.raises(ValueError):
        normalize_condition({'logic': 'and', 'children': 'bad'})


def test_resolve_fact_decisions_path_and_context_resolver():
    record = {'decisions': {'approval.expense_threshold': {'required': True}}}
    assert resolve_fact(record, 'decisions.approval.expense_threshold.required') is True
    assert resolve_fact(record, 'decisions.missing.key') is None
    assert resolve_fact({'amount': 10}, 'amount') == 10

    def _resolver(path):
        assert path == 'decisions.x.y'
        return 42

    result = evaluate(
        {'amount': 10},
        {'field': 'decisions.x.y', 'op': 'eq', 'value': 42},
        context={'decision_resolver': _resolver})
    assert result.passed is True
    assert result.explain[0]['actual'] == 42
