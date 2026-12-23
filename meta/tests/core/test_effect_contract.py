# -*- coding: utf-8 -*-
"""L23 B0 通用 Effect 执行协议纯契约测试（spec §3–§5）。

覆盖：错误码 owner 边界、ExecutionRef 摘要稳定/租户绑定/篡改拒绝、
capability/plan/receipt/compensation 校验、失败语义判定矩阵、
幂等键与资源租约键稳定性。
"""
from __future__ import annotations

import pytest

from meta.core import change_control_contract as cc
from meta.core import effect_contract as ec

pytestmark = pytest.mark.unit

SHA = 'a' * 64


def _ref(**overrides):
    kwargs = {
        'effect_kind': 'seed',
        'resource_key': 'tenant:101:seed:batch-1',
        'resolver_type': 'seed_manifest_batch',
        'resolver_ref': 'batch-20261221-01',
        'tenant_id': 101,
        'env': 'staging',
        'metadata': {'trigger_batch_id': 'batch-1', 'row_count': 12},
    }
    kwargs.update(overrides)
    return ec.build_execution_ref(**kwargs)


def _capability(**overrides):
    data = {
        'kind': 'seed',
        'contract_version': '1.0',
        'reversible': True,
        'compensatable': True,
        'snapshot_required': False,
        'supports_verify': True,
        'supports_reconcile': True,
        'blast_radius': 'tenant',
        'retry_classes': ['reconcile_first'],
    }
    data.update(overrides)
    return data


def test_effect_error_codes_owner_and_no_synonym_codes():
    codes = ec.EFFECT_ERROR_CODES
    assert len(codes) == len(set(codes))
    assert all(code.startswith('EFFECT_') for code in codes)
    assert not hasattr(ec, 'EFFECT_PLAN_MISMATCH')
    assert cc.CHANGE_PLAN_MISMATCH == 'CHANGE_PLAN_MISMATCH'
    assert ec.supported_effect_kinds() == tuple(cc.CHANGE_TYPES)
    assert ec.EFFECT_CONTRACT_OWNER.endswith('effect_contract.py')


def test_execution_ref_digest_is_deterministic_and_tamper_evident():
    ref = _ref()
    assert len(ref['content_digest']) == 64
    assert ref['ref_code'] == 'ER-staging-%s' % ref['content_digest'][:16]
    assert ec.validate_execution_ref(ref) == ref
    assert _ref() == ref

    changed = _ref(metadata={'trigger_batch_id': 'batch-1', 'row_count': 13})
    assert changed['content_digest'] != ref['content_digest']
    assert changed['ref_code'] != ref['ref_code']

    tampered = dict(ref, resolver_ref='batch-other')
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_execution_ref(tampered)
    assert exc_info.value.code == ec.EFFECT_REF_DIGEST_MISMATCH

    bad_code = dict(
        ref, ref_code='ER-staging-%s' % ('0' * 16))
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_execution_ref(bad_code)
    assert exc_info.value.code == ec.EFFECT_REF_DIGEST_MISMATCH


def test_execution_ref_tenant_env_binding_and_whitelists():
    ref = _ref()
    assert ec.validate_execution_ref(
        ref, expected_tenant_id=101, expected_env='staging')['ref_code'] == \
        ref['ref_code']

    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_execution_ref(None)
    assert exc_info.value.code == ec.EFFECT_REF_REQUIRED

    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_execution_ref(ref, expected_tenant_id=202)
    assert exc_info.value.code == ec.EFFECT_REF_TENANT_MISMATCH

    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_execution_ref(ref, expected_env='production')
    assert exc_info.value.code == ec.EFFECT_REF_TENANT_MISMATCH

    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.build_execution_ref(
            'ghost_effect', 'rk', 'flag_snapshot', 'snap-1',
            tenant_id=1, env='staging')
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED

    with pytest.raises(ec.EffectContractError) as exc_info:
        _ref(metadata={'rows': [{'code': 'x'}]})
    assert exc_info.value.code == ec.EFFECT_INVALID

    with pytest.raises(ec.EffectContractError) as exc_info:
        _ref(metadata={'trigger_batch_id': {'nested': True}})
    assert exc_info.value.code == ec.EFFECT_INVALID

    with pytest.raises(ec.EffectContractError) as exc_info:
        _ref(metadata={'secret_token': 'x'})
    assert exc_info.value.code == ec.EFFECT_INVALID

    with pytest.raises(ec.EffectContractError) as exc_info:
        _ref(plan_hash='short')
    assert exc_info.value.code == ec.EFFECT_INVALID


def test_resolved_digest_canonical_json_and_verify():
    assert ec.canonical_json({'b': 1, 'a': 2}) == '{"a":2,"b":1}'
    content = {'rows_digest': SHA, 'count': 12}
    digest = ec.compute_content_digest(content)
    assert len(digest) == 64
    assert ec.verify_resolved_digest(
        {'content_digest': digest}, digest) == digest
    ref = _ref()
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.verify_resolved_digest(ref, content)
    assert exc_info.value.code == ec.EFFECT_REF_DIGEST_MISMATCH
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.verify_resolved_digest({}, content)
    assert exc_info.value.code == ec.EFFECT_REF_REQUIRED


def test_capability_validation_positive_and_negative():
    normalized = ec.validate_capability(_capability())
    assert normalized['kind'] == 'seed'
    assert normalized['contract_version'] == '1.0'
    assert normalized['compensatable'] is True
    assert normalized['supports_canary'] is False
    assert normalized['retry_classes'] == ('reconcile_first',)
    assert normalized['requires_approval_action'] is None

    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_capability(_capability(kind='ghost'))
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_capability(_capability(extra_key=True))
    assert exc_info.value.code == ec.EFFECT_INVALID
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_capability(_capability(compensatable='yes'))
    assert exc_info.value.code == ec.EFFECT_INVALID
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_capability(_capability(blast_radius='galaxy'))
    assert exc_info.value.code == ec.EFFECT_INVALID
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_capability(_capability(retry_classes=['blind_retry']))
    assert exc_info.value.code == ec.EFFECT_INVALID


def test_failure_action_matrix_rollback_compensate_restore_reconcile():
    cap = _capability()
    irreversible = _capability(compensatable=False, reversible=False)
    assert ec.resolve_failure_action(
        applied=False, capability=cap)['action'] == 'rollback'
    assert ec.resolve_failure_action(
        applied=False, capability=cap, auto_rollback=False
    )['requires_human'] is True

    compensated = ec.resolve_failure_action(applied=True, capability=cap)
    assert compensated['action'] == 'compensate'
    assert compensated['automatic'] is True

    restore = ec.resolve_failure_action(
        applied=True, capability=irreversible, has_snapshot=True)
    assert restore['action'] == 'restore'
    assert restore['automatic'] is False
    assert restore['requires_human'] is True
    assert restore['reason_code'] == ec.EFFECT_COMPENSATION_UNAVAILABLE

    blocked = ec.resolve_failure_action(
        applied=True, capability=irreversible, has_snapshot=False)
    assert blocked['action'] == 'fail_closed'
    assert blocked['automatic'] is False
    assert blocked['reason_code'] == ec.EFFECT_IRREVERSIBLE_UNSUPPORTED

    unknown = ec.resolve_failure_action(
        applied=True, unknown=True, capability=cap)
    assert unknown['action'] == 'reconcile'
    assert unknown['automatic'] is True
    assert unknown['reason_code'] == ec.EFFECT_STATUS_UNKNOWN

    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.resolve_failure_action(applied=True, capability=None)
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED


def test_plan_receipt_and_compensation_plan_validation():
    plan = ec.validate_plan({
        'plan_hash': SHA,
        'effect_kind': 'feature_flag',
        'target': {'tenant_id': 101, 'env': 'staging', 'ring_code': 'canary'},
        'preconditions': ['flag registry reachable'],
        'actions_summary': ['set override on'],
        'risk_level': 'medium',
        'requires_approval': True,
        'reversible': True,
        'compensatable': True,
        'policy_version': 'builtin-2026.12.0',
    })
    assert plan['effect_kind'] == 'feature_flag'
    assert plan['target']['ring_code'] == 'canary'
    assert plan['preconditions'] == ('flag registry reachable',)
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_plan({
            'plan_hash': SHA, 'effect_kind': 'feature_flag',
            'target': {'tenant_id': 1, 'env': 'staging'},
            'actions_summary': ['x'], 'risk_level': 'bogus',
        })
    assert exc_info.value.code == ec.EFFECT_INVALID
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_plan({
            'plan_hash': SHA, 'effect_kind': 'feature_flag',
            'target': {'tenant_id': 1, 'env': 'staging'},
            'actions_summary': ['x'], 'risk_level': 'low',
            'payload': {'rows': []},
        })
    assert exc_info.value.code == ec.EFFECT_INVALID

    receipt = ec.validate_receipt({
        'receipt_id': 'rcpt-1',
        'execution_ref': 'ER-staging-0123456789abcdef',
        'step_ref': 'step-1',
        'status': 'verified',
        'ledger_ref': 'seed_deployment:17',
        'attempt': 1,
        'idempotency_key': SHA,
    })
    assert receipt['status'] == 'verified'
    assert receipt['ledger_ref'] == 'seed_deployment:17'
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_receipt({
            'receipt_id': 'rcpt-1',
            'execution_ref': 'ER-staging-0123456789abcdef',
            'status': 'invented_state',
        })
    assert exc_info.value.code == ec.EFFECT_INVALID
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_receipt({
            'receipt_id': 'rcpt-1',
            'execution_ref': 'ER-staging-0123456789abcdef',
            'status': 'failed',
            'error_code': 'lowercase_code',
        })
    assert exc_info.value.code == ec.EFFECT_INVALID

    comp = ec.validate_compensation_plan({
        'parent_change_id': 'CR-staging-20261221-abcdef',
        'target_receipt_ref': 'rcpt-1',
        'baseline_snapshot_ref': 'snap-1',
        'mode': 'restore',
        'preconditions': ['snapshot verified'],
        'irreversible_ack': True,
    })
    assert comp['mode'] == 'restore'
    assert comp['irreversible_ack'] is True
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_compensation_plan({
            'parent_change_id': 'CR-1',
            'target_receipt_ref': 'rcpt-1',
            'mode': 'restore',
        })
    assert exc_info.value.code == ec.EFFECT_REF_REQUIRED
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.validate_compensation_plan({
            'parent_change_id': 'CR-1',
            'target_receipt_ref': 'rcpt-1',
            'mode': 'teleport',
        })
    assert exc_info.value.code == ec.EFFECT_INVALID


def test_idempotency_key_and_resource_key_are_stable():
    first = ec.effect_idempotency_key(
        'change-1', 'target-1', 'step-1', SHA, 'seed', '1.0')
    again = ec.effect_idempotency_key(
        'change-1', 'target-1', 'step-1', SHA, 'seed', '1.0')
    other_target = ec.effect_idempotency_key(
        'change-1', 'target-2', 'step-1', SHA, 'seed', '1.0')
    assert first == again
    assert first != other_target
    assert len(first) == 64
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.effect_idempotency_key('c', 't', 's', 'bad', 'seed', '1.0')
    assert exc_info.value.code == ec.EFFECT_INVALID
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.effect_idempotency_key('', 't', 's', SHA, 'seed', '1.0')
    assert exc_info.value.code == ec.EFFECT_INVALID

    resource = ec.effect_resource_key(
        tenant_id=101, env='staging', effect_kind='seed',
        target_identity='tenant:101:batch-1')
    assert resource.startswith('rk:')
    assert resource == ec.effect_resource_key(
        tenant_id=101, env='staging', effect_kind='seed',
        target_identity='tenant:101:batch-1')
    assert resource != ec.effect_resource_key(
        tenant_id=101, env='production', effect_kind='seed',
        target_identity='tenant:101:batch-1')
    with pytest.raises(ec.EffectContractError) as exc_info:
        ec.effect_resource_key(
            tenant_id=101, env='staging', effect_kind='ghost',
            target_identity='x')
    assert exc_info.value.code == ec.EFFECT_KIND_UNSUPPORTED


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
