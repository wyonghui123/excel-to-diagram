# -*- coding: utf-8 -*-
"""integration_route 求值（spec-rule-model-platform-expansion §6 / P1-5）。

覆盖 §6.5 #8 的 4 类用例：命中 / 未命中 / 字段变更 / 失败策略，
外加 G-4（fan-out 去重与确定性排序）、G-5（skip 原因闭集）、G-9（映射缺键）。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from meta.core import rule_predicate  # noqa: E402
from meta.core.integration_route_evaluator import (  # noqa: E402
    MAPPING_INCOMPLETE,
    ROUTE_SKIP_REASONS,
    evaluate,
)

CONNECTIONS = {
    'erp_prod': {'id': 9, 'code': 'erp_prod',
                 'endpoint': 'https://erp.example.com'},
    'wms_prod': {'id': 11, 'code': 'wms_prod',
                 'endpoint': 'https://wms.example.com'},
}


def _lookup(code):
    return CONNECTIONS.get(code)


def _rule(**overrides):
    rule = {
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
    rule.update(overrides)
    return rule


def _event(**overrides):
    event = {
        'id': 77,
        'object_type': 'sales_order',
        'object_id': 5,
        'event_type': 'state_changed',
        'changed_fields': ['status'],
        'old_values': {'status': 'draft'},
        'new_values': {'id': 5, 'status': 'confirmed', 'gross_amount': 120000},
        'payload': {'status': 'confirmed'},
    }
    event.update(overrides)
    return event


def _plan(rules=None, event=None):
    return evaluate(event or _event(), rules=rules or [_rule()],
                    connection_lookup=_lookup)


# ------------------------------------------------------------------ 命中
def test_hit_produces_target_and_route_decision():
    plan = _plan()

    assert plan.matched is True
    assert plan.skip_reason is None
    assert len(plan.targets) == 1
    target = plan.targets[0]
    assert target['connection_id'] == 9
    assert target['endpoint_path'] == '/api/sales-orders'
    assert target['recipient_key'] == 'rule:INT-T-001'
    assert target['channel'] == 'webhook'
    assert target['target_type'] == 'system'

    decision = plan.decisions[0]
    assert decision.decision == 'route'
    assert decision.rule_key == 'INT-T-001'
    assert [item.as_dict() for item in decision.targets] == [
        {'connection': 'erp_prod', 'endpoint': '/api/sales-orders',
         'method': 'POST'}]
    assert decision.payload_keys == ('sales_order_id', 'amount')
    assert decision.failure_action == 'route'
    assert decision.idempotency == {'key': '77', 'ttl_hours': 0}
    assert decision.explain[0]['passed'] is True


def test_mapping_falls_back_to_payload_projection():
    event = _event(new_values={'id': 5, 'status': 'confirmed'},
                   payload={'status': 'confirmed', 'gross_amount': 88})
    plan = _plan(event=event)
    assert len(plan.targets) == 1


# ------------------------------------------------------------------ 未命中
def test_condition_false_reports_skip_reason():
    event = _event(new_values={'id': 5, 'status': 'draft',
                               'gross_amount': 1})
    plan = _plan(event=event)

    assert plan.matched is False
    assert plan.targets == []
    assert plan.skip_reason == 'condition_false'
    assert [item['status'] for item in plan.evaluations] == ['not_matched']


def test_no_rule_for_object_type():
    plan = _plan(event=_event(object_type='purchase_order'))
    assert plan.skip_reason == 'no_rule_matched'
    assert plan.evaluations == []


def test_disabled_rule_is_not_routed():
    plan = _plan(rules=[_rule(enabled=False)])
    assert plan.matched is False
    assert plan.skip_reason == 'rule_disabled'


def test_effectivity_expired_rule_is_not_routed():
    plan = _plan(rules=[_rule(effective_to='2020-01-01')])
    assert plan.skip_reason == 'effectivity_expired'


def test_unresolved_connection_is_skipped():
    plan = _plan(rules=[_rule(target={'connection': 'missing'})])
    assert plan.matched is True
    assert plan.targets == []
    assert plan.skip_reason == 'target_unresolved'


# ------------------------------------------------------------------ 字段变更
def test_changed_fields_condition_uses_contains_operator():
    rule = _rule(trigger={
        'event_name': 'bo.status_changed',
        'condition': {'and': [
            {'field': 'changed_fields', 'op': 'contains', 'value': 'status'},
            {'field': 'new.gross_amount', 'op': '>=', 'value': 100000},
        ]},
    })
    assert len(_plan(rules=[rule]).targets) == 1

    other = _event(changed_fields=['amount'])
    plan = _plan(rules=[rule], event=other)
    assert plan.skip_reason == 'condition_false'


def test_contains_predicate_handles_list_and_text():
    passed = rule_predicate.evaluate(
        {'changed_fields': ['status', 'amount']},
        {'field_id': 'changed_fields', 'operator': 'contains',
         'value_text': 'amount'})
    assert passed.passed is True
    text = rule_predicate.evaluate(
        {'note': 'Big Deal'}, {'field_id': 'note', 'operator': 'contains',
                               'value_text': 'deal'})
    assert text.passed is True


# ------------------------------------------------------------------ 失败策略 / G-9
def test_mapping_incomplete_blocks_partial_payload():
    event = _event(new_values={'id': 5, 'status': 'confirmed'},
                   payload={'status': 'confirmed'})
    plan = _plan(event=event)

    assert plan.matched is True
    assert plan.targets == []
    assert plan.decisions == ()
    assert plan.skip_reason == MAPPING_INCOMPLETE
    status = plan.evaluations[0]
    assert status['status'] == MAPPING_INCOMPLETE
    assert 'amount' in status['reason']


def test_failure_action_follows_rule_policy():
    plan = _plan(rules=[_rule(failure_policy={'then': 'notify'})])
    assert plan.decisions[0].failure_action == 'notify'


def test_invalid_failure_action_does_not_break_evaluation():
    plan = _plan(rules=[_rule(failure_policy={'then': 'retry'})])
    assert plan.targets == []
    assert plan.skip_reason == 'no_rule_matched'
    assert plan.evaluations[0]['status'] == 'invalid_rule'


# ------------------------------------------------------------------ G-4 扇出
def test_fanout_dedupes_by_connection_and_endpoint():
    low = _rule(rule_key='INT-A', priority=10)
    high = _rule(rule_key='INT-B', priority=200)
    plan = _plan(rules=[low, high])

    assert len(plan.targets) == 1
    assert plan.decisions[0].rule_key == 'INT-B'
    assert plan.duplicates == [{
        'rule_key': 'INT-A',
        'duplicate_of': 'INT-B',
        'connection': 'erp_prod',
        'endpoint': '/api/sales-orders',
        'reason': 'duplicate_suppressed',
    }]
    # 确定性排序：priority 高者先求值
    assert [item['rule_key'] for item in plan.evaluations] == ['INT-B', 'INT-A']


def test_fanout_keeps_distinct_targets():
    first = _rule(rule_key='INT-A', priority=200)
    second = _rule(rule_key='INT-B', priority=100,
                   target={'connection': 'wms_prod', 'endpoint': '/api/x'})
    plan = _plan(rules=[first, second])
    assert len(plan.targets) == 2
    assert [item['connection_id'] for item in plan.targets] == [9, 11]


def test_scenario_declares_order_by_and_hit_policy():
    """F-6：排序键与选择口径进场景元数据，求值不另写一份。"""
    from meta.core.rule_scenarios import get_scenario
    spec = get_scenario('integration_route')
    assert spec.selection_hit_policy == 'all'
    assert spec.order_by == ('priority', 'rule_key')


def test_skip_reasons_are_closed_set():
    assert ROUTE_SKIP_REASONS == (
        'no_rule_matched',
        'condition_false',
        'rule_disabled',
        'target_unresolved',
        'duplicate_suppressed',
        'effectivity_expired',
        'event_schema_mismatch',
    )


def test_empty_event_does_not_raise():
    plan = evaluate({}, rules=[], connection_lookup=_lookup)
    assert plan.matched is False
    assert plan.skip_reason == 'no_rule_matched'


if __name__ == '__main__':
    pytest.main([__file__, '-q'])
