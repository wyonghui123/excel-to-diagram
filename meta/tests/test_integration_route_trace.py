# -*- coding: utf-8 -*-
"""integration_route trace 分支（spec-rule-model-platform-expansion §6.6 / P1-6）。

验证：
    · 场景声明 instrumented=True + stage='route'/handler='integration' 后，
      trace 产出真实路由节点（不再静默落到单据流）；
    · 命中 / 未命中 / 映射缺键 三类结论与 skip 原因可见（G-5 / G-9）；
    · F-3：声明了 handler 的场景必须有实现，未知 handler 必须报错。
"""
import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.rule_scenarios import SCENARIOS  # noqa: E402
from meta.core.rule_trace_service import (  # noqa: E402
    RuleTraceError,
    RuleTraceService,
)

_CONNECTIONS = {
    'erp_prod': {'id': 9, 'code': 'erp_prod',
                 'endpoint': 'https://erp.example.com'},
}

_RULE = {
    'rule_key': 'INT-T-001',
    'type': 'trigger',
    'object_type': 'sales_order',
    'priority': 100,
    'trigger': {
        'event_name': 'bo.status_changed',
        'condition': "new.status = 'confirmed'",
    },
    'target': {'connection': 'erp_prod', 'endpoint': '/api/sales-orders',
               'method': 'POST'},
    'payload': {'map': {'sales_order_id': 'new.id',
                        'amount': 'new.gross_amount'}},
    'failure_policy': {'then': 'route'},
}


@pytest.fixture
def route_env(monkeypatch):
    monkeypatch.setattr(
        'meta.core.integration_route_evaluator._load_rules',
        lambda: [dict(_RULE)],
    )
    monkeypatch.setattr(
        'meta.core.integration_route_evaluator._connection_lookup',
        lambda data_source: lambda code: _CONNECTIONS.get(code),
    )
    yield


def _trace(data, dims=None):
    result = RuleTraceService().build(
        'sales_order', data=data, scenarios=['integration_route'],
        dims=dims or {'event_name': 'bo.status_changed'},
    )
    return result['scenarios'][0]


def test_hit_renders_route_node(route_env):
    envelope = _trace({'id': 5, 'status': 'confirmed', 'gross_amount': 100})

    assert envelope['scenario'] == 'integration_route'
    assert envelope['stage'] == 'route'
    assert envelope['decision'] == 'matched'
    assert envelope['kind'] == 'hit'
    assert envelope['rule_id'] == 'INT-T-001'
    assert envelope['detail']['rules'][0]['status'] == 'hit'
    assert envelope['detail']['targets'][0]['endpoint_path'] == \
        '/api/sales-orders'
    assert envelope['detail']['skip_reason'] is None


def test_condition_false_is_miss_with_reason(route_env):
    envelope = _trace({'id': 5, 'status': 'draft', 'gross_amount': 100})

    assert envelope['decision'] == 'not_matched'
    assert envelope['kind'] == 'miss'
    assert envelope['skip_reason'] == 'condition_false'
    assert envelope['detail']['rules'][0]['status'] == 'not_matched'


def test_mapping_incomplete_is_terminal_skip(route_env):
    envelope = _trace({'id': 5, 'status': 'confirmed'})

    assert envelope['decision'] == 'skipped'
    assert envelope['kind'] == 'skip'
    assert envelope['skip_reason'] == 'mapping_incomplete'
    assert envelope['detail']['rules'][0]['status'] == 'mapping_incomplete'
    assert envelope['detail']['targets'] == []


def test_missing_event_name_does_not_route(route_env):
    result = RuleTraceService().build(
        'sales_order', data={'id': 5, 'status': 'confirmed'},
        scenarios=['integration_route'])
    envelope = result['scenarios'][0]

    assert envelope['decision'] == 'skipped'
    assert envelope['reason'] == 'event_name_missing'
    assert envelope['stage'] == 'route'


def test_every_declared_handler_has_implementation():
    from meta.core.rule_trace_service import _IMPLEMENTED_HANDLERS
    declared = {spec.handler for spec in SCENARIOS if spec.handler}
    assert declared <= _IMPLEMENTED_HANDLERS


def test_unknown_handler_fails_loudly():
    service = RuleTraceService()
    with pytest.raises(RuleTraceError):
        service._run_declared_handler(
            'no_such_handler', scenario='doc_flow', object_type='sales_order',
            record={}, record_id=None, factors={}, codes=None,
            from_state=None, to_state=None, data_source=None, started=0.0)


if __name__ == '__main__':
    pytest.main([__file__, '-q'])
