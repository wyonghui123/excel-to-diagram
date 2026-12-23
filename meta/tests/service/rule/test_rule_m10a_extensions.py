# -*- coding: utf-8 -*-
"""M10a 受控扩展注册表契约 / 租户白名单 / 失败隔离 / 审计留痕单测。"""
# ALLOW_SLEEP: 验证 timeout_seconds 隔离需让 resolver 短暂休眠超过超时（仅此用例）。
from __future__ import annotations

import time

import pytest

from meta.core import rule_extensions as rex
from meta.core import rule_fact_catalog as rfc
from meta.core.rule_metrics import MetricRegistry


def _fact_spec(**overrides):
    data = {
        'extension_id': 'ext_fact',
        'kind': 'fact_provider',
        'version': '1.0.0',
        'owner': 'partner_a',
        'capabilities': ('facts',),
        'tenant_scope': (1,),
        'contract': {
            'source': 'extension_provider',
            'fields': [{
                'field_id': 'ext_score', 'data_type': 'number',
                'label': '扩展分'}],
            'resolver': lambda object_id: [{
                'field_id': 'ext_score', 'data_type': 'number',
                'label': '扩展分'}],
        },
    }
    data.update(overrides)
    return data


def _action_spec(**overrides):
    data = {
        'extension_id': 'ext_action',
        'kind': 'action_handler',
        'version': '1.0.0',
        'owner': 'partner_a',
        'capabilities': ('actions',),
        'tenant_scope': '*',
        'priority': 10,
        'contract': {
            'decision_type': 'validation',
            'action': 'block',
            'handler': lambda params, context: {'handled': True, 'id': params.get('id')},
        },
    }
    data.update(overrides)
    return data


def test_extension_contract_and_kind_errors():
    registry = rex.ExtensionRegistry()
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(_fact_spec(kind='script'))
    assert exc.value.code == rex.RULE_EXTENSION_KIND_INVALID

    bad_source = _fact_spec(extension_id='ext_bad_source')
    bad_source['contract'] = dict(
        bad_source['contract'], source='custom_field')
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(bad_source)
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    duplicate = _fact_spec()
    registry.register(duplicate)
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(_fact_spec())
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    second_matrix = _action_spec(extension_id='ext_matrix')
    second_matrix['contract'] = dict(
        second_matrix['contract'], allowed_actions=['block', 'hold'])
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(second_matrix)
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    bad_decision = _action_spec(extension_id='ext_bad_decision')
    bad_decision['contract'] = dict(
        bad_decision['contract'], decision_type='field_policy')
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(bad_decision)
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID


def test_load_non_fail_fast_disables_invalid_and_records_health():
    registry = rex.ExtensionRegistry()
    errors = registry.load([
        _fact_spec(extension_id='ext_ok'),
        _fact_spec(extension_id='ext_bad', kind='unknown'),
    ])
    assert len(errors) == 1
    assert errors[0]['extension_id'] == 'ext_bad'
    assert registry.get('ext_ok') is not None
    assert registry.get('ext_bad') is None
    assert len(registry.health_errors()) == 1
    manifests = registry.manifests()
    assert manifests[0]['extension_id'] == 'ext_ok'
    assert 'resolver' not in manifests[0]['contract']

    with pytest.raises(rex.RuleExtensionError):
        rex.ExtensionRegistry().load(
            [_fact_spec(extension_id='ext_bad', kind='unknown')],
            fail_fast=True)


def test_metric_extension_contract_and_registry_install():
    registry = rex.ExtensionRegistry()
    spec = {
        'extension_id': 'ext_metric',
        'kind': 'metric',
        'version': '1.0.0',
        'owner': 'partner_a',
        'tenant_scope': [1],
        'contract': {
            'known_fields': {'sales_order': {'gross_amount'}},
            'metrics': [{
                'code': 'ext_double_amount',
                'formula': 'gross_amount * 2',
                'inputs': ['gross_amount'],
                'value_type': 'number',
                'label': '双倍金额',
                'description': '扩展测试度量',
                'object_type': 'sales_order',
                'precision': 2,
            }],
        },
    }
    registry.register(spec)
    specs = registry.metric_specs('ext_metric', tenant_id=1)
    assert specs[0]['code'] == 'ext_double_amount'
    metric_registry = MetricRegistry()
    registered = registry.install_metrics(
        'ext_metric', metric_registry, tenant_id=1)
    assert [item.code for item in registered] == ['ext_double_amount']
    assert metric_registry.get('sales_order', 'ext_double_amount') is not None

    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.metric_specs('ext_metric', tenant_id=99)
    assert exc.value.code == rex.RULE_EXTENSION_TENANT_DENIED

    bad = dict(spec, extension_id='ext_bad_metric')
    bad['contract'] = dict(spec['contract'], metrics=[dict(
        spec['contract']['metrics'][0], value_type='money')])
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(bad)
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    unknown_fact = dict(spec, extension_id='ext_unknown_fact')
    unknown_fact['contract'] = dict(
        spec['contract'], metrics=[dict(
            spec['contract']['metrics'][0], inputs=['unknown_fact'])],
        known_fields={'sales_order': {'gross_amount'}})
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(unknown_fact)
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID


def test_fact_provider_tenant_isolation_error_and_catalog_install():
    registry = rex.ExtensionRegistry()
    registry.register(_fact_spec())
    result = registry.call_fact_provider('ext_fact', 'sales_order', tenant_id=1)
    assert result['trace'] == {
        'extension_id': 'ext_fact', 'version': '1.0.0',
        'kind': 'fact_provider', 'source': 'extension_provider',
        'object_id': 'sales_order'}
    assert result['facts'][0]['field_id'] == 'ext_score'
    assert result['facts'][0]['source'] == 'extension_provider'

    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.call_fact_provider('ext_fact', 'sales_order', tenant_id=99)
    assert exc.value.code == rex.RULE_EXTENSION_TENANT_DENIED

    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.call_fact_provider('ext_unknown', 'sales_order', tenant_id=1)
    assert exc.value.code == rex.RULE_EXTENSION_UNKNOWN

    disabled_spec = _fact_spec(extension_id='ext_disabled', enabled=False)
    registry.register(disabled_spec)
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.call_fact_provider('ext_disabled', 'sales_order', tenant_id=1)
    assert exc.value.code == rex.RULE_EXTENSION_DISABLED

    error_spec = _fact_spec(extension_id='ext_error')
    error_spec['contract'] = dict(
        error_spec['contract'],
        resolver=lambda object_id: (_ for _ in ()).throw(RuntimeError('boom')))
    registry.register(error_spec)
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.call_fact_provider('ext_error', 'sales_order', tenant_id=1)
    assert exc.value.code == rex.RULE_EXTENSION_ERROR

    timeout_spec = _fact_spec(extension_id='ext_timeout', timeout_seconds=0.05)
    timeout_spec['contract'] = dict(
        timeout_spec['contract'],
        resolver=lambda object_id: (time.sleep(0.2) or []))
    registry.register(timeout_spec)
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.call_fact_provider('ext_timeout', 'sales_order', tenant_id=1)
    assert exc.value.code == rex.RULE_EXTENSION_ERROR

    try:
        registry.install_fact_provider('ext_fact', tenant_id=1)
        facts = rfc.object_facts('sales_order')
        by_id = {item['field_id']: item for item in facts['facts']}
        assert by_id['ext_score']['source'] == 'extension_provider'
    finally:
        registry.uninstall_fact_provider('ext_fact')
        rfc.clear_fact_providers()


def test_action_handler_priority_conflict_dispatch_and_fallback():
    registry = rex.ExtensionRegistry()
    events = []
    registry.register(_action_spec())
    low = _action_spec(
        extension_id='ext_action_low', priority=5,
        contract={
            'decision_type': 'validation', 'action': 'block',
            'handler': lambda params, context: {'handled': 'low'},
        })
    registry.register(low)
    winner = registry.resolve_action_handler(
        'validation', 'block', tenant_id=7)
    assert winner.extension_id == 'ext_action'

    dispatched = registry.dispatch_action(
        'validation', 'block', tenant_id=7,
        params={'id': 'SO1'}, audit_sink=events.append)
    assert dispatched['ok'] is True
    assert dispatched['data'] == {'handled': True, 'id': 'SO1'}
    assert dispatched['trace']['extension_id'] == 'ext_action'
    assert dispatched['trace']['version'] == '1.0.0'
    assert dispatched['trace']['kind'] == 'action_handler'
    assert events and events[-1]['extension_id'] == 'ext_action'
    assert registry.audit_events()[-1]['event'] == 'rule_extension.action_handler'

    conflict = _action_spec(
        extension_id='ext_action_conflict', priority=10,
        tenant_scope='*')
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.register(conflict)
    assert exc.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    failing = _action_spec(
        extension_id='ext_action_fail', priority=20,
        contract={
            'decision_type': 'validation', 'action': 'hold',
            'handler': lambda params, context: (_ for _ in ()).throw(
                RuntimeError('handler boom')),
        })
    registry.register(failing)
    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.dispatch_action(
            'validation', 'hold', tenant_id=7, params={})
    assert exc.value.code == rex.RULE_EXTENSION_ERROR

    fallback_calls = []
    fallback = lambda params, context: fallback_calls.append(params) or {
        'handled': 'builtin'}
    no_extension = {'extension_id': 'ext_route_disabled', 'kind': 'action_handler',
                    'version': '1.0.0', 'owner': 'partner_a', 'enabled': False,
                    'contract': {
                        'decision_type': 'validation', 'action': 'route',
                        'handler': lambda params, context: {'handled': 'ext'}}}
    registry.register(no_extension)
    dispatched = registry.dispatch_action(
        'validation', 'route', tenant_id=7, params={'id': 'SO2'},
        fallback=fallback)
    assert dispatched['trace']['fallback'] is True
    assert dispatched['data'] == {'handled': 'builtin'}
    assert len(fallback_calls) == 1
    assert dispatched['trace']['extension_id'] is None

    with pytest.raises(rex.RuleExtensionError) as exc:
        registry.dispatch_action(
            'validation', 'route', tenant_id=7, params={},
            extension_id='ext_route_disabled')
    assert exc.value.code == rex.RULE_EXTENSION_DISABLED


def test_owner_vocabularies_are_reused_not_duplicated():
    from meta.core.rule_action_matrix import RULE_ACTIONS
    from meta.core.rule_decisions import DECISION_TYPE_NAMES

    assert rex.EXTENSION_KINDS == (
        'fact_provider', 'metric', 'action_handler', 'doc_flow_hook',
        'doc_flow_check_hook', 'doc_flow_map_hook', 'doc_flow_create_hook')
    assert set(rex.EXTENSION_ERROR_CODES) == {
        'RULE_EXTENSION_UNKNOWN', 'RULE_EXTENSION_KIND_INVALID',
        'RULE_EXTENSION_CONTRACT_INVALID', 'RULE_EXTENSION_DISABLED',
        'RULE_EXTENSION_TENANT_DENIED', 'RULE_EXTENSION_ERROR',
        'RULE_EXTENSION_INCOMPATIBLE',
    }
    assert rex.HOOK_CONTRACT_VERSIONS == ('v1',)
    assert {'script', 'source_code'} <= set(rex.SCRIPT_PAYLOAD_KEYS)
    assert 'block' in RULE_ACTIONS
    assert 'validation' in DECISION_TYPE_NAMES


def test_bootstrap_extensions_entry_loads_and_returns_health():
    registry = rex.ExtensionRegistry()
    summary = rex.bootstrap_extensions(
        [_fact_spec(extension_id='ext_boot')], registry=registry)
    assert summary['ok'] is True
    assert summary['total'] == 1
    assert summary['extensions'][0]['extension_id'] == 'ext_boot'
    bad = rex.bootstrap_extensions(
        [_fact_spec(extension_id='ext_boot_bad', kind='bad')],
        registry=rex.ExtensionRegistry())
    assert bad['ok'] is False
    assert bad['errors'][0]['code'] == rex.RULE_EXTENSION_KIND_INVALID


def test_extension_health_summary_exposes_errors_and_manifests():
    registry = rex.ExtensionRegistry()
    assert registry.health_summary() == {
        'ok': True, 'total': 0,
        'platform_version': rex.current_platform_version(),
        'errors': [], 'extensions': []}
    registry.load([
        _fact_spec(extension_id='ext_ok'),
        _fact_spec(extension_id='ext_bad', kind='unknown'),
    ])
    summary = registry.health_summary()
    assert summary['ok'] is False
    assert summary['total'] == 1
    assert summary['errors'][0]['extension_id'] == 'ext_bad'
    assert summary['extensions'][0]['extension_id'] == 'ext_ok'


def test_action_handler_wired_into_rule_dispatcher():
    from meta.core.exceptions import ValidationFailedError
    from meta.core.rule_dispatcher import dispatch

    class _Decision:
        action = 'block'
        matched = True
        rule_key = 'dispatch_ext_rule'
        severity = 'error'

    registry = rex.ExtensionRegistry()
    registry.register(_action_spec(
        extension_id='ext_dispatch',
        contract={
            'decision_type': 'validation',
            'action': 'block',
            'handler': lambda params, context: {
                'ok': True, 'params': dict(params),
                'has_context': bool(context)},
        }))
    events = []
    result = dispatch(_Decision(), {
        'decision_type': 'validation',
        'tenant_id': 7,
        'extension_registry': registry,
        'extension_params': {'id': 'SO1'},
        'audit_sink': events.append,
    })
    assert result.applied[0]['extension_id'] == 'ext_dispatch'
    assert result.applied[0]['data'] == {
        'ok': True, 'params': {'id': 'SO1'}, 'has_context': True}
    assert result.trace['kind'] == 'action_handler'
    assert result.trace['decision_type'] == 'validation'
    assert result.explain['extension_id'] == 'ext_dispatch'
    assert events and events[-1]['extension_id'] == 'ext_dispatch'
    assert registry.audit_events()[-1]['event'] == 'rule_extension.action_handler'

    disabled = rex.ExtensionRegistry()
    disabled.register(_action_spec(
        extension_id='ext_disabled_dispatch', enabled=False))
    with pytest.raises(ValidationFailedError):
        dispatch(_Decision(), {
            'decision_type': 'validation',
            'tenant_id': 7,
            'extension_registry': disabled,
        })
    with pytest.raises(ValidationFailedError):
        dispatch(_Decision(), {
            'decision_type': 'validation',
            'extension_registry': registry,
        })
