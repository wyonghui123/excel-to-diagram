# -*- coding: utf-8 -*-
"""解释/模拟覆盖收口测试（spec-rule-model-evolution M3 / FR-004）。"""
import json

import pytest

from meta.core.rule_decisions import (
    ApprovalRequirement,
    AssignmentDecision,
    DECISION_TYPES,
    DefaultDecision,
    IntegrationRouteDecision,
    StateGuardDecision,
    ValidationDecision,
    ValidationFinding,
)
from meta.core.rule_explainer import explain_decision
from meta.core.rule_scenarios import (
    READ_ONLY_SOURCES,
    SCENARIOS,
    SOURCES,
    source_capabilities,
)
from meta.services import control_parameter_service as cp_module
from meta.services.rule_catalog_service import RuleCatalogService
from meta.services.rule_simulate_service import (
    RuleSimulateError,
    RuleSimulateService,
    invalidate_simulate_cache,
)


def test_every_scenario_registers_explain_and_simulate_capability():
    for spec in SCENARIOS:
        if spec.instrumented:
            assert spec.stage or spec.stage_map
            assert spec.handler
        assert isinstance(spec.explain_supported, bool)
        assert isinstance(spec.simulate_supported, bool)
        if not spec.explain_supported:
            assert spec.explain_reason.strip()
        if not spec.simulate_supported:
            assert spec.simulate_reason.strip()


def test_catalog_sources_and_capabilities_are_closed():
    capabilities = source_capabilities()
    assert set(capabilities) == set(SOURCES)
    for source, item in capabilities.items():
        assert item['explain_status'] in ('supported', 'unsupported'), source
        assert item['simulate_status'] in ('supported', 'unsupported'), source
        if item['explain_status'] == 'unsupported':
            assert item['explain_reason'].strip(), source
        if item['simulate_status'] == 'unsupported':
            assert item['simulate_reason'].strip(), source
    for source in READ_ONLY_SOURCES:
        assert capabilities[source]['explain_status'] == 'unsupported'
        assert capabilities[source]['simulate_status'] == 'unsupported'

    service = RuleCatalogService()
    matrix = service.capabilities()
    assert {item['scenario'] for item in matrix['scenarios']} == {
        spec.scenario for spec in SCENARIOS}
    assert {item['source'] for item in matrix['sources']} == set(SOURCES)


def _sample_decisions():
    return [
        ('validation', ValidationDecision([
            ValidationFinding('E1', 'error', '金额超出上限'),
        ]), 'blocked'),
        ('approval', ApprovalRequirement(
            required=True, policy_code='AP-1', amount=100), 'matched'),
        ('assignment', AssignmentDecision(assignee='u1', reason='r'), 'assigned'),
        ('default', DefaultDecision(field='code', value='X', source_rule='R1'),
         'applied'),
        ('state_guard', StateGuardDecision(
            allowed=False, from_state='a', to_state='b',
            blocking_rules=('R-GUARD',)), 'rejected'),
        ('integration_route', IntegrationRouteDecision(
            decision='route', rule_key='int:1'), 'route'),
    ]


def test_explain_decision_covers_every_decision_type_with_uniform_envelope():
    assert set(DECISION_TYPES) == {
        'validation', 'approval', 'assignment', 'default',
        'state_guard', 'integration_route',
    }
    expected_keys = {
        'ok', 'scenario', 'decision', 'rule_id', 'source', 'reason',
        'factors', 'elapsed_ms',
    }
    samples = _sample_decisions()
    assert {decision_type for decision_type, _, _ in samples} == set(
        DECISION_TYPES)
    for decision_type, decision, expected_word in samples:
        result = explain_decision(decision_type, decision)
        assert set(result) == expected_keys, decision_type
        assert result['ok'] is True
        assert result['scenario'] == decision_type
        assert result['decision'] == expected_word
        assert result['factors']
        assert json.dumps(result, ensure_ascii=False)


def test_explain_decision_rejects_unknown_type_and_non_typed_payload():
    with pytest.raises(ValueError):
        explain_decision('unknown', DefaultDecision(field='a', value=1))
    with pytest.raises(ValueError):
        explain_decision('validation', 'not-a-decision')
    with pytest.raises(ValueError):
        explain_decision('state_guard', {'not_allowed': True})


class _FakeControlParameterResolver:
    def __init__(self):
        self.ds = None

    def candidates(self, code, dims, include_draft):
        return {
            'defined': True,
            'definition': {'value_type': 'string'},
            'default_value': 'net30',
            'rows': [{
                'id': 1, 'code': code, 'org_id': 1,
                'document_type_id': None, 'line_type_id': None,
                'item_group_id': None, 'specificity_rank': 50,
                'value': 'net45', 'status': 'active',
            }],
            'hit': {
                'id': 1, 'code': code, 'org_id': 1,
                'document_type_id': None, 'line_type_id': None,
                'item_group_id': None, 'specificity_rank': 50,
                'value': 'net45', 'status': 'active',
            },
        }

    def _matches(self, row, dims):
        return True

    def _convert(self, definition, value):
        return value


@pytest.fixture
def simulator(monkeypatch):
    resolver = _FakeControlParameterResolver()
    monkeypatch.setattr(
        cp_module, 'get_control_parameter_resolver', lambda: resolver)
    invalidate_simulate_cache()
    return RuleSimulateService()


def test_simulate_returns_unified_envelope_and_cache(simulator):
    result = simulator.simulate(
        'control_parameter', factors={'org_id': 1}, codes='payment_term')
    for key in (
            'scenario', 'candidates', 'selected', 'decisions', 'explain',
            'unmatched_reason', 'source_version', 'cached_at', 'status'):
        assert key in result, key
    assert result['status'] == 'ok'
    assert result['scenario'] == 'control_parameter'
    assert result['candidates']
    assert len(result['selected']) == 1
    assert result['selected'][0]['value'] == 'net45'
    assert result['decisions'][0]['decision'] == 'hit'
    assert result['explain']
    assert result['unmatched_reason'] == ''
    assert result['cached'] is False

    cached = simulator.simulate(
        'control_parameter', factors={'org_id': 1}, codes='payment_term')
    assert cached['cached'] is True
    assert cached['cached_at'] == result['cached_at']

    invalidate_simulate_cache()
    refreshed = simulator.simulate(
        'control_parameter', factors={'org_id': 1}, codes='payment_term')
    assert refreshed['cached'] is False


def test_simulate_unsupported_scenario_returns_structured_reason(simulator):
    result = simulator.simulate('numbering', factors={})
    assert result['ok'] is False
    assert result['status'] == 'unsupported'
    assert result['reason']
    assert result['candidates'] == []
    assert result['selected'] == []
    assert result['explain'] == []
    assert 'cached_at' in result


def test_simulate_missing_context_returns_structured_required(simulator):
    result = simulator.simulate('approval', object_type='sales_order')
    assert result['status'] == 'missing_context'
    assert 'data|record_id' in result['required']
    assert result['scenario'] == 'approval'
    assert result['candidates'] == []
    assert result['unmatched_reason']
    with pytest.raises(RuleSimulateError):
        simulator.simulate('approval', factors={'org_id': 1})
