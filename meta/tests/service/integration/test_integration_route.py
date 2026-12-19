# -*- coding: utf-8 -*-
"""integration_route 场景注册与 Decision DTO 契约（spec 2026-11-18 §6.3 / §6.5 P1-1、P1-2）。

P1 只登记载体与因子轴：instrumented=False；载体加载（P1-4）与 trace 分支
（P1-6）落地前不得进入 trace，否则会落到 doc_flow 被静默求值。
P1-3 追加载体声明校验（§6.5 #5/#7、G-6/G-9、F-2/F-4）。
"""
import os
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core import rule_scenarios  # noqa: E402
from meta.core.rule_decisions import (  # noqa: E402
    DecisionError,
    IntegrationRouteDecision,
    RouteTarget,
)
from meta.core.rule_declaration_validator import (  # noqa: E402
    validate_integration_route_rules,
)
from meta.core.rule_scenarios import (  # noqa: E402
    SCENARIO_FACTOR_KEYS,
    TRACE_SCENARIOS,
    get_scenario,
    validate_registry,
)

VIEW_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), '..', '..', '..', '..', 'meta', 'schemas', 'rule_center_view.yaml'))


# ----------------------------------------------------------------------
# P1-1 场景注册 / P1-6 trace 接线
# ----------------------------------------------------------------------

def test_scenario_registered_with_trace_handler():
    validate_registry()
    spec = get_scenario('integration_route')
    assert spec is not None
    assert spec.source == 'integration'
    assert spec.semantic_class == 'decision'
    assert spec.semantic_type == 'routing'
    assert spec.legacy_rule_type == 'trigger'
    assert spec.trace_policy == 'all'
    assert spec.factor_keys == ('event_name', 'object_type', 'connection_id')
    assert spec.instrumented is True
    assert spec.stage == 'route'
    assert spec.handler == 'integration'
    assert spec.selection_hit_policy == 'all'
    assert spec.order_by == ('priority', 'rule_key')
    assert spec.global_projection is False

    assert 'integration' in rule_scenarios.SOURCES
    assert 'integration' not in rule_scenarios.NOT_INSTRUMENTED_SOURCES
    assert 'integration_route' in TRACE_SCENARIOS
    assert SCENARIO_FACTOR_KEYS['integration_route'] == (
        'event_name', 'object_type', 'connection_id')


def test_legacy_dimension_fields_unchanged():
    assert rule_scenarios.DIMENSION_FIELDS == (
        'org_id', 'document_type_id', 'line_type_id', 'item_group_id')


def test_view_config_declares_integration_source():
    from meta.services.rule_catalog_service import RuleCatalogService

    config = RuleCatalogService(view_path=VIEW_PATH).get_view_config()
    assert 'integration' in [entry['id'] for entry in config['sources']]
    # P1-6：trace 分支落地后，场景进入 trace 页签与阶段筛选
    assert 'integration_route' in config['trace']['scenarios']
    assert config['trace']['scenario_labels']['integration_route']
    assert config['trace']['stages']['route']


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


def test_failure_action_constructor_is_closed_set():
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


# ----------------------------------------------------------------------
# P1-3 载体声明校验（§6.5 #5/#7、G-6/G-9、F-2/F-4）
# ----------------------------------------------------------------------

ROUTE_PATH = os.path.join(
    ROOT, 'meta', 'integrations', 'integration_routes.yaml')


def _carrier_rules():
    with open(ROUTE_PATH, encoding='utf-8') as handle:
        return yaml.safe_load(handle)['rules']


def _valid_rule():
    return {
        'rule_key': 'INT-T-001',
        'type': 'trigger',
        'object_type': 'sales_order',
        'trigger': {'event_name': 'bo.status_changed'},
        'target': {'connection': 'erp_prod', 'endpoint': '/api/x'},
        'payload': {'map': {'sales_order_id': 'new.id'}},
        'failure_policy': {'then': 'route'},
    }


def _codes(errors):
    return [error.code for error in errors]


def test_carrier_samples_are_valid():
    rules = _carrier_rules()
    assert [rule['rule_key'] for rule in rules] == ['INT-SO-001', 'INT-PO-001']
    assert validate_integration_route_rules(rules) == []


def test_missing_connection_is_rejected():
    rule = _valid_rule()
    rule['target'] = {'endpoint': '/api/x'}
    assert 'INT_CONNECTION_MISSING' in _codes(
        validate_integration_route_rules([rule]))


def test_failure_action_is_closed_set():
    rule = _valid_rule()
    rule['failure_policy'] = {'then': 'retry'}
    assert 'INT_FAILURE_ACTION_INVALID' in _codes(
        validate_integration_route_rules([rule]))


def test_payload_map_rejects_expressions():
    for expression in ('new.gross_amount * 1.1', 'upper(new.order_no)',
                       'new.gross_amount or 0'):
        rule = _valid_rule()
        rule['payload'] = {'map': {'amount': expression}}
        assert 'INT_PAYLOAD_MAP_INVALID' in _codes(
            validate_integration_route_rules([rule])), expression


def test_unknown_event_and_field_are_rejected():
    rule = _valid_rule()
    rule['trigger'] = {'event_name': 'sales_order.confirmed'}
    rule['payload'] = {'map': {'amount': 'new.total_amount'}}
    codes = _codes(validate_integration_route_rules([rule]))
    assert 'INT_EVENT_UNKNOWN' in codes
    assert 'INT_FIELD_UNKNOWN' in codes


def test_duplicate_rule_key_is_rejected():
    rule = _valid_rule()
    assert 'INT_RULE_DUPLICATE' in _codes(
        validate_integration_route_rules([rule, dict(rule)]))


def test_scenario_validators_cover_instrumented_and_configurable():
    """F-4：场景注册表与声明校验器不得脱节。"""
    from meta.core.rule_declaration_validator import SCENARIO_VALIDATORS

    missing = [
        spec.scenario for spec in rule_scenarios.SCENARIOS
        if (spec.instrumented or spec.configurable)
        and spec.scenario not in SCENARIO_VALIDATORS
    ]
    assert missing == []
    # 未接 trace 也要有声明校验（载体先行，P1-3）
    assert 'integration_route' in SCENARIO_VALIDATORS


def test_validate_all_dispatches_integration_routes():
    from meta.core.rule_declaration_validator import validate_all

    rule = _valid_rule()
    rule['target'] = {}
    errors = validate_all(objects=[], integration_routes=[rule])
    assert _codes(errors) == ['INT_CONNECTION_MISSING']


@pytest.fixture(autouse=True)
def _p2_bind_platform_ds(tmp_path):
    from meta.core.tenant_context import tenant_scope
    from meta.tests import test_db_support as _tds
    with tenant_scope(1):
        if _tds.current_backend() != 'sqlite':
            _tds.make_ds(tmp_path, 'bind.db')
        yield
