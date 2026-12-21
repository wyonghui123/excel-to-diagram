# -*- coding: utf-8 -*-
"""L23 B0 Effect 适配器注册表测试（显式白名单/协议校验/fail-closed）。"""
from __future__ import annotations

import pytest

from meta.core import effect_contract as ec
from meta.core.effect_adapter_registry import (
    EffectAdapterRegistry,
    describe_registry,
)

pytestmark = pytest.mark.unit


class _FakeAdapter:
    kind = 'feature_flag'
    contract_version = '1.0'

    def __init__(self, **capability_overrides):
        self._capability = {
            'kind': self.kind,
            'contract_version': self.contract_version,
            'reversible': True,
            'compensatable': True,
            'snapshot_required': True,
            'supports_verify': True,
            'supports_reconcile': True,
            'supports_canary': True,
            'requires_approval_action': 'flag-apply',
            'compensation_action': 'flag-restore',
            'blast_radius': 'tenant',
            'retry_classes': ['reconcile_first'],
        }
        self._capability.update(capability_overrides)

    def capability(self):
        return dict(self._capability)

    def resolve(self, ref, context):
        return {'ref': ref.get('ref_code'), 'context': dict(context or {})}

    def plan(self, intent, resolved, context):
        return {'plan_hash': 'a' * 64, 'effect_kind': self.kind}

    def validate(self, plan, context):
        return {'ok': True}

    def apply(self, plan, context):
        return {'receipt_id': 'rcpt-1', 'status': 'applied'}

    def verify(self, plan, receipt, context):
        return {'ok': True}

    def compensate(self, plan, receipt, context):
        return {'receipt_id': 'rcpt-2', 'status': 'compensated'}

    def restore(self, plan, receipt, snapshot_ref, context):
        return {'receipt_id': 'rcpt-3', 'status': 'restored'}

    def reconcile(self, execution_ref, context):
        return None


def test_registry_register_get_capability_and_summary():
    registry = EffectAdapterRegistry()
    adapter = _FakeAdapter()
    capability = registry.register(adapter)
    assert capability['kind'] == 'feature_flag'
    assert registry.has('feature_flag') is True
    assert registry.get('feature_flag') is adapter
    assert registry.capability('feature_flag')['compensatable'] is True
    assert registry.kinds() == ('feature_flag',)
    summary = describe_registry(registry)
    assert summary['registered'] == ['feature_flag']
    assert summary['capabilities']['feature_flag']['blast_radius'] == 'tenant'


def test_registry_unknown_and_unregistered_kinds_fail_closed():
    registry = EffectAdapterRegistry()
    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.get('feature_flag')
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED
    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.get('ghost_effect')
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED
    assert registry.has('ghost_effect') is False
    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.register(_FakeAdapter(kind='ghost_effect'))
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED


def test_registry_duplicate_requires_explicit_replace():
    registry = EffectAdapterRegistry()
    first = _FakeAdapter()
    second = _FakeAdapter(compensatable=False)
    registry.register(first)
    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.register(second)
    assert exc_info.value.code == ec.EFFECT_INVALID
    registry.register(second, replace=True)
    assert registry.get('feature_flag') is second
    assert registry.capability('feature_flag')['compensatable'] is False


def test_registry_rejects_incomplete_or_mismatched_adapter():
    registry = EffectAdapterRegistry()

    class _MissingMethod(_FakeAdapter):
        apply = None

    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.register(_MissingMethod())
    assert exc_info.value.code == ec.EFFECT_INVALID

    class _Mismatched(_FakeAdapter):
        kind = 'seed'

        def capability(self):
            capability = super().capability()
            capability['kind'] = 'feature_flag'
            return capability

    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.register(_Mismatched())
    assert exc_info.value.code == ec.EFFECT_INVALID

    with pytest.raises(ec.EffectContractError) as exc_info:
        registry.register(None)
    assert exc_info.value.code == ec.EFFECT_INVALID
