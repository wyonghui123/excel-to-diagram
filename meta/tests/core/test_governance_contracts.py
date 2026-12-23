# -*- coding: utf-8 -*-
"""治理控制面纯契约测试（Phase 0 / PR-0.1）。

覆盖：Change/Approval/Rollout/Registry/Policy/Agent 状态机与词表、
内置策略正负向、审计白名单拒敏感/payload 键、semver 依赖解析、自治级别拒绝。
"""
from __future__ import annotations

import pytest

from meta.core import agent_governance_contract as agent
from meta.core import approval_policy_contract as approval
from meta.core import change_control_contract as change
from meta.core import fleet_rollout_contract as rollout
from meta.core import package_registry_contract as registry
from meta.core import policy_decision_contract as policy
from meta.core import release_train_contract as rt
from tools.lib import release_gate

pytestmark = pytest.mark.unit

SHA = 'a' * 64


# ------------------------------- Change ---------------------------------
def test_change_status_machine_positive_and_negative():
    assert change.validate_transition('draft', 'submitted') is True
    assert change.validate_transition('submitted', 'approved') is True
    assert change.validate_transition('applying', 'partially_applied') is True
    assert change.is_terminal('applied') is True
    assert change.is_terminal('applying') is False
    with pytest.raises(change.ChangeControlError) as exc_info:
        change.validate_transition('draft', 'applied')
    assert exc_info.value.code == change.CHANGE_INVALID_TRANSITION
    with pytest.raises(change.ChangeControlError) as exc_info:
        change.validate_transition('applied', 'submitted')
    assert exc_info.value.code == change.CHANGE_INVALID_TRANSITION
    with pytest.raises(change.ChangeControlError) as exc_info:
        change.validate_transition('unknown', 'submitted')
    assert exc_info.value.code == change.CHANGE_INVALID


def test_change_error_codes_are_unique_and_prefixed():
    codes = change.CHANGE_ERROR_CODES
    assert len(codes) == len(set(codes))
    assert all(code.startswith('CHANGE_') for code in codes)


def test_change_payload_positive_and_whitelist_rejections():
    normalized = change.validate_change_payload({
        'change_type': 'extension_package',
        'title': '升级行业包',
        'tenant_id': 1,
        'env': 'production',
        'requested_by': 'user:1001',
        'requested_by_type': 'user',
        'package_code': 'acme.industry.erp',
        'package_version': '1.2.0',
        'artifact_sha256': SHA,
        'plan_hash': SHA,
        'plan_summary': {
            'components': [{
                'kind': 'rule_model', 'rows': 3, 'insert': 2, 'update': 1,
                'skip': 0, 'preserve': 0, 'manual_merge': 0, 'revert': 0,
            }],
            'totals': {'rows': 3},
        },
        'targets': [
            {'tenant_id': 1, 'env': 'production', 'ring_code': 'canary'},
        ],
    })
    assert normalized['change_type'] == 'extension_package'
    assert normalized['risk_level'] == 'low'
    assert normalized['targets'][0]['ring_code'] == 'canary'

    with pytest.raises(change.ChangeControlError) as exc_info:
        change.validate_change_payload({
            'change_type': 'seed', 'title': 'x', 'tenant_id': 0,
            'env': 'staging', 'requested_by': 'u', 'payload': {'rows': []},
        })
    assert exc_info.value.code == change.CHANGE_INVALID
    with pytest.raises(change.ChangeControlError):
        change.validate_change_payload({
            'change_type': 'seed', 'title': 'x', 'tenant_id': 0,
            'env': 'staging', 'requested_by': 'u', 'password': 'p',
        })
    with pytest.raises(change.ChangeControlError):
        change.validate_change_payload({
            'change_type': 'seed', 'title': 'x', 'tenant_id': 0,
            'env': 'staging', 'requested_by': 'u',
            'plan_summary': {'components': [{'kind': 'x', 'content': 'raw'}]},
        })
    with pytest.raises(change.ChangeControlError):
        change.validate_change_payload({
            'change_type': 'ghost_type', 'title': 'x', 'tenant_id': 0,
            'env': 'staging', 'requested_by': 'u',
        })


def test_new_change_code_format():
    code = change.new_change_code(
        'production', now='2026-12-20', rand='a1b2c3')
    assert code == 'CR-production-20261220-a1b2c3'
    with pytest.raises(change.ChangeControlError):
        change.new_change_code('bad env!', now='2026-12-20')


# ------------------------------- Approval -------------------------------
def test_approval_action_must_be_release_gate_owner_key():
    for action in release_gate.APPROVAL_ENV_VARS:
        assert approval.validate_action(action) == action
    assert set(approval.valid_actions()) == set(
        release_gate.APPROVAL_ENV_VARS)
    with pytest.raises(approval.ApprovalPolicyError) as exc_info:
        approval.validate_action('not-an-action')
    assert exc_info.value.code == approval.APPROVAL_INVALID


def test_approval_quorum_risk_and_env():
    low = approval.required_quorum('low', 'staging')
    assert low['quorum_rule'] == 'any_of'
    assert low['required_approvals'] == 1
    high = approval.required_quorum('high', 'production')
    assert high['quorum_rule'] == 'all_of'
    assert high['required_approvals'] == 2
    assert approval.quorum_met('all_of', 2, 1, 0) is False
    assert approval.quorum_met('all_of', 2, 2, 0) is True
    assert approval.quorum_met('any_of', 1, 1, 1) is False
    assert approval.quorum_met('percent', 0, 2, 0, required_percent=50,
                               total_approvers=4) is True
    with pytest.raises(approval.ApprovalPolicyError):
        approval.validate_quorum('any_of', 2)


def test_approval_separation_of_duties_and_agent_forbidden():
    assert approval.validate_decision(
        'approve', approver_id='u2', requested_by='u1') == 'approve'
    with pytest.raises(approval.ApprovalPolicyError) as exc_info:
        approval.validate_decision(
            'approve', approver_id='u1', requested_by='u1')
    assert exc_info.value.code == approval.APPROVAL_SELF_NOT_ALLOWED
    with pytest.raises(approval.ApprovalPolicyError) as exc_info:
        approval.validate_decision(
            'approve', approver_id='agent-01', requested_by='u1',
            principal_type='agent')
    assert exc_info.value.code == approval.APPROVAL_AGENT_NOT_ALLOWED


def test_approval_expiry_helpers():
    expires = approval.expires_at_for(
        {'ttl_hours': 24}, now='2026-12-20T00:00:00Z')
    assert expires == '2026-12-21T00:00:00+00:00'
    assert approval.is_expired(
        expires, now='2026-12-20T23:59:59Z') is False
    assert approval.is_expired(
        expires, now='2026-12-21T00:00:00Z') is True
    assert approval.expires_at_for(
        {'risk_level': 'critical'}, now='2026-12-20T00:00:00Z'
    ) == '2026-12-21T00:00:00+00:00'


# ------------------------------- Policy ---------------------------------
def test_policy_vocab_and_production_requires_approval():
    assert policy.EFFECTS == (
        'allow', 'deny', 'require_approval', 'allow_with_conditions')
    assert policy.ENGINES == ('builtin', 'opa', 'cedar')
    decision = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'apply.extension_package',
        {'type': 'artifact', 'artifact_status': 'verified'},
        env='production', risk_level='medium')
    assert decision['effect'] == 'require_approval'
    assert policy.POLICY_PRODUCTION_APPROVAL_REQUIRED in decision['reason_codes']
    assert decision['engine'] == 'builtin'
    assert decision['policy_set_version'] == policy.BUILTIN_POLICY_SET_VERSION


def test_policy_high_risk_and_cross_tenant_force_approval():
    high = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'rollback',
        {'type': 'change_request'}, env='staging', risk_level='high')
    assert high['effect'] == 'require_approval'
    assert high['obligations']['required_approvals'] == 2
    batch = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'apply.config_package',
        {'type': 'change_request'}, env='staging', risk_level='low',
        target_count=policy.CROSS_TENANT_BATCH_THRESHOLD + 1)
    assert batch['effect'] == 'require_approval'
    assert policy.POLICY_CROSS_TENANT_BATCH in batch['reason_codes']
    dev = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'apply.config_package',
        {'type': 'change_request'}, env='dev', risk_level='low')
    assert dev['effect'] == 'allow'


def test_policy_artifact_must_be_verified_and_subject_active():
    uploaded = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'apply.extension_package',
        {'type': 'artifact', 'artifact_status': 'uploaded'},
        env='staging', risk_level='low')
    assert uploaded['effect'] == 'deny'
    assert policy.POLICY_ARTIFACT_NOT_VERIFIED in uploaded['reason_codes']
    revoked = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'apply.extension_package',
        {'type': 'artifact', 'artifact_status': 'revoked'},
        env='staging', risk_level='low')
    assert revoked['effect'] == 'deny'
    revoked_subject = policy.evaluate_builtin(
        {'type': 'agent', 'id': 'agent-01', 'status': 'revoked'},
        'read.plan', {'type': 'change_request'}, env='dev')
    assert revoked_subject['effect'] == 'deny'
    assert policy.POLICY_SUBJECT_REVOKED in revoked_subject['reason_codes']


def test_policy_agent_autonomy_and_never_approve():
    read_only_write = policy.evaluate_builtin(
        {'type': 'agent', 'id': 'a1', 'autonomy_level': 'read_only'},
        'apply.config_package', {'type': 'change_request'}, env='staging')
    assert read_only_write['effect'] == 'deny'
    assert policy.POLICY_AGENT_AUTONOMY_EXCEEDED in \
        read_only_write['reason_codes']
    suggest = policy.evaluate_builtin(
        {'type': 'agent', 'id': 'a1', 'autonomy_level': 'suggest'},
        'apply.config_package', {'type': 'change_request'}, env='staging')
    assert suggest['effect'] == 'require_approval'
    approve = policy.evaluate_builtin(
        {'type': 'agent', 'id': 'a1', 'autonomy_level': 'execute_bounded'},
        'approve', {'type': 'approval_request'}, env='staging')
    assert approve['effect'] == 'deny'
    assert policy.POLICY_AGENT_APPROVAL_FORBIDDEN in approve['reason_codes']
    bounded = policy.evaluate_builtin(
        {'type': 'agent', 'id': 'a1', 'autonomy_level': 'execute_bounded'},
        'apply.config_package', {'type': 'change_request'},
        env='staging', risk_level='low')
    assert bounded['effect'] == 'allow_with_conditions'
    bounded_prod = policy.evaluate_builtin(
        {'type': 'agent', 'id': 'a1', 'autonomy_level': 'execute_bounded'},
        'apply.config_package', {'type': 'change_request'},
        env='production', risk_level='low')
    assert bounded_prod['effect'] == 'require_approval'


def test_policy_fail_closed_and_summary_validation():
    denied = policy.evaluate_builtin(
        None, 'apply', None, env=None, risk_level='bogus')
    assert denied['effect'] == 'deny'
    assert denied['reason_codes'] == (policy.POLICY_INPUT_INVALID,)
    unavailable = policy.engine_unavailable_decision()
    assert unavailable['effect'] == 'deny'
    assert unavailable['reason_codes'] == (policy.POLICY_ENGINE_UNAVAILABLE,)
    normalized = policy.validate_summary_json(
        '["POLICY_ALLOWED"]')
    assert normalized['reason_codes'] == ('POLICY_ALLOWED',)
    with pytest.raises(policy.PolicyDecisionError) as exc_info:
        policy.validate_summary_json(['UNKNOWN_CODE'])
    assert exc_info.value.code == policy.POLICY_INVALID_SUMMARY
    with pytest.raises(policy.PolicyDecisionError):
        policy.validate_summary_json({'reason_codes': ['POLICY_ALLOWED'],
                                      'secret': 'x'})
    assert policy.validate_input_hash(SHA) == SHA


# ------------------------------- Rollout --------------------------------
def test_rollout_transitions_and_ring_validation():
    assert rollout.validate_transition('draft', 'running') is True
    assert rollout.validate_transition('running', 'paused') is True
    assert rollout.validate_transition('paused', 'running') is True
    with pytest.raises(rollout.FleetRolloutError) as exc_info:
        rollout.validate_transition('completed', 'running')
    assert exc_info.value.code == rollout.ROLLOUT_INVALID_TRANSITION
    assert rollout.validate_step_transition('pending', 'running') is True
    assert rollout.validate_step_transition('failed', 'running') is True
    with pytest.raises(rollout.FleetRolloutError):
        rollout.validate_step_transition('succeeded', 'running')
    assert rollout.ring_complete(['succeeded', 'skipped']) is True
    assert rollout.ring_complete(['succeeded', 'running']) is False

    result = rollout.validate_rings(
        ['canary', 'general'],
        [
            {'tenant_id': 10, 'env': 'production', 'ring_code': 'canary'},
            {'tenant_id': 20, 'env': 'production', 'ring_code': 'general'},
        ])
    assert result['rings'] == ('canary', 'general')
    assert len(result['ring_targets']['canary']) == 1

    with pytest.raises(rollout.FleetRolloutError) as exc_info:
        rollout.validate_rings(
            ['canary', 'general'],
            [{'tenant_id': 10, 'env': 'production', 'ring_code': 'canary'}])
    assert exc_info.value.code == rollout.ROLLOUT_RING_INCOMPLETE
    with pytest.raises(rollout.FleetRolloutError):
        rollout.validate_rings(
            ['canary'],
            [
                {'tenant_id': 10, 'env': 'production', 'ring_code': 'canary'},
                {'tenant_id': 10, 'env': 'production', 'ring_code': 'canary'},
            ])
    with pytest.raises(rollout.FleetRolloutError):
        rollout.validate_rings(
            ['canary'],
            [{'tenant_id': 10, 'env': 'production',
              'ring_code': 'undeclared'}])


# ------------------------------- Registry -------------------------------
def test_registry_semver_constraint_subset():
    assert registry.satisfies('1.2.3', '1.2.3') is True
    assert registry.satisfies('1.2.3', '^1.2.0') is True
    assert registry.satisfies('2.0.0', '^1.2.0') is False
    assert registry.satisfies('1.2.5', '~1.2.0') is True
    assert registry.satisfies('1.3.0', '~1.2.0') is False
    assert registry.satisfies('1.5.0', '>=1.0.0 <2.0.0') is True
    assert registry.satisfies('2.0.0', '>=1.0.0 <2.0.0') is False
    assert registry.satisfies('9.9.9', '*') is True
    with pytest.raises(registry.PackageRegistryError) as exc_info:
        registry.parse_constraint('>=1.0.0 || <0.5.0')
    assert exc_info.value.code == registry.REGISTRY_CONSTRAINT_INVALID
    with pytest.raises(registry.PackageRegistryError):
        registry.parse_constraint('__import__("os")')


def test_registry_resolve_dependencies_positive_negative_and_cycle():
    manifest = {
        'publisher': 'acme', 'namespace': 'platform',
        'package_code': 'erp-suite',
        'dependencies': [
            {'package_code': 'core', 'version_range': '^1.0.0'},
            {'package_code': 'audit', 'version_range': '>=1.0.0 <2.0.0'},
            {'package_code': 'optional-addon', 'version_range': '^9.0.0',
             'optional': True},
        ],
    }
    available = [
        {'publisher': 'acme', 'namespace': 'platform',
         'package_code': 'core', 'package_version': '1.0.0',
         'package_sha256': SHA, 'status': 'published', 'dependencies': []},
        {'publisher': 'acme', 'namespace': 'platform',
         'package_code': 'core', 'package_version': '1.4.0',
         'package_sha256': SHA, 'status': 'published', 'dependencies': []},
        {'publisher': 'acme', 'namespace': 'platform',
         'package_code': 'core', 'package_version': '2.0.0',
         'package_sha256': SHA, 'status': 'published', 'dependencies': []},
        {'publisher': 'acme', 'namespace': 'platform',
         'package_code': 'audit', 'package_version': '1.5.0',
         'package_sha256': SHA, 'status': 'published',
         'dependencies': [
             {'package_code': 'core', 'version_range': '^1.0.0'}]},
    ]
    result = registry.resolve_dependencies(manifest, available)
    versions = {item['package_code']: item['package_version']
                for item in result['resolved']}
    assert versions == {'core': '1.4.0', 'audit': '1.5.0'}
    assert result['install_order'] == ('core', 'audit')
    assert result['skipped_optional'][0]['package_code'] == 'optional-addon'

    with pytest.raises(registry.PackageRegistryError) as exc_info:
        registry.resolve_dependencies(
            {'publisher': 'acme', 'namespace': 'platform',
             'package_code': 'root',
             'dependencies': [
                 {'package_code': 'missing', 'version_range': '^1.0.0'}]},
            available)
    assert exc_info.value.code == registry.REGISTRY_DEPENDENCY_UNRESOLVED

    cycle_available = [
        {'publisher': 'acme', 'namespace': 'platform',
         'package_code': 'a', 'package_version': '1.0.0',
         'status': 'published', 'dependencies': [
             {'package_code': 'b', 'version_range': '^1.0.0'}]},
        {'publisher': 'acme', 'namespace': 'platform',
         'package_code': 'b', 'package_version': '1.0.0',
         'status': 'published', 'dependencies': [
             {'package_code': 'a', 'version_range': '^1.0.0'}]},
    ]
    with pytest.raises(registry.PackageRegistryError) as exc_info:
        registry.resolve_dependencies(
            {'publisher': 'acme', 'namespace': 'platform',
             'package_code': 'root',
             'dependencies': [
                 {'package_code': 'a', 'version_range': '^1.0.0'}]},
            cycle_available)
    assert exc_info.value.code == registry.REGISTRY_DEPENDENCY_UNRESOLVED

    with pytest.raises(registry.PackageRegistryError):
        registry.resolve_dependencies(
            {'publisher': 'acme', 'namespace': 'platform',
             'package_code': 'root',
             'dependencies': [
                 {'package_code': 'root', 'version_range': '*'}]},
            available)


def test_registry_artifact_metadata_and_signature_policy():
    normalized = registry.validate_artifact_metadata({
        'publisher': 'acme', 'namespace': 'platform',
        'package_code': 'erp-suite', 'package_version': '1.2.0',
        'package_type': 'industry', 'package_sha256': SHA,
        'metadata': {
            'dependencies': [
                {'package': 'core', 'version_range': '^1.0.0'}],
            'component_kinds': ['rule_model'],
            'counts': {'components': 2},
        },
    })
    assert normalized['status'] == 'uploaded'
    assert normalized['signature_status'] == 'unsigned'
    with pytest.raises(registry.PackageRegistryError):
        registry.validate_artifact_metadata({
            'publisher': 'acme', 'namespace': 'platform',
            'package_code': 'erp-suite', 'package_version': '1.2.0',
            'package_sha256': SHA, 'payload': 'raw-bytes',
        })
    with pytest.raises(registry.PackageRegistryError):
        registry.validate_artifact_metadata({
            'publisher': 'acme', 'namespace': 'platform',
            'package_code': 'erp-suite', 'package_version': '1.2.0',
            'package_sha256': SHA,
            'metadata': {'content': 'row-data'},
        })
    prod = registry.validate_signature_policy(env='production')
    assert prod['mode'] == 'enforce'
    assert prod['require_signature'] is True
    staging = registry.validate_signature_policy(
        {'staging': 'warn'}, env='staging')
    assert staging['allow_unsigned'] is True
    with pytest.raises(registry.PackageRegistryError):
        registry.validate_signature_policy({'production': 'lax'})


# ------------------------------- Agent ----------------------------------
def test_agent_autonomy_levels_and_forbidden_actions():
    assert agent.effective_autonomy('suggest', 'execute_bounded') == 'suggest'
    assert agent.effective_autonomy('execute_bounded', 'read_only') == \
        'read_only'
    assert agent.autonomy_allows('read_only', 'read.plan') is True
    assert agent.autonomy_allows('read_only', 'apply') is False
    assert agent.autonomy_allows('suggest', 'draft.change') is True
    assert agent.autonomy_allows('suggest', 'draft') is True
    assert agent.autonomy_allows('execute_with_approval', 'apply') is True
    assert agent.autonomy_allows('execute_bounded', 'approve') is False
    assert agent.autonomy_allows('execute_bounded', 'merge') is False
    assert agent.autonomy_allows('execute_bounded', 'unknown.action') is False


def test_agent_scope_budget_and_evidence_validation():
    scope = agent.validate_scope({
        'tenants': [1, 2], 'envs': ['staging'], 'tools': ['plan'],
        'repos': ['main'], 'max_budget_usd': 10,
    })
    assert scope['tenants'] == (1, 2)
    assert agent.scope_allows(scope, tenant_id=1, env='staging', tool='plan')
    assert agent.scope_allows(scope, tenant_id=3, env='staging') is False
    assert agent.scope_allows({}, tenant_id=1) is False
    assert agent.budget_exceeded(scope, 10.0) is False
    assert agent.budget_exceeded(scope, 10.5) is True
    with pytest.raises(agent.AgentGovernanceError):
        agent.validate_scope({'tenants': [1], 'password': 'x'})

    evidence = agent.validate_tool_call_evidence({
        'tool_name': 'package.plan', 'args_hash': SHA,
        'decision_effect': 'allow', 'status': 'succeeded',
        'duration_ms': 12, 'cost_usd': 0.01, 'policy_decision_id': 7,
    })
    assert evidence['tool_name'] == 'package.plan'
    with pytest.raises(agent.AgentGovernanceError):
        agent.validate_tool_call_evidence({
            'tool_name': 'shell', 'args_hash': SHA,
            'decision_effect': 'allow', 'status': 'allowed',
            'args': {'cmd': 'rm -rf /'},
        })
    with pytest.raises(agent.AgentGovernanceError):
        agent.validate_tool_call_evidence({
            'tool_name': 'shell', 'args_hash': 'short',
            'decision_effect': 'allow', 'status': 'allowed',
        })


def test_agent_run_state_machine_and_vocab():
    assert agent.validate_transition('planned', 'running') is True
    assert agent.validate_transition('running', 'awaiting_approval') is True
    assert agent.validate_transition('awaiting_approval', 'running') is True
    with pytest.raises(agent.AgentGovernanceError):
        agent.validate_transition('succeeded', 'running')
    assert len(agent.AGENT_ERROR_CODES) == len(set(agent.AGENT_ERROR_CODES))
    assert all(code.startswith('AGENT_') for code in agent.AGENT_ERROR_CODES)
    assert agent.AGENT_CREDENTIAL_EXPIRED in agent.AGENT_ERROR_CODES
    assert agent.AGENT_DELEGATION_DENIED in agent.AGENT_ERROR_CODES


def test_agent_credential_and_delegation_contract():
    parent_scope = {
        'tenants': [1], 'envs': ['staging'], 'tools': ['apply'],
        'repos': ['main'], 'max_budget_usd': 10,
    }
    link = {
        'parent_principal_id': 'svc-root',
        'child_principal_id': 'agent-01',
        'granted_by': 'alice',
        'granted_by_type': 'user',
        'scope': parent_scope,
        'autonomy_level': 'execute_with_approval',
        'expires_at': '2026-12-21T12:00:00Z',
    }
    claims = {
        'principal_id': 'agent-01',
        'principal_type': 'agent',
        'credential_id': 'cred-1',
        'run_id': 'run-1',
        'tenant_id': 1,
        'env': 'staging',
        'scope': {
            'tenants': [1], 'envs': ['staging'], 'tools': ['apply'],
            'max_budget_usd': 5,
        },
        'autonomy_level': 'execute_with_approval',
        'issued_at': '2026-12-21T10:00:00Z',
        'expires_at': '2026-12-21T11:00:00Z',
        'issuer': 'auth-service',
        'delegation_chain': [link],
    }
    normalized = agent.validate_credential_claims(
        claims, now='2026-12-21T10:30:00Z')
    assert normalized['principal_id'] == 'agent-01'
    assert normalized['credential_id'] == 'cred-1'
    assert len(normalized['delegation_chain']) == 1
    assert agent.scope_is_subset(
        claims['scope'], parent_scope) is True
    assert agent.scope_is_subset(
        {'tenants': [2], 'envs': ['staging']}, parent_scope) is False

    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_credential_claims(
            claims, now='2026-12-21T11:30:00Z')
    assert exc_info.value.code == agent.AGENT_CREDENTIAL_EXPIRED

    long_ttl = dict(claims, expires_at='2026-12-21T12:00:00Z')
    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_credential_claims(
            long_ttl, now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_CREDENTIAL_INVALID

    out_of_scope = dict(
        claims, scope={'tenants': [2], 'envs': ['staging'],
                       'tools': ['apply'], 'max_budget_usd': 5},
        delegation_chain=[])
    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_credential_claims(
            out_of_scope, now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_SCOPE_DENIED

    agent_grant = dict(link, granted_by='agent-02', granted_by_type='agent')
    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_credential_claims(
            dict(claims, delegation_chain=[agent_grant]),
            now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_DELEGATION_DENIED

    escalate_scope = dict(link, scope=dict(
        parent_scope, tenants=[1, 2]))
    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_delegation_chain(
            [escalate_scope], parent_scope=parent_scope,
            parent_autonomy='execute_with_approval',
            now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_SCOPE_DENIED

    escalate_autonomy = dict(link, autonomy_level='execute_bounded')
    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_delegation_chain(
            [escalate_autonomy], parent_scope=parent_scope,
            parent_autonomy='execute_with_approval',
            now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_DELEGATION_DENIED

    tail_mismatch = dict(link, child_principal_id='agent-99')
    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_credential_claims(
            dict(claims, delegation_chain=[tail_mismatch]),
            now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_DELEGATION_DENIED

    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_credential_claims(
            dict(claims, access_token='raw'), now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_CREDENTIAL_INVALID

    with pytest.raises(agent.AgentGovernanceError) as exc_info:
        agent.validate_delegation_chain(
            [link, link, link, link],
            now='2026-12-21T10:30:00Z')
    assert exc_info.value.code == agent.AGENT_DELEGATION_DENIED


def test_policy_machine_readable_fields():
    decision = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'apply.extension_package',
        {'type': 'artifact', 'artifact_status': 'verified'},
        env='production', risk_level='medium',
        config_version='cfg-2026.12.21')
    assert decision['policy_version'] == decision['policy_set_version']
    assert decision['config_version'] == 'cfg-2026.12.21'
    assert 'obtain_approval' in decision['next_actions']
    allowed = policy.evaluate_builtin(
        {'type': 'user', 'id': 'u1'}, 'read.plan',
        {'type': 'change_request'}, env='dev')
    assert allowed['effect'] == 'allow'
    assert allowed['next_actions'] == ()
    assert allowed['config_version'] == policy.DEFAULT_CONFIG_VERSION
    summary = policy.validate_summary_json({
        'reason_codes': ['POLICY_ALLOWED'],
        'next_actions': ['comply_with_obligations'],
        'config_version': 'cfg-1',
        'policy_version': 'pv-1',
    })
    assert summary['next_actions'] == ('comply_with_obligations',)
    assert summary['config_version'] == 'cfg-1'
    assert summary['policy_version'] == 'pv-1'
    with pytest.raises(policy.PolicyDecisionError) as exc_info:
        policy.validate_summary_json({
            'reason_codes': ['POLICY_ALLOWED'],
            'next_actions': ['do_magic'],
        })
    assert exc_info.value.code == policy.POLICY_INVALID_SUMMARY


# ------------------------------- Flags ----------------------------------
def test_governance_feature_flags_registered_and_default_off():
    expected = {
        'ENABLE_CHANGE_CONTROL_PLANE',
        'ENABLE_FLEET_ROLLOUT',
        'ENABLE_PACKAGE_REGISTRY',
        'ENABLE_AGENT_GOVERNANCE',
    }
    assert expected.issubset(set(rt.RELEASE_FEATURE_FLAGS))
    for name in expected:
        assert rt.RELEASE_FEATURE_FLAGS[name]['default'] is False
        assert rt.validate_feature_flag(name)['state'] == 'off'
        assert rt.validate_feature_flag(name, 'on')['state'] == 'on'

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
