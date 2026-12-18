# -*- coding: utf-8 -*-
"""规则模型契约 SSOT 闭合测试（spec-rule-model-evolution M1 / FR-001）。"""
from meta.core import rule_decisions
from meta.core.rule_action_matrix import RULE_ACTIONS
from meta.core.rule_decisions import DECISION_TYPES, DECISION_TYPE_NAMES
from meta.core.rule_hit_policy import HIT_POLICIES, ORDER_BY
from meta.core.rule_predicate import COMPOSITE_LOGICS, OPERATORS, OPERATOR_ALIASES


def test_predicate_operators_are_derived_from_alias_table():
    assert OPERATORS == frozenset(OPERATOR_ALIASES.values())
    assert COMPOSITE_LOGICS == frozenset({'and', 'or', 'not'})
    # canonical names are the normalized forms themselves
    for canonical in OPERATORS:
        assert OPERATOR_ALIASES[canonical] == canonical
    # legacy aliases normalize to canonical values
    assert OPERATOR_ALIASES['>='] == 'ge'
    assert OPERATOR_ALIASES['gte'] == 'ge'
    assert OPERATOR_ALIASES['<='] == 'le'
    assert OPERATOR_ALIASES['lte'] == 'le'


def test_decision_types_registry_covers_all_typed_decisions():
    expected = {
        rule_decisions.ValidationDecision,
        rule_decisions.ApprovalRequirement,
        rule_decisions.AssignmentDecision,
        rule_decisions.DefaultDecision,
        rule_decisions.StateGuardDecision,
        rule_decisions.IntegrationRouteDecision,
    }
    assert set(DECISION_TYPES.values()) == expected
    assert DECISION_TYPE_NAMES == frozenset(DECISION_TYPES)
    assert len(DECISION_TYPES) == len(expected)


def test_decision_registry_references_action_and_hit_policy_owners():
    assert set(rule_decisions.ACTION_WORDS) == set(RULE_ACTIONS)
    assert 'first' in HIT_POLICIES
    assert ORDER_BY
