# -*- coding: utf-8 -*-
"""integration_route 场景注册与 Decision DTO 契约（spec 2026-11-18 §6.3 / §6.5 P1-1、P1-2）。

P1 只登记载体与因子轴：instrumented=False；载体加载（P1-4）与 trace 分支
（P1-6）落地前不得进入 trace，否则会落到 doc_flow 被静默求值。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from meta.core import rule_scenarios  # noqa: E402
from meta.core.rule_decisions import (  # noqa: E402
    DecisionError,
    IntegrationRouteDecision,
    RouteTarget,
)
from meta.core.rule_scenarios import (  # noqa: E402
    SCENARIO_FACTOR_KEYS,
    TRACE_SCENARIOS,
    get_scenario,
    validate_registry,
)

VIEW_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), '..', '..', 'meta', 'schemas', 'rule_center_view.yaml'))


# ----------------------------------------------------------------------
# P1-1 场景注册（declaration-only）
# ----------------------------------------------------------------------

def test_scenario_registered_as_declaration_only():
    validate_registry()
    spec = get_scenario('integration_route')
    assert spec is not None
    assert spec.source == 'integration'
    assert spec.semantic_class == 'decision'
    assert spec.semantic_type == 'routing'
    assert spec.legacy_rule_type == 'trigger'
    assert spec.trace_policy == 'all'
    assert spec.factor_keys == ('event_name', 'object_type', 'connection_id')
    assert spec.instrumented is False
    assert spec.handler is None
    assert spec.global_projection is False

    assert 'integration' in rule_scenarios.SOURCES
    assert 'integration' in rule_scenarios.NOT_INSTRUMENTED_SOURCES
    assert 'integration_route' not in TRACE_SCENARIOS
    assert SCENARIO_FACTOR_KEYS['integration_route'] == (
        'event_name', 'object_type', 'connection_id')


def test_legacy_dimension_fields_unchanged():
    assert rule_scenarios.DIMENSION_FIELDS == (
        'org_id', 'document_type_id', 'line_type_id', 'item_group_id')


def test_view_config_declares_integration_source():
    from meta.services.rule_catalog_service import RuleCatalogService

    config = RuleCatalogService(view_path=VIEW_PATH).get_view_config()
    assert 'integration' in [entry['id'] for entry in config['sources']]
    assert 'integration_route' not in config['trace']['scenarios']


# ----------------------------------------------------------------------
# P1-2 Decision DTO（spec §6.3 字段契约）
# ----------------------------------------------------------------------

def test_route_decision_contract():
    decision = IntegrationRouteDecision(
        decision='route',
        rule_key='INT-SO-001',
        targets=(RouteTarget('erp_prod', '/api/sales-orders'),),
        payload_keys=('sales_order_id', 'customer_code', 'amount'),
        failure_action='route',
        explain=({'rule_key': 'INT-SO-001'},),
        idempotency={'key': 'evt-1', 'ttl_hours': 24},
    )
    assert decision.as_dict() == {
        'decision': 'route',
        'rule_key': 'INT-SO-001',
        'targets': [{'connection': 'erp_prod',
                     'endpoint': '/api/sales-orders', 'method': 'POST'}],
        'payload_keys': ['sales_order_id', 'customer_code', 'amount'],
        'failure_action': 'route',
        'explain': [{'rule_key': 'INT-SO-001'}],
        'idempotency': {'key': 'evt-1', 'ttl_hours': 24},
    }


def test_route_target_requires_connection():
    with pytest.raises(DecisionError):
        RouteTarget('  ')


def test_failure_action_is_closed_set():
    with pytest.raises(DecisionError):
        IntegrationRouteDecision(decision='route', failure_action='retry')


def test_failure_actions_derived_from_action_matrix():
    """F-1：动作词表只允许在 rule_action_matrix 声明一次。"""
    from meta.core.models_enums import RuleType
    from meta.core.rule_action_matrix import DEFAULT, allowed_actions
    from meta.core.rule_decisions import FAILURE_ACTIONS

    assert FAILURE_ACTIONS == allowed_actions(RuleType.TRIGGER) - {DEFAULT}
    assert {'route', 'notify', 'hold'} <= FAILURE_ACTIONS
    assert 'default' not in FAILURE_ACTIONS
    assert 'block' not in FAILURE_ACTIONS


def test_idempotency_ttl_capped():
    with pytest.raises(DecisionError):
        IntegrationRouteDecision(
            decision='route', idempotency={'ttl_hours': 169})
    decision = IntegrationRouteDecision(
        decision='skip', idempotency={'ttl_hours': 168})
    assert decision.idempotency == {'ttl_hours': 168}
