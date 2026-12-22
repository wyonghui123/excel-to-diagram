# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 测试需直接推进变更状态（模拟并发 applying/回滚）并查计数（服务未暴露强制状态接口）。
"""PR-1.1 变更控制服务测试（TG-1.1）：生命周期/策略/审批/幂等/并发/隔离/无 payload 泄露。"""
from __future__ import annotations

import pytest

from meta.core import approval_policy_contract as approval
from meta.core import change_control_contract as cc
from meta.core import effect_contract as ec
from meta.core import policy_decision_contract as policy
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.change_control_contract import ChangeControlError
from meta.core.effect_contract import EffectContractError
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services.effect_execution_service import build_ref_for_content
from meta.services.approval_service import ApprovalService
from meta.services.change_control_service import (
    ChangeControlService,
    FLAG_NAME,
)
from meta.services.release_flag_service import ReleaseFlagService

pytestmark = pytest.mark.unit


def _payload(**overrides):
    data = {
        'change_type': 'extension_package',
        'title': 'install acme.erp 1.2.0',
        'publisher': 'acme',
        'namespace': 'acme.industry',
        'package_code': 'acme.industry.erp',
        'package_version': '1.2.0',
        'artifact_sha256': 'a' * 64,
        'plan_hash': 'b' * 64,
        'tenant_id': 101,
        'env': 'production',
        'requested_by': 'alice',
        'requested_by_type': 'user',
        'targets': [{'tenant_id': 101, 'env': 'production'}],
    }
    data.update(overrides)
    return data


def _count(db, table, where='', params=()):
    sql = 'SELECT COUNT(*) AS c FROM {0}'.format(table)
    if where:
        sql += ' WHERE ' + where
    return int(db.ds.query(sql, tuple(params))[0]['c'])


def _flag_execution_ref(flag_name='ENABLE_FLEET_ROLLOUT', state='on', *,
                        tenant_id=101, env='production'):
    """构建 feature_flag ExecutionRef 与对应 plan_hash（与 adapter 算法一致）。"""
    content = {'flag_name': flag_name, 'state': state}
    plan_hash = ec.compute_content_digest({
        'effect_kind': 'feature_flag',
        'flag_name': flag_name,
        'state': state,
    })
    ref = build_ref_for_content(
        'feature_flag', content, tenant_id=int(tenant_id), env=env,
        resolver_type='flag_snapshot',
        resolver_ref='%s=%s' % (flag_name, state),
        snapshot_ref='flag_state:clear', plan_hash=plan_hash)
    return plan_hash, ref


def _set_status(db, code, status):
    with db.ds.transaction():
        db.ds.execute(
            'UPDATE governance_change_requests SET status = ? WHERE change_code = ?',
            (status, code))


def _approve(db, change_code):
    svc = ChangeControlService(db.ds)
    detail = svc.get_change(change_code)
    approval_id = detail['approval_request_id']
    ApprovalService(db.ds).decide(
        approval_id, actor_id='bob', decision='approve',
        actor_roles=['release_approver'], principal_type='user')
    return ApprovalService(db.ds).get_request(approval_id)


def test_flag_default_off_and_override_toggle(db):
    svc = ChangeControlService(db.ds)
    assert svc.is_enabled() is False
    ReleaseFlagService(db.ds).set_override(
        FLAG_NAME, 'on', updated_by='ops', reason='TG-1.1 灰度')
    assert svc.is_enabled() is True
    assert svc.is_enabled(env={FLAG_NAME: 'false'}) is False


def test_plan_change_is_zero_write_and_computes_policy_preview(db):
    svc = ChangeControlService(db.ds)
    preview = svc.plan_change(_payload())
    assert preview['change_type'] == 'extension_package'
    assert len(preview['plan_hash']) == 64
    assert preview['risk_level'] == 'medium'
    assert preview['policy_preview']['effect'] == 'require_approval'
    assert preview['policy_preview']['reason_codes']
    assert _count(db, 'governance_change_requests') == 0
    assert _count(db, 'governance_policy_decisions') == 0


def test_create_rejects_extra_payload_and_returns_no_payload_fields(db):
    svc = ChangeControlService(db.ds)
    with pytest.raises(ChangeControlError) as exc_info:
        svc.create_change(_payload(payload={'secret': 's3cr3t'}))
    assert exc_info.value.code == cc.CHANGE_INVALID
    assert _count(db, 'governance_change_requests') == 0

    created = svc.create_change(_payload())
    assert created['status'] == 'draft'
    assert created['change_code'].startswith('CR-production-')
    assert created['risk_level'] == 'medium'
    assert created['plan_hash'] == 'b' * 64
    assert [t['status'] for t in created['targets']] == ['pending']
    assert 'plan_summary_json' not in created
    for value in created.values():
        assert 's3cr3t' not in str(value)


def test_create_idempotency_key_and_conflict(db):
    svc = ChangeControlService(db.ds)
    first = svc.create_change(_payload(), idempotency_key='req-1')
    again = svc.create_change(_payload(), idempotency_key='req-1')
    assert again['change_code'] == first['change_code']
    assert again.get('idempotent') is True
    assert _count(db, 'governance_change_requests') == 1
    with pytest.raises(ChangeControlError) as exc_info:
        svc.create_change(_payload(title='different'), idempotency_key='req-1')
    assert exc_info.value.code == cc.CHANGE_IDEMPOTENCY_CONFLICT
    assert _count(db, 'governance_change_requests') == 1


def test_production_submit_creates_approval_and_execute_requires_approval(db):
    svc = ChangeControlService(db.ds)
    plan_hash, ref = _flag_execution_ref(env='production')
    created = svc.create_change(_payload(
        change_type='feature_flag', title='set fleet rollout flag',
        plan_hash=plan_hash, execution_ref=ref))
    code = created['change_code']
    submitted = svc.submit_change(code, actor={'id': 'alice', 'type': 'user'})
    assert submitted['status'] == 'submitted'
    assert submitted['policy_decision']['effect'] == 'require_approval'
    assert submitted['approval_request']['status'] == 'pending'
    assert submitted['approval_request']['plan_hash'] == plan_hash
    assert submitted['approval_request']['required_approvals'] == 1

    with pytest.raises(ChangeControlError) as exc_info:
        svc.execute_change(code)
    assert exc_info.value.code == cc.CHANGE_REQUIRED

    request = _approve(db, code)
    assert request['status'] == 'approved'
    assert svc.get_change(code)['status'] == 'approved'
    executed = svc.execute_change(code, idempotency_key='exec-1')
    assert executed['status'] == 'applied', executed['targets']
    assert all(t['status'] == 'applied' for t in executed['targets'])
    assert all(t['result_ref'] for t in executed['targets'])
    # 重复执行幂等返回同一结果
    repeated = svc.execute_change(code, idempotency_key='exec-1')
    assert repeated['status'] == 'applied'
    with pytest.raises(ChangeControlError) as exc_info:
        svc.execute_change(code, idempotency_key='exec-2')
    assert exc_info.value.code == cc.CHANGE_IDEMPOTENCY_CONFLICT


def test_staging_low_risk_auto_approved_and_executed(db):
    svc = ChangeControlService(db.ds)
    plan_hash, ref = _flag_execution_ref(env='staging')
    payload = _payload(
        change_type='feature_flag', title='staging install',
        plan_hash=plan_hash, execution_ref=ref,
        env='staging', targets=[{'tenant_id': 101, 'env': 'staging'}])
    created = svc.create_change(payload)
    assert created['risk_level'] == 'low'
    submitted = svc.submit_change(created['change_code'])
    assert submitted['policy_decision']['effect'] == 'allow'
    assert submitted['status'] == 'approved'
    executed = svc.execute_change(created['change_code'])
    assert executed['status'] == 'applied', executed['targets']


def test_high_risk_quorum_two_and_self_agent_duplicate_rejected(db):
    svc = ChangeControlService(db.ds)
    high = _payload(
        title='migration with revert',
        plan_summary={
            'components': [{'kind': 'extension_package', 'rows': 10, 'revert': 2}],
            'totals': {'revert': 2},
        })
    created = svc.create_change(high)
    assert created['risk_level'] == 'high'
    code = created['change_code']
    submitted = svc.submit_change(code)
    approval_id = submitted['approval_request']['id']
    req = submitted['approval_request']
    assert req['quorum_rule'] == 'all_of'
    assert req['required_approvals'] == 2

    approvals = ApprovalService(db.ds)
    # 自批拒绝
    with pytest.raises(ApprovalPolicyError) as exc_info:
        approvals.decide(approval_id, actor_id='alice', decision='approve')
    assert exc_info.value.code == approval.APPROVAL_SELF_NOT_ALLOWED
    # Agent 不可审批
    with pytest.raises(ApprovalPolicyError) as exc_info:
        approvals.decide(
            approval_id, actor_id='agent:coder', decision='approve',
            principal_type='agent')
    assert exc_info.value.code == approval.APPROVAL_AGENT_NOT_ALLOWED
    assert _count(db, 'governance_approval_decisions') == 0

    first = approvals.decide(
        approval_id, actor_id='bob', decision='approve',
        actor_roles=['release_approver'])
    assert first['approval_status'] == 'pending'
    assert first['quorum']['approve_count'] == 1
    # 重复票拒绝
    with pytest.raises(ApprovalPolicyError) as exc_info:
        approvals.decide(approval_id, actor_id='bob', decision='approve')
    assert exc_info.value.code == approval.APPROVAL_DUPLICATE_DECISION
    second = approvals.decide(
        approval_id, actor_id='carol', decision='approve',
        actor_roles=['release_approver'])
    assert second['approval_status'] == 'approved'
    assert second['change_status'] == 'approved'
    assert _count(db, 'governance_approval_decisions', 'approval_request_id = ?',
                  (approval_id,)) == 2


def test_plan_hash_mismatch_rejected_with_zero_decision(db):
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_payload())
    code = created['change_code']
    submitted = svc.submit_change(code)
    approval_id = submitted['approval_request']['id']
    with db.ds.transaction():
        db.ds.execute(
            'UPDATE governance_change_requests SET plan_hash = ? WHERE change_code = ?',
            ('c' * 64, code))
    with pytest.raises(ChangeControlError) as exc_info:
        ApprovalService(db.ds).decide(
            approval_id, actor_id='bob', decision='approve')
    assert exc_info.value.code == cc.CHANGE_PLAN_MISMATCH
    assert _count(db, 'governance_approval_decisions') == 0


def test_expired_approval_fail_closed(db):
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_payload())
    submitted = svc.submit_change(created['change_code'])
    approval_id = submitted['approval_request']['id']
    with pytest.raises(ApprovalPolicyError) as exc_info:
        ApprovalService(db.ds).decide(
            approval_id, actor_id='bob', decision='approve',
            now='2099-01-01T00:00:00+00:00')
    assert exc_info.value.code == approval.APPROVAL_EXPIRED
    assert _count(db, 'governance_approval_decisions') == 0
    req = ApprovalService(db.ds).get_request(approval_id)
    assert req['status'] == 'expired'
    # 过期后 execute 也不可执行
    with pytest.raises(ChangeControlError) as exc_info:
        svc.execute_change(created['change_code'])
    assert exc_info.value.code in (cc.CHANGE_REQUIRED, approval.APPROVAL_EXPIRED)


def test_concurrent_apply_same_tenant_env_package_rejected(db):
    svc = ChangeControlService(db.ds)
    first = svc.create_change(_payload(title='first'))
    second = svc.create_change(_payload(title='second'))
    for item in (first, second):
        svc.submit_change(item['change_code'])
        _approve(db, item['change_code'])
    _set_status(db, first['change_code'], 'applying')
    with pytest.raises(ChangeControlError) as exc_info:
        svc.execute_change(second['change_code'])
    assert exc_info.value.code == cc.CHANGE_CONCURRENT_APPLY


def test_cancel_cancels_pending_approval_and_blocks_execute(db):
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_payload())
    code = created['change_code']
    submitted = svc.submit_change(code)
    approval_id = submitted['approval_request']['id']
    cancelled = svc.cancel_change(code, actor={'id': 'alice'}, reason='abort')
    assert cancelled['status'] == 'cancelled'
    assert ApprovalService(db.ds).get_request(approval_id)['status'] == 'cancelled'
    with pytest.raises(ChangeControlError) as exc_info:
        svc.execute_change(code)
    assert exc_info.value.code == cc.CHANGE_INVALID_TRANSITION


def test_rollback_only_applying_and_marks_targets(db):
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_payload())
    code = created['change_code']
    svc.submit_change(code)
    _approve(db, code)
    _set_status(db, code, 'applying')
    rolled = svc.rollback_change(code, actor={'id': 'alice'}, reason='bad')
    assert rolled['status'] == 'rolled_back'
    assert all(t['status'] == 'rolled_back' for t in rolled['targets'])
    # applied 终态不可回滚
    _set_status(db, code, 'applied')
    with pytest.raises(ChangeControlError) as exc_info:
        svc.rollback_change(code)
    assert exc_info.value.code == cc.CHANGE_INVALID_TRANSITION


def test_tenant_isolation_and_list_filters(db):
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_payload())
    code = created['change_code']
    with pytest.raises(ChangeControlError):
        svc.get_change(code, tenant_id=999)
    assert svc.list_changes(tenant_id=999) == []
    listed = svc.list_changes(tenant_id=101, env='production', status='draft')
    assert [item['change_code'] for item in listed] == [code]
    with pytest.raises(ChangeControlError):
        svc.list_changes(status='bogus')


def test_policy_decision_service_deny_on_revoked_subject(db):
    from meta.services.policy_decision_service import PolicyDecisionService
    svc = PolicyDecisionService(db.ds)
    decision = svc.evaluate(
        {'type': 'user', 'id': 'alice', 'status': 'revoked'},
        'apply.extension_package', {'type': 'change_request'},
        tenant_id=101, env='production', risk_level='high', target_count=1)
    assert decision['effect'] == 'deny'
    assert policy.POLICY_SUBJECT_REVOKED in decision['reason_codes']
    assert decision['id'] is not None
    assert len(decision['input_hash']) == 64
    stored = svc.get(decision['id'])
    assert stored['decision_code'] == decision['decision_code']
    assert stored['effect'] == 'deny'


def test_governance_api_routes_declare_login_and_permissions():
    from flask import Flask
    from meta.api.governance_api import governance_bp
    from meta.core import governance_permissions_contract as gov_perm

    app = Flask(__name__)
    app.register_blueprint(governance_bp)
    rules = [
        rule for rule in app.url_map.iter_rules()
        if rule.rule.startswith('/api/v2/governance')]
    assert len(rules) >= 11
    allowed = set(gov_perm.REUSED_PERMISSION_CODES) | set(
        gov_perm.GOVERNANCE_PERMISSION_CODES)
    seen = set()
    for rule in rules:
        view = app.view_functions[rule.endpoint]
        binding = getattr(view, '_permission_binding', None)
        assert binding and binding.get('value') in allowed, rule.rule
        seen.add(binding['value'])
    assert {
        gov_perm.PERMISSION_RULE_CENTER_READ,
        gov_perm.PERMISSION_RULE_CENTER_WRITE,
        gov_perm.PERMISSION_GOVERNANCE_APPROVE,
    } <= seen


def test_execute_change_dispatches_to_delivery_service_with_transient_payload(
        db):
    from meta.core import customizing_package as cp
    from meta.core import extension_package_contract as extension

    ReleaseFlagService(db.ds).set_override(
        FLAG_NAME, 'on', updated_by='ops', reason='adapter 测试')
    ReleaseFlagService(db.ds).set_override(
        'ENABLE_LEGACY_EXECUTION_PAYLOAD', 'on', updated_by='ops',
        reason='legacy payload 兼容测试')
    row = {
        'code': 'GOV_ADAPTER_TYPE', 'name': '适配器校验类型',
        'scope_bo': 'sales_order', 'level': 'header', 'direction': 0,
        'is_default': False, 'delivery_relevant': True, 'status': 'active',
        'document_category': 'standard',
    }
    component = cp.seal_component(
        'type_dictionary', 'types', {'type_definition': [row]})
    manifest = extension.build_extension_manifest(
        package_code='acme.industry.adapter', publisher='acme',
        namespace='acme.industry', package_type='industry', version='1.0.0',
        platform_compat='>=1.0.0 <2.0.0', scope='*',
        components=[component])
    from meta.services.rule_package_delivery_service import (
        RulePackageDeliveryService)
    delivery = RulePackageDeliveryService(db.ds)
    planned = delivery.plan_import(manifest, tenant_id=101, env='staging')
    svc = ChangeControlService(db.ds)
    payload = _payload(
        title='adapter install', package_code='acme.industry.adapter',
        package_version='1.0.0', env='staging',
        plan_hash=planned['plan_hash'],
        targets=[{'tenant_id': 101, 'env': 'staging'}])
    created = svc.create_change(payload)
    submitted = svc.submit_change(created['change_code'])
    assert submitted['status'] == 'approved'
    executed = svc.execute_change(
        created['change_code'], execution_payload={'manifest': manifest})
    assert executed['status'] == 'applied', executed['targets']
    target = executed['targets'][0]
    assert target['status'] == 'applied', target
    assert target['package_deployment_id']
    assert target['installation_id']
    assert target['result_ref'].startswith('package_deployment:')
    assert _count(db, 'extension_package_installations',
                  'package_code = ?', ('acme.industry.adapter',)) == 1
    # 缺少执行清单 fail-closed，目标 failed 且不写业务行
    payload2 = _payload(
        title='adapter missing manifest', package_code='acme.industry.adapter',
        package_version='1.0.1', env='staging',
        targets=[{'tenant_id': 101, 'env': 'staging'}])
    created2 = svc.create_change(payload2)
    svc.submit_change(created2['change_code'])
    failed = svc.execute_change(
        created2['change_code'], execution_payload={'artifact_ref': 1})
    assert failed['status'] == 'failed'
    assert failed['targets'][0]['status'] == 'failed'
    assert failed['targets'][0]['error_code'] == cc.CHANGE_INVALID


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
