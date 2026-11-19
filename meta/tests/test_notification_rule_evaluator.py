# -*- coding: utf-8 -*-
"""notification 规则求值器（M8-2 / R-A14 ~ R-A15）。

设计真源：docs/specs/spec-rule-model-2026-11-10.md §13.5 ~ §13.6。
"""
import time
from types import SimpleNamespace

import pytest

from meta.core import actor_directory
from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.models import registry
from meta.core.notification_rule_evaluator import evaluate
from meta.core.rule_trace_service import RuleTraceService
from meta.core.yaml_loader import parse_rule

OBJECT_TYPE = 'demo_notify_order'


def _rule(**overrides):
    data = {
        'id': 'R-N1',
        'name': '大额确认通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': 'amount >= 1000',
        'channels': ['in_app', 'email'],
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
        'new_values': {'amount': 5000, 'created_by': 7, 'status': 'confirmed'},
    }
    data.update(overrides)
    return data


def _actor(uid, _ds=None):
    return {'id': uid}


def test_rule_hit_builds_routing(register):
    register(_rule())
    decision = evaluate(_event(), actor_validator=_actor)

    assert decision.matched is True
    assert decision.send is True
    assert decision.rule_key == 'R-N1'
    assert decision.channels == ['in_app', 'email']
    assert decision.recipients[0]['user_ids'] == [7]
    assert decision.template == 'bo.status_changed'
    assert decision.dedupe_key == '99:in_app:user:7:bo.status_changed'
    assert len(decision.dedupe_keys) == 2
    assert decision.explain and decision.explain[0]['field'] == 'amount'
    assert decision.routing['dedupe_keys'] == decision.dedupe_keys


def test_no_rule_matched(register):
    register(_rule())
    decision = evaluate(_event(event_type='updated'), actor_validator=_actor)
    assert decision.matched is False
    assert decision.send is False
    assert decision.suppress_reason == 'no_rule_matched'
    assert decision.dedupe_key == ''


def test_recipient_unresolved_fails_closed(register):
    register(_rule())
    event = _event(new_values={'amount': 5000, 'status': 'confirmed'})
    decision = evaluate(event, actor_validator=_actor)
    assert decision.matched is True
    assert decision.send is False
    assert decision.suppress_reason == 'recipient_unresolved'
    assert decision.channels  # 路由仍然可见，便于排查


def test_disabled_rule_reports_rule_disabled(register):
    register(_rule(enabled=False))
    decision = evaluate(_event(), actor_validator=_actor)
    assert decision.matched is False
    assert decision.suppress_reason == 'rule_disabled'


def test_template_channels_used_when_rule_declares_none(register):
    register(_rule(channels=[]))
    decision = evaluate(
        _event(), actor_validator=_actor,
        template_lookup=lambda name: {'channels': ['im'], 'event_name': name})
    assert decision.channels == ['im']


def test_channel_unsupported_is_suppressed(register):
    register(_rule(channels=['in_app']))
    decision = evaluate(
        _event(), actor_validator=_actor, supported_channels=('email',))
    assert decision.matched is True
    assert decision.send is False
    assert decision.suppress_reason == 'channel_unsupported'


def test_per_event_dedupe_omits_recipient(register):
    register(_rule(dedupe='per_event'))
    decision = evaluate(_event(), actor_validator=_actor)
    assert decision.dedupe_key == '99:in_app:bo.status_changed'


def test_dedupe_key_is_deterministic(register):
    register(_rule())
    first = evaluate(_event(), actor_validator=_actor)
    second = evaluate(_event(), actor_validator=_actor)
    assert first.dedupe_key == second.dedupe_key
    assert first.dedupe_keys == second.dedupe_keys


def test_condition_not_matched(register):
    register(_rule())
    event = _event(new_values={'amount': 10, 'created_by': 7})
    decision = evaluate(event, actor_validator=_actor)
    assert decision.matched is False
    assert decision.suppress_reason == 'no_rule_matched'
    assert decision.evaluations[0]['status'] == 'not_matched'


def test_priority_wins_first(register):
    register(
        _rule(id='R-LOW', priority=1, template='low'),
        _rule(id='R-HIGH', priority=99, template='high'),
    )
    decision = evaluate(_event(), actor_validator=_actor)
    assert decision.rule_key == 'R-HIGH'
    assert decision.template == 'high'


def test_trace_emits_notify_stage(register, monkeypatch):
    monkeypatch.setattr(
        actor_directory, 'resolve_actor_optional',
        lambda uid, ds=None: {'id': uid})
    register(_rule())
    node = RuleTraceService()._notification(
        OBJECT_TYPE,
        {'created_by': 7, 'amount': 5000},
        {'event_name': BO_STATUS_CHANGED},
        None,
        time.perf_counter(),
    )
    assert node['scenario'] == 'notification'
    assert node['stage'] == 'notify'
    assert node['decision'] == 'matched'
    assert node['detail']['routing']['channels'] == ['in_app', 'email']
    assert node['detail']['suppress_reason'] is None
    assert 'source_bo' not in node['detail']


def test_trace_without_event_name_is_skipped(register):
    register(_rule())
    node = RuleTraceService()._notification(
        OBJECT_TYPE, {}, {}, None, time.perf_counter())
    assert node['scenario'] == 'notification'
    assert node['stage'] == 'notify'
    assert node['decision'] == 'skipped'
    assert node['skip_reason'] == 'event_name_missing'
    assert node['detail']['suppress_reason'] == 'event_name_missing'
