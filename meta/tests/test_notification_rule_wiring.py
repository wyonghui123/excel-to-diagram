# -*- coding: utf-8 -*-
"""notification 规则接线：payload / 去重 / 订阅三层优先级（M8-3 / R-A15 ~ R-A16）。

设计真源：docs/specs/spec-rule-model-2026-11-10.md §13.6 ~ §13.7。
"""
from types import SimpleNamespace

import pytest

from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.models import registry
from meta.core.notification_rule_evaluator import evaluate
from meta.core.rule_dispatcher import _handle_notify
from meta.core.yaml_loader import parse_rule
from meta.services.notification_rule_service import NotificationRuleService

OBJECT_TYPE = 'demo_notify_order'


def _rule(**overrides):
    data = {
        'id': 'R-N1',
        'name': '大额确认通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': 'amount >= 1000',
        'channels': ['in_app'],
        'recipients': [{'kind': 'record_owner'}],
        'template': 'bo.status_changed',
        'dedupe': 'per_recipient',
        'priority': 10,
    }
    data.update(overrides)
    return parse_rule(data)


@pytest.fixture
def register():
    created = []

    def _register(*rules):
        registry.register(SimpleNamespace(id=OBJECT_TYPE, rules=list(rules)))
        created.append(OBJECT_TYPE)

    yield _register
    for object_type in created:
        registry.unregister(object_type)


def _event(**overrides):
    data = {
        'id': 99,
        'object_type': OBJECT_TYPE,
        'event_type': 'state_changed',
        'new_values': {'amount': 5000, 'created_by': 7},
    }
    data.update(overrides)
    return data


def _sub(sub_id, channel, user_id):
    return {'id': sub_id, 'channel': channel, 'recipient_user_id': user_id}


def _service():
    return NotificationRuleService(
        actor_validator=lambda uid, ds=None: {'id': uid})


def test_notify_payload_keeps_old_keys_and_adds_new(register):
    register(_rule())
    service = _service()
    decision = service.evaluate(_event())
    payload = service.notify_payload(decision, _event())

    assert payload['rule_key'] == 'R-N1'
    assert payload['object_type'] == OBJECT_TYPE
    assert payload['record_id'] == 99
    assert payload['message'] == ''
    assert payload['event_id'] == 99
    assert payload['channels'] == ['in_app']
    assert payload['dedupe_key'] == decision.dedupe_key
    assert payload['template'] == 'bo.status_changed'
    assert 'suppress_reason' not in payload


def test_handle_notify_preserves_legacy_payload():
    captured = {}
    ctx = {
        'rule_key': 'R-1',
        'object_type': 'demo',
        'record_id': 3,
        'message': 'hello',
        'notify': captured.update,
    }
    result = _handle_notify(None, ctx)
    assert result['action'] == 'notify'
    assert captured == {
        'rule_key': 'R-1',
        'object_type': 'demo',
        'record_id': 3,
        'message': 'hello',
    }


def test_handle_notify_appends_routing_keys():
    captured = {}
    ctx = {
        'rule_key': 'R-1',
        'object_type': 'demo',
        'record_id': 3,
        'message': 'hello',
        'notify': captured.update,
        'event_id': 3,
        'channels': ['in_app'],
        'recipients': [{'kind': 'user', 'user_ids': [7]}],
        'template': 'bo.status_changed',
        'dedupe_key': '3:in_app:user:7:bo.status_changed',
    }
    _handle_notify(None, ctx)
    assert captured['channels'] == ['in_app']
    assert captured['dedupe_key'] == '3:in_app:user:7:bo.status_changed'
    assert captured['recipients'] == [{'kind': 'user', 'user_ids': [7]}]


def test_rule_takes_over_by_default(register):
    register(_rule())
    service = _service()
    subscribers = [_sub(1, 'in_app', 7), _sub(2, 'email', 8)]
    plan = service.plan(_event(), subscribers)

    assert plan.rule_matched is True
    assert plan.send is True
    assert plan.subscriptions == []
    assert [item['channel'] for item in plan.duplicate_suppressed] == ['in_app']
    assert plan.duplicate_suppressed[0]['reason'] == 'duplicate_suppressed'


def test_augment_subscribers_keeps_non_overlapping(register):
    register(_rule(augment_subscribers=True))
    service = _service()
    subscribers = [_sub(1, 'in_app', 7), _sub(2, 'email', 8)]
    plan = service.plan(_event(), subscribers)

    assert [item['id'] for item in plan.subscriptions] == [2]
    assert [item['subscription_id'] for item in plan.duplicate_suppressed] == [1]


def test_unmatched_rule_keeps_subscribers(register):
    register(_rule())
    service = _service()
    subscribers = [_sub(1, 'in_app', 7)]
    plan = service.plan(_event(event_type='updated'), subscribers)

    assert plan.rule_matched is False
    assert plan.subscriptions == subscribers
    assert plan.suppress_reason is None


def test_unmatched_rule_without_subscribers_is_skipped(register):
    service = NotificationRuleService()
    plan = service.plan(_event(event_type='updated'), [])
    assert plan.rule_matched is False
    assert plan.subscriptions == []
    assert plan.suppress_reason == 'no_subscriber'


def test_suppressed_rule_clears_subscribers(register):
    register(_rule())
    service = _service()
    event = _event(new_values={'amount': 5000})
    plan = service.plan(event, [_sub(1, 'in_app', 7)])

    assert plan.rule_matched is True
    assert plan.send is False
    assert plan.subscriptions == []
    assert plan.suppress_reason == 'recipient_unresolved'


def test_dedupe_key_survives_service_evaluate(register):
    register(_rule())
    service = _service()
    first = service.evaluate(_event())
    second = service.evaluate(_event())
    direct = evaluate(_event(), actor_validator=lambda uid, ds=None: {'id': uid})
    assert first.dedupe_key == second.dedupe_key == direct.dedupe_key
