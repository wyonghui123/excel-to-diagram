# -*- coding: utf-8 -*-
"""notification 规则场景：注册 / 解析 / 加载期校验（M8-1 / R-A13）。

设计真源：docs/specs/spec-rule-model-2026-11-10.md §13.3 ~ §13.4。
"""
from types import SimpleNamespace

from meta.core import rule_scenarios
from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.rule_declaration_validator import validate_notification_rules
from meta.core.yaml_loader import parse_rule


def _rule(**overrides):
    data = {
        'id': 'R-NOTIFY-1',
        'name': '状态变更通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': "status = 'confirmed'",
        'channels': ['in_app', 'email'],
        'recipients': [{'kind': 'record_owner'}],
        'template': 'bo.status_changed',
        'dedupe': 'per_recipient',
        'augment_subscribers': False,
        'priority': 100,
        'effective_from': '2026-01-01',
    }
    data.update(overrides)
    return parse_rule(data)


def _obj(rule):
    return SimpleNamespace(id='sales_order', rules=[rule])


def test_scenario_is_registered():
    spec = rule_scenarios.get_scenario('notification')
    assert spec is not None
    assert spec.handler == 'notification'
    assert spec.stage == 'notify'
    assert spec.trace_policy == 'all'
    assert spec.global_projection is False
    assert 'notification' in rule_scenarios.SOURCES
    assert rule_scenarios.SOURCE_CARRIERS['notification'] == 'bo_yaml'
    assert rule_scenarios.TRACE_SCENARIO_HANDLERS['notification'] == 'notification'
    assert 'notify' in rule_scenarios.TRACE_STAGES


def test_parse_reads_notification_fields():
    rule = _rule()
    assert rule.source_tags == ['notification']
    assert rule.event_name == BO_STATUS_CHANGED
    assert rule.channels == ['in_app', 'email']
    assert rule.recipients == [{'kind': 'record_owner'}]
    assert rule.notification_template == 'bo.status_changed'
    assert rule.dedupe == 'per_recipient'
    assert rule.augment_subscribers is False


def test_valid_rule_has_no_errors():
    assert validate_notification_rules([_obj(_rule())]) == []


def test_unknown_event_is_rejected():
    errors = validate_notification_rules(
        [_obj(_rule(event_name='x.not_registered'))])
    assert [error.code for error in errors] == [
        'RULE_NOTIFICATION_EVENT_UNKNOWN']


def test_invalid_channel_is_rejected():
    errors = validate_notification_rules([_obj(_rule(channels=['pigeon']))])
    assert 'RULE_NOTIFICATION_CHANNEL_INVALID' in [
        error.code for error in errors]


def test_invalid_recipient_kind_is_rejected():
    errors = validate_notification_rules(
        [_obj(_rule(recipients=[{'kind': 'everyone'}]))])
    assert 'RULE_NOTIFICATION_RECIPIENT_KIND_INVALID' in [
        error.code for error in errors]


def test_role_recipient_requires_ref():
    errors = validate_notification_rules(
        [_obj(_rule(recipients=[{'kind': 'role'}]))])
    assert 'RULE_NOTIFICATION_RECIPIENT_KIND_INVALID' in [
        error.code for error in errors]


def test_invalid_dedupe_is_rejected():
    errors = validate_notification_rules([_obj(_rule(dedupe='hourly'))])
    assert 'RULE_NOTIFICATION_DEDUPE_INVALID' in [
        error.code for error in errors]


def test_invalid_condition_is_rejected():
    errors = validate_notification_rules(
        [_obj(_rule(condition="a = 1 OR b = 2"))])
    assert 'RULE_NOTIFICATION_CONDITION_INVALID' in [
        error.code for error in errors]


def test_non_notification_rule_is_ignored():
    rule = parse_rule({
        'id': 'R-OTHER', 'name': '普通触发', 'type': 'trigger',
        'event_name': 'not-registered-at-all',
    })
    assert validate_notification_rules([_obj(rule)]) == []
