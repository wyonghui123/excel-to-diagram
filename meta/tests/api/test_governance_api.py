# -*- coding: utf-8 -*-
"""PR-1.1 /api/v2/governance API 正负向测试（TG-1.1）。

覆盖：flag 关闭 404、权限拒绝 403、参数/幂等键透传、错误码→HTTP 映射、
响应封装；业务规则（自批/重复票/quorum 等）由服务层测试覆盖。
"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api import governance_api as api
from meta.core import approval_policy_contract as approval_policy
from meta.core import change_control_contract as change_contract
from meta.core import policy_decision_contract as policy
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.change_control_contract import ChangeControlError
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services import auth_middleware as auth_mw

pytestmark = pytest.mark.unit

AUTH = {'Authorization': 'Bearer test-token',
        'Content-Type': 'application/json'}


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


def _fake_token_service(permissions):
    class _FakeTokenService:
        @staticmethod
        def verify_token(token):
            return {
                'user_id': '1',
                'username': 'admin',
                'token_version': 0,
                'permissions': list(permissions),
            }
    return _FakeTokenService()


class _FakeChangeService:
    def __init__(self):
        self.calls = []
        self.error = None

    def _record(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if self.error is not None:
            raise self.error

    def plan_change(self, payload):
        self._record('plan_change', payload)
        return {'plan_hash': 'a' * 64, 'risk_level': 'medium',
                'policy_preview': {'effect': 'require_approval'}}

    def create_change(self, payload, **kwargs):
        self._record('create_change', payload, **kwargs)
        return {'change_code': 'CR-production-20261220-abc123',
                'status': 'draft'}

    def list_changes(self, **kwargs):
        self._record('list_changes', **kwargs)
        return [{'change_code': 'CR-1', 'status': 'draft'}]

    def get_change(self, code, **kwargs):
        self._record('get_change', code, **kwargs)
        return {'change_code': code, 'status': 'draft'}

    def submit_change(self, code, **kwargs):
        self._record('submit_change', code, **kwargs)
        return {'change_code': code, 'status': 'submitted'}

    def execute_change(self, code, **kwargs):
        self._record('execute_change', code, **kwargs)
        return {'change_code': code, 'status': 'executed'}

    def cancel_change(self, code, **kwargs):
        self._record('cancel_change', code, **kwargs)
        return {'change_code': code, 'status': 'cancelled'}

    def rollback_change(self, code, **kwargs):
        self._record('rollback_change', code, **kwargs)
        return {'change_code': code, 'status': 'rolled_back'}


class _FakeApprovalService:
    def __init__(self):
        self.calls = []
        self.error = None

    def list_requests(self, **kwargs):
        self.calls.append(('list_requests', (), kwargs))
        if self.error is not None:
            raise self.error
        return [{'id': 7, 'status': 'pending'}]

    def get_request(self, approval_id, **kwargs):
        self.calls.append(('get_request', (approval_id,), kwargs))
        if self.error is not None:
            raise self.error
        return {'id': approval_id, 'status': 'pending'}

    def decide(self, approval_id, **kwargs):
        self.calls.append(('decide', (approval_id,), kwargs))
        if self.error is not None:
            raise self.error
        return {'approval_request_id': approval_id,
                'approval_status': 'approved'}


class _FakeRolloutService:
    def __init__(self):
        self.calls = []
        self.error = None

    def _record(self, action, plan_id, **kwargs):
        self.calls.append((action, plan_id, kwargs))
        if self.error is not None:
            raise self.error
        return {'id': plan_id, 'status': action}

    def start(self, plan_id, **kwargs):
        return self._record('start', plan_id, **kwargs)

    def pause(self, plan_id, **kwargs):
        return self._record('pause', plan_id, **kwargs)

    def resume(self, plan_id, **kwargs):
        return self._record('resume', plan_id, **kwargs)

    def cancel(self, plan_id, **kwargs):
        return self._record('cancel', plan_id, **kwargs)

    def rollback(self, plan_id, **kwargs):
        return self._record('rollback', plan_id, **kwargs)


@pytest.fixture()
def services(monkeypatch):
    change = _FakeChangeService()
    approval = _FakeApprovalService()
    rollout = _FakeRolloutService()
    monkeypatch.setattr(api, 'ChangeControlService', lambda: change)
    monkeypatch.setattr(api, 'ApprovalService', lambda: approval)
    monkeypatch.setattr(api, 'FleetRolloutService', lambda: rollout)
    monkeypatch.setattr(api, '_control_plane_enabled', lambda: True)
    monkeypatch.setattr(api, '_feature_enabled', lambda flag_name=None: True)
    return change, approval, rollout


def _client(monkeypatch, permissions=('*',)):
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(
        auth_mw, 'TokenService', _fake_token_service(permissions))
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(api.governance_bp)
    return app.test_client()


def test_flag_off_returns_404_for_all_paths(monkeypatch, services):
    monkeypatch.setattr(api, '_control_plane_enabled', lambda: False)
    monkeypatch.setattr(api, '_feature_enabled', lambda flag_name=None: False)
    client = _client(monkeypatch)
    for method, path in (
            ('post', '/api/v2/governance/changes/plan'),
            ('post', '/api/v2/governance/changes'),
            ('get', '/api/v2/governance/changes'),
            ('post', '/api/v2/governance/approvals/7/decisions'),
            ('post', '/api/v2/governance/rollouts/7/start'),
            ('post', '/api/v2/governance/registry/artifacts'),
            ('post', '/api/v2/governance/agents'),
            ('post', '/api/v2/governance/agents/a1/runs')):
        resp = getattr(client, method)(path, headers=AUTH, json={})
        assert resp.status_code == 404
        assert resp.get_json()['code'] == 'not_found'


def test_execute_rings_requires_fleet_rollout_flag(monkeypatch, services):
    monkeypatch.setattr(
        api, '_feature_enabled',
        lambda flag_name=None: flag_name != 'ENABLE_FLEET_ROLLOUT')
    client = _client(monkeypatch)
    resp = client.post(
        '/api/v2/governance/changes/CR-1/execute', headers=AUTH,
        json={'rings': [{'tenant_id': 101, 'env': 'staging'}]})
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'not_found'


def test_permission_denied_returns_403(monkeypatch, services):
    client = _client(monkeypatch, permissions=('rule_center:read',))
    resp = client.post(
        '/api/v2/governance/changes', headers=AUTH,
        json={'change_type': 'flag'})
    assert resp.status_code == 403
    body = resp.get_json()
    assert body['code'] == 'forbidden'
    assert body['details']['required_permission'] == 'rule_center:write'

    approval_resp = client.post(
        '/api/v2/governance/approvals/7/decisions', headers=AUTH,
        json={'decision': 'approve'})
    assert approval_resp.status_code == 403
    assert approval_resp.get_json()['details']['required_permission'] == (
        'governance:approve')
    assert services[0].calls == []
    assert services[1].calls == []
    assert services[2].calls == []


def test_plan_and_create_forward_actor_and_idempotency(monkeypatch, services):
    client = _client(monkeypatch)
    change, _, _ = services

    plan = client.post(
        '/api/v2/governance/changes/plan', headers=AUTH,
        json={'change_type': 'flag', 'payload': {'flag': 'X'}})
    assert plan.status_code == 200
    assert plan.get_json()['success'] is True
    assert plan.get_json()['data']['plan_hash'] == 'a' * 64

    created = client.post(
        '/api/v2/governance/changes',
        headers={**AUTH, 'Idempotency-Key': 'k-1'},
        json={'change_type': 'flag'})
    assert created.status_code == 200
    assert created.get_json()['data']['change_code'].startswith('CR-')
    _, args, kwargs = change.calls[-1]
    assert change.calls[-1][0] == 'create_change'
    assert args[0] == {'change_type': 'flag'}
    assert kwargs['idempotency_key'] == 'k-1'
    assert kwargs['actor']['id'] == '1'
    assert kwargs['actor']['type'] == 'user'
    assert kwargs['actor']['roles'] == ['*']


def test_tenant_filter_and_detail_queries(monkeypatch, services):
    client = _client(monkeypatch)
    change, approval, _ = services

    listed = client.get(
        '/api/v2/governance/changes?tenant_id=101&env=prod', headers=AUTH)
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1
    _, _, kwargs = change.calls[-1]
    assert kwargs['tenant_id'] == 101
    assert kwargs['env'] == 'prod'

    detail = client.get(
        '/api/v2/governance/changes/CR-1?tenant_id=101', headers=AUTH)
    assert detail.status_code == 200
    assert detail.get_json()['data']['change_code'] == 'CR-1'
    assert change.calls[-1][2]['tenant_id'] == 101

    approvals = client.get(
        '/api/v2/governance/approvals?status=pending', headers=AUTH)
    assert approvals.status_code == 200
    assert approval.calls[-1][2]['status'] == 'pending'

    bad = client.get(
        '/api/v2/governance/changes?tenant_id=abc', headers=AUTH)
    assert bad.status_code == 400
    assert bad.get_json()['code'] == change_contract.CHANGE_INVALID


def test_error_code_to_http_status_mapping(monkeypatch, services):
    client = _client(monkeypatch)
    change, approval, _ = services

    cases = (
        (change, ChangeControlError(
            change_contract.CHANGE_INVALID_TRANSITION, 'bad transition'), 409),
        (change, ChangeControlError(
            change_contract.CHANGE_CONCURRENT_APPLY, 'busy'), 409),
        (change, ChangeControlError(
            change_contract.CHANGE_REQUIRED, 'approval required'), 403),
        (change, PolicyDecisionError(
            policy.POLICY_ENGINE_UNAVAILABLE, 'engine down'), 503),
        (approval, ApprovalPolicyError(
            approval_policy.APPROVAL_SELF_NOT_ALLOWED, 'self'), 403),
    )
    for svc, exc, expected_status in cases:
        svc.error = exc
        if svc is change:
            resp = client.post(
                '/api/v2/governance/changes/CR-1/execute', headers=AUTH,
                json={})
        else:
            resp = client.post(
                '/api/v2/governance/approvals/7/decisions', headers=AUTH,
                json={'decision': 'approve'})
        assert resp.status_code == expected_status
        body = resp.get_json()
        assert body['success'] is False
        assert body['code'] == exc.code
        assert body['error_code'] == exc.code
        svc.error = None


def test_approval_decision_requires_governance_approve(monkeypatch, services):
    client = _client(monkeypatch, permissions=('governance:approve',))
    _, approval, _ = services

    resp = client.post(
        '/api/v2/governance/approvals/7/decisions', headers=AUTH,
        json={'decision': 'approve', 'comment': 'ok'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['approval_status'] == 'approved'
    name, args, kwargs = approval.calls[-1]
    assert name == 'decide'
    assert args == (7,)
    assert kwargs['actor_id'] == '1'
    assert kwargs['decision'] == 'approve'
    assert kwargs['comment'] == 'ok'
    assert kwargs['principal_type'] == 'user'


def test_rollout_control_routes_forward_actor_and_reason(monkeypatch, services):
    from meta.core.fleet_rollout_contract import (
        FleetRolloutError, ROLLOUT_INVALID_TRANSITION)

    client = _client(monkeypatch)
    _, _, rollout = services
    for action in ('start', 'pause', 'resume', 'cancel', 'rollback'):
        body = {'reason': 'r-%s' % action} if action != 'start' else {}
        resp = client.post(
            '/api/v2/governance/rollouts/7/%s' % action,
            headers=AUTH, json=body)
        assert resp.status_code == 200
        assert resp.get_json()['data']['status'] == action
    assert [c[0] for c in rollout.calls] == [
        'start', 'pause', 'resume', 'cancel', 'rollback']
    assert rollout.calls[1][2]['reason'] == 'r-pause'
    assert rollout.calls[1][2]['actor']['id'] == '1'

    rollout.error = FleetRolloutError(
        ROLLOUT_INVALID_TRANSITION, 'bad transition')
    failed = client.post(
        '/api/v2/governance/rollouts/7/start', headers=AUTH, json={})
    assert failed.status_code == 409
    assert failed.get_json()['code'] == ROLLOUT_INVALID_TRANSITION


def test_registry_lifecycle_dependency_and_where_used_routes(monkeypatch, services):
    class _FakeRegistry:
        def __init__(self):
            self.calls = []
            self.artifact = {'id': 5, 'status': 'published', 'package_code': 'pkg'}

        def get_artifact(self, artifact_id):
            return dict(self.artifact, id=artifact_id)

        def promote_artifact(self, artifact_id, next_status, **kwargs):
            self.calls.append(('promote', artifact_id, next_status, kwargs))
            return dict(self.artifact, id=artifact_id, status=next_status)

        def revoke_artifact(self, artifact_id, **kwargs):
            self.calls.append(('revoke', artifact_id, kwargs))
            return {'id': artifact_id, 'status': 'revoked',
                    'impact': {'dependents': []}, 'alert': {'event': 'x'}}

        def artifact_dependencies(self, artifact_id):
            self.calls.append(('dependencies', artifact_id, {}))
            return {'artifact_id': artifact_id, 'dependents': []}

        def upgrade_impact(self, package_code, **kwargs):
            self.calls.append(('impact', package_code, kwargs))
            return {'package_code': package_code, 'total_deployments': 1}

        def where_used(self, **kwargs):
            self.calls.append(('where_used', kwargs))
            return {'total': 1, 'groups': [], 'items': []}

    registry = _FakeRegistry()
    monkeypatch.setattr(api, 'PackageRegistryService', lambda: registry)
    client = _client(monkeypatch)

    resp = client.post(
        '/api/v2/governance/registry/artifacts/5/promote', headers=AUTH,
        json={'next_status': 'deprecated', 'reason': 'superseded'})
    assert resp.status_code == 200
    assert registry.calls[-1][2] == 'deprecated'
    assert registry.calls[-1][3]['reason'] == 'superseded'

    # 幂等：目标状态与当前一致不重复迁移
    registry.artifact['status'] = 'deprecated'
    resp = client.post(
        '/api/v2/governance/registry/artifacts/5/promote', headers=AUTH,
        json={'next_status': 'deprecated'})
    assert resp.status_code == 200
    assert resp.get_json()['data']['idempotent'] is True

    resp = client.post(
        '/api/v2/governance/registry/artifacts/5/revoke', headers=AUTH,
        json={'reason': 'CVE'})
    assert resp.status_code == 200
    assert registry.calls[-1][0] == 'revoke'
    assert registry.calls[-1][2]['reason'] == 'CVE'

    resp = client.get(
        '/api/v2/governance/registry/artifacts/5/dependencies', headers=AUTH)
    assert resp.status_code == 200
    resp = client.get(
        '/api/v2/governance/registry/artifacts/5/impact?target_version=2.0.0',
        headers=AUTH)
    assert resp.status_code == 200
    assert registry.calls[-1][2]['target_version'] == '2.0.0'
    resp = client.get(
        '/api/v2/governance/registry/where-used?package_code=pkg',
        headers=AUTH)
    assert resp.status_code == 200
    assert registry.calls[-1][0] == 'where_used'


def test_registry_and_agent_routes_forward_actor(monkeypatch, services):
    class _FakeRegistry:
        def __init__(self):
            self.calls = []

        def publish_artifact(self, payload, **kwargs):
            self.calls.append(('publish', payload, kwargs))
            return {'id': 1, 'status': 'published'}

        def verify_artifact(self, artifact_id, **kwargs):
            self.calls.append(('verify', artifact_id, kwargs))
            return {'id': artifact_id, 'signature_status': 'verified'}

        def list_artifacts(self, **kwargs):
            self.calls.append(('list', kwargs))
            return [{'id': 1}]

        def get_artifact(self, artifact_id):
            return {'id': artifact_id}

    class _FakeAgents:
        def __init__(self):
            self.calls = []

        def create_principal(self, code, **kwargs):
            self.calls.append(('create', code, kwargs))
            return {'principal_code': code, 'status': 'active'}

        def update_principal(self, code, **kwargs):
            self.calls.append(('update', code, kwargs))
            return {'principal_code': code}

        def list_principals(self, **kwargs):
            return [{'principal_code': 'a1'}]

        def start_run(self, code, **kwargs):
            self.calls.append(('run', code, kwargs))
            return {'id': 9, 'status': 'running'}

        def finish_run(self, run_id, **kwargs):
            self.calls.append(('finish', run_id, kwargs))
            return {'id': run_id, 'status': 'succeeded'}

        def record_tool_call(self, run_id, evidence, **kwargs):
            self.calls.append(('tool', run_id, evidence, kwargs))
            return {'id': 3, 'status': 'succeeded'}

        def get_run_summary(self, run_id, **kwargs):
            self.calls.append(('summary', run_id, kwargs))
            return {'run': {'id': run_id}}

    registry, agents = _FakeRegistry(), _FakeAgents()
    monkeypatch.setattr(api, 'PackageRegistryService', lambda: registry)
    monkeypatch.setattr(api, 'AgentGovernanceService', lambda: agents)
    client = _client(monkeypatch)

    resp = client.post(
        '/api/v2/governance/registry/artifacts', headers=AUTH,
        json={'publisher': 'acme', 'package_code': 'pkg'})
    assert resp.status_code == 200
    assert registry.calls[-1][2]['actor']['id'] == '1'
    verified = client.post(
        '/api/v2/governance/registry/artifacts/1/verify', headers=AUTH,
        json={'policy': 'enforce', 'env': 'staging'})
    assert verified.status_code == 200
    assert registry.calls[-1][2]['env'] == 'staging'

    created = client.post(
        '/api/v2/governance/agents', headers=AUTH,
        json={'principal_code': 'a1', 'scope': {'tenants': [101]}})
    assert created.status_code == 200
    assert agents.calls[-1][2]['scope'] == {'tenants': [101]}
    run = client.post(
        '/api/v2/governance/agents/a1/runs', headers=AUTH,
        json={'task_ref': 't1', 'tenant_id': 101, 'env': 'staging'})
    assert run.status_code == 200
    assert agents.calls[-1][2]['tenant_id'] == 101
    tool = client.post(
        '/api/v2/governance/runs/9/tool-calls', headers=AUTH,
        json={'evidence': {'tool_name': 'read_file', 'args_hash': 'a' * 64},
              'action': 'read'})
    assert tool.status_code == 200
    assert agents.calls[-1][2] == {
        'tool_name': 'read_file', 'args_hash': 'a' * 64}
    assert agents.calls[-1][3]['action_name'] == 'read'
    summary = client.get(
        '/api/v2/governance/runs/9?tenant_id=101', headers=AUTH)
    assert summary.status_code == 200
    assert agents.calls[-1][0] == 'summary'
    assert agents.calls[-1][2]['tenant_id'] == 101
    assert agents.calls[-1][2]['viewer']['id'] == '1'

    denied = _client(monkeypatch, permissions=('rule_center:read',))
    assert denied.post(
        '/api/v2/governance/registry/artifacts', headers=AUTH,
        json={}).status_code == 403
    assert denied.post(
        '/api/v2/governance/agents', headers=AUTH,
        json={}).status_code == 403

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
