# -*- coding: utf-8 -*-
"""PR-1.7 / TG-1.6 governance live E2E（隔离库 + 本地 HTTP）。

前置（由外部启动隔离库/本地服务，不在用例内启动长驻进程）：
  E2E_BASE_URL=http://127.0.0.1:3030
  E2E_DB_PATH=D:\\filework\\excel-to-diagram\\test_temp\\governance_e2e.db

覆盖：
  1. 控制面 API 可用（flag 开启）：production require_approval → 审批 →
     执行（分派既有包服务并回填账本/安装态引用）；
  2. 审批执行后回滚：execution 启动 rollout 后健康门控暂停（applying）→
     `/changes/{code}/rollback` 显式回滚；
  3. 多租户 rollout（2 租户）第二租户健康门控失败 → 自动回退 rolled_back；
  4. registry 验签失败零写入（负向参数返回 4xx 且不落库）；
  5. Agent scope 越界/只读自治拒绝（403 + 错误码）、合法只读记账、预算超限。
缺失 E2E_BASE_URL/E2E_DB_PATH 时整个模块 skip，不污染主库。
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import pytest

from meta.core import customizing_package as cp
from meta.core import extension_package_contract as extension

BASE_URL = os.environ.get('E2E_BASE_URL', '').rstrip('/')
DB_PATH = os.environ.get('E2E_DB_PATH', '')

pytestmark = pytest.mark.skipif(
    not BASE_URL or not DB_PATH,
    reason='需要 E2E_BASE_URL 与 E2E_DB_PATH（localhost 隔离后端 E2E）')

_TENANT = 9000000 + int(time.time()) % 100000


class LiveClient:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def login(self, username: str = 'admin') -> int:
        url = '%s/api/v1/auth/dev-login?username=%s' % (
            self.base_url, urllib.parse.quote(username))
        with self.opener.open(url, timeout=30) as resp:
            return resp.status

    def call(self, method: str, path: str, payload=None):
        url = self.base_url + path
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(
            url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=60) as resp:
                status, body = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, body = exc.code, exc.read()
        try:
            parsed = json.loads(body.decode('utf-8')) if body else None
        except ValueError:
            parsed = {'raw': body.decode('utf-8', 'replace')}
        return status, parsed


@pytest.fixture()
def client():
    c = LiveClient(BASE_URL)
    assert c.login('admin') == 200
    return c


def _mark_unhealthy(tenant_id: int, env: str) -> None:
    """在隔离库为目标租户/env 写入一条 failed 包部署，触发健康门控告警。"""
    from meta.core.datasource import get_data_source
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    tag = uuid.uuid4().hex[:8]
    ds = get_data_source('sqlite', database=DB_PATH)
    ds.insert('package_deployments', {
        'tenant_id': int(tenant_id), 'env': str(env),
        'package_code': 'acme.e2e.failed.%s' % tag,
        'package_type': 'industry', 'version': '1.0.0',
        'package_sha256': 'f' * 64, 'plan_hash': 'e' * 64,
        'status': 'failed', 'created_at': now, 'updated_at': now,
    })


def _submit_and_approve(client: LiveClient, payload) -> str:
    created = client.call('POST', '/api/v2/governance/changes', payload)
    assert created[0] == 200, created[1]
    code = created[1]['data']['change_code']
    submitted = client.call(
        'POST', '/api/v2/governance/changes/%s/submit' % code, {})
    assert submitted[0] == 200, submitted[1]
    data = submitted[1]['data']
    assert data['status'] == 'submitted', data
    approval = data.get('approval_request') or {}
    assert approval.get('id'), data
    # L23 23.17：审批详情/决策返回进度与下一步动作
    pending = client.call(
        'GET', '/api/v2/governance/approvals/%s' % approval['id'])
    assert pending[0] == 200, pending[1]
    pending_data = pending[1]['data']
    assert pending_data.get('approval_progress'), pending_data
    assert isinstance(pending_data.get('next_actions'), list), pending_data
    decided = client.call(
        'POST', '/api/v2/governance/approvals/%s/decisions' % approval['id'],
        {'decision': 'approve', 'comment': 'e2e approval'})
    assert decided[0] == 200, decided[1]
    detail = client.call('GET', '/api/v2/governance/changes/%s' % code)
    assert detail[0] == 200, detail[1]
    assert detail[1]['data']['status'] == 'approved'
    return code


def test_governance_change_flow_live(client):
    status, body = client.call('GET', '/api/v2/governance/changes?limit=5')
    assert status == 200, body
    assert body['success'] is True
    tag = uuid.uuid4().hex[:8]
    package_code = 'acme.industry.gove2e%s' % tag
    row = {
        'code': 'GOV_E2E_%s' % tag.upper(), 'name': 'E2E 治理类型',
        'scope_bo': 'sales_order', 'level': 'header', 'direction': 0,
        'is_default': False, 'delivery_relevant': True, 'status': 'active',
        'document_category': 'standard',
    }
    component = cp.seal_component(
        'type_dictionary', 'types', {'type_definition': [row]})
    manifest = extension.build_extension_manifest(
        package_code=package_code, publisher='acme',
        namespace='acme.industry', package_type='industry', version='1.0.0',
        platform_compat='>=1.0.0 <2.0.0', scope='*',
        components=[component])
    sha = extension.extension_manifest_sha256(manifest)
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    from meta.services.rule_package_delivery_service import (
        RulePackageDeliveryService)
    local_ds = get_data_source('sqlite', database=get_meta_db_path())
    local_plan = RulePackageDeliveryService(local_ds).plan_import(
        manifest, tenant_id=_TENANT, env='production')
    payload = {
        'change_type': 'extension_package',
        'title': 'e2e-governance-%s' % tag,
        'publisher': 'acme', 'namespace': 'acme.industry',
        'package_code': package_code, 'package_version': '1.0.0',
        'artifact_sha256': sha, 'plan_hash': local_plan['plan_hash'],
        'tenant_id': _TENANT, 'env': 'production',
        'requested_by': 'e2e-user', 'requested_by_type': 'user',
        'targets': [{'tenant_id': _TENANT, 'env': 'production'}],
    }
    plan_status, plan_body = client.call(
        'POST', '/api/v2/governance/changes/plan', payload)
    assert plan_status == 200, plan_body
    # 策略 require_approval：提交 → 审批人通过 → 执行
    code = _submit_and_approve(client, payload)

    # registry 登记验签 + 变更执行分派到既有包服务并回填账本/安装态引用
    reg_status, reg_body = client.call(
        'POST', '/api/v2/governance/registry/artifacts', {
            'publisher': 'acme', 'namespace': 'acme.industry',
            'package_code': package_code, 'package_version': '1.0.0',
            'package_type': 'industry', 'package_sha256': sha,
            'signature_ref': 'cosign://acme/gov@sha256:e2e',
            'metadata': {
                'dependencies': [],
                'component_kinds': ['type_dictionary'],
                'counts': {'components': 1},
            },
        })
    assert reg_status == 200, reg_body
    artifact_id = reg_body['data']['id']
    verify_status, verify_body = client.call(
        'POST', '/api/v2/governance/registry/artifacts/%s/verify'
        % artifact_id, {'env': 'production'})
    assert verify_status == 200, verify_body
    assert verify_body['data']['status'] == 'verified'
    execute_status, execute_body = client.call(
        'POST', '/api/v2/governance/changes/%s/execute' % code,
        {'execution': {'manifest': manifest, 'artifact_ref': artifact_id}})
    assert execute_status == 200, execute_body
    executed = execute_body['data']
    assert executed['status'] == 'applied'
    target = executed['targets'][0]
    assert target['status'] == 'applied'
    assert target['package_deployment_id']
    assert target['installation_id']
    assert target['result_ref'].startswith('package_deployment:')
    detail_status, detail_body = client.call(
        'GET', '/api/v2/governance/changes/%s' % code)
    assert detail_status == 200
    assert detail_body['data']['status'] == 'applied'


def _rollout_payload(tag, env, tenants_rings):
    return {
        'change_type': 'extension_package',
        'title': 'e2e-rollout-%s' % tag,
        'publisher': 'acme', 'namespace': 'acme.industry',
        'package_code': 'acme.industry.e2eroll%s' % tag,
        'package_version': '1.0.0', 'artifact_sha256': 'a' * 64,
        'plan_hash': 'b' * 64,
        'tenant_id': tenants_rings[0][0], 'env': env,
        'requested_by': 'e2e-user', 'requested_by_type': 'user',
        'targets': [
            {'tenant_id': tenant, 'env': env, 'ring_code': ring}
            for tenant, ring in tenants_rings
        ],
    }


def test_approval_execution_rollback_live(client):
    tag = uuid.uuid4().hex[:6]
    tenant_a = 9100000 + int(tag, 16) % 10000
    tenant_b = tenant_a + 1
    payload = _rollout_payload(
        tag, 'production', [(tenant_a, 'canary'), (tenant_b, 'general')])
    planned = client.call('POST', '/api/v2/governance/changes/plan', payload)
    assert planned[0] == 200, planned[1]
    code = _submit_and_approve(client, payload)
    _mark_unhealthy(tenant_b, 'production')
    executed = client.call(
        'POST', '/api/v2/governance/changes/%s/execute' % code,
        {'rings': ['canary', 'general'], 'strategy': 'rings',
         'auto_rollback': False, 'reason': 'e2e pause for rollback'})
    assert executed[0] == 200, executed[1]
    plan = executed[1]['data']
    assert plan['status'] == 'paused', plan
    assert plan['paused_reason'] == 'ROLLOUT_HEALTH_GATE_FAILED', plan
    states = {s['ring_code']: s['status'] for s in plan['steps']}
    assert states == {'canary': 'succeeded', 'general': 'failed'}, states
    detail = client.call('GET', '/api/v2/governance/changes/%s' % code)
    assert detail[0] == 200, detail[1]
    assert detail[1]['data']['status'] == 'applying', detail[1]
    rolled = client.call(
        'POST', '/api/v2/governance/changes/%s/rollback' % code,
        {'reason': 'e2e rollback after approval execution'})
    assert rolled[0] == 200, rolled[1]
    assert rolled[1]['data']['status'] == 'rolled_back'
    assert all(t['status'] == 'rolled_back'
               for t in rolled[1]['data']['targets'])


def test_multi_tenant_rollout_auto_rollback_live(client):
    tag = uuid.uuid4().hex[:6]
    tenant_a = 9200000 + int(tag, 16) % 10000
    tenant_b = tenant_a + 1
    payload = _rollout_payload(
        tag, 'staging', [(tenant_a, 'canary'), (tenant_b, 'general')])
    created = client.call('POST', '/api/v2/governance/changes', payload)
    assert created[0] == 200, created[1]
    code = created[1]['data']['change_code']
    submitted = client.call(
        'POST', '/api/v2/governance/changes/%s/submit' % code, {})
    assert submitted[0] == 200, submitted[1]
    assert submitted[1]['data']['status'] == 'approved', submitted[1]
    _mark_unhealthy(tenant_b, 'staging')
    executed = client.call(
        'POST', '/api/v2/governance/changes/%s/execute' % code,
        {'rings': ['canary', 'general'], 'strategy': 'rings',
         'auto_rollback': True, 'reason': 'e2e auto rollback'})
    assert executed[0] == 200, executed[1]
    plan = executed[1]['data']
    assert plan['status'] == 'rolled_back', plan
    assert plan['paused_reason'] == 'ROLLOUT_HEALTH_GATE_FAILED', plan
    assert [s['status'] for s in plan['steps']] == [
        'rolled_back', 'rolled_back'], plan['steps']
    detail = client.call('GET', '/api/v2/governance/changes/%s' % code)
    assert detail[0] == 200, detail[1]
    assert detail[1]['data']['status'] == 'rolled_back'


def test_registry_verify_failure_zero_write_live(client):
    before_status, before_body = client.call(
        'GET', '/api/v2/governance/registry/artifacts?limit=1')
    assert before_status == 200, before_body
    bad_status, bad_body = client.call(
        'POST', '/api/v2/governance/registry/artifacts',
        {'publisher': 'acme'})
    assert bad_status in (400, 403, 409), bad_body
    after_status, after_body = client.call(
        'GET', '/api/v2/governance/registry/artifacts?limit=1')
    assert after_status == 200
    assert after_body['data']['total'] == before_body['data']['total']


def test_agent_scope_and_readonly_deny_live(client):
    code = 'e2e-agent-%s' % uuid.uuid4().hex[:8]
    created_status, created_body = client.call(
        'POST', '/api/v2/governance/agents', {
            'principal_code': code, 'owner_user_id': 'admin',
            'scope': {
                'tenants': [_TENANT], 'envs': ['staging'],
                'tools': ['read_file', 'write_tool'], 'max_budget_usd': 1.0,
            },
        })
    assert created_status == 200, created_body
    denied_status, denied_body = client.call(
        'POST', '/api/v2/governance/agents/%s/runs' % code,
        {'task_ref': 'e2e-denied', 'tenant_id': _TENANT + 1,
         'env': 'staging'})
    assert denied_status == 403
    assert denied_body['code'] == 'AGENT_SCOPE_DENIED'
    run_status, run_body = client.call(
        'POST', '/api/v2/governance/agents/%s/runs' % code,
        {'task_ref': 'e2e-run', 'tenant_id': _TENANT, 'env': 'staging'})
    assert run_status == 200, run_body
    run_id = run_body['data']['id']
    write_status, write_body = client.call(
        'POST', '/api/v2/governance/runs/%s/tool-calls' % run_id,
        {'evidence': {
            'tool_name': 'write_tool', 'args_hash': 'a' * 64,
            'decision_effect': 'allow', 'status': 'succeeded',
            'duration_ms': 5},
         'action': 'execute'})
    assert write_status == 403
    assert write_body['code'] == 'AGENT_AUTONOMY_EXCEEDED'
    read_status, read_body = client.call(
        'POST', '/api/v2/governance/runs/%s/tool-calls' % run_id,
        {'evidence': {
            'tool_name': 'read_file', 'args_hash': 'b' * 64,
            'decision_effect': 'allow', 'status': 'succeeded',
            'duration_ms': 5},
         'action': 'read'})
    assert read_status == 200, read_body
    budget_status, budget_body = client.call(
        'POST', '/api/v2/governance/runs/%s/finish' % run_id,
        {'status': 'succeeded', 'cost_usd': 2.0})
    assert budget_status == 409, budget_body
    assert budget_body['code'] == 'AGENT_BUDGET_EXCEEDED'
    # L23 23.18：run 只读摘要含 trace/错误分类/预算且不泄露 worktree
    summary_status, summary_body = client.call(
        'GET', '/api/v2/governance/runs/%s' % run_id)
    assert summary_status == 200, summary_body
    summary = summary_body['data']
    assert summary['run']['run_code'], summary
    assert summary['budget']['budget_exceeded'] is True, summary
    assert summary['error']['category'] == 'budget', summary
    assert summary['trace']['available'] is True, summary
    assert summary['trace'].get('trace_id'), summary
    assert 'worktree' not in summary['run'], summary


def test_flag_api_override_evaluate_and_clear_live(client):
    """L23 23.12-23.14：flag 统一视图 + override 幂等 + evaluate + 清理。"""
    status, body = client.call('GET', '/api/v2/governance/flags')
    assert status == 200, body
    data = body['data']
    assert data.get('total') == len(data.get('items') or [])
    flag = 'ENABLE_LEGACY_EXECUTION_PAYLOAD'
    path = '/api/v2/governance/flags/%s/override' % flag
    try:
        put_status, put_body = client.call(
            'PUT', path, {'state': 'off', 'reason': 'e2e flag canary'})
        assert put_status == 200, put_body
        again_status, again_body = client.call(
            'PUT', path, {'state': 'off', 'reason': 'e2e idempotent'})
        assert again_status == 200, again_body
        assert again_body['data'].get('idempotent') is True, again_body
        eval_status, eval_body = client.call(
            'POST', '/api/v2/governance/flags/%s/evaluate' % flag,
            {'tenant_id': _TENANT, 'ring_code': 'canary'})
        assert eval_status == 200, eval_body
        decision = eval_body['data']
        assert 'value' in decision and decision.get('reason_code'), decision
        if decision.get('source') == 'override':
            assert decision['value'] is False, decision
    finally:
        clear_status, clear_body = client.call('DELETE', path, {})
        assert clear_status == 200, clear_body
        assert clear_body['data'].get('cleared') in (True, False), clear_body


def test_registry_promote_dependencies_impact_revoke_live(client):
    """L23 23.15/23.16：registry promote/依赖/影响/where-used/revoke 幂等。"""
    tag = uuid.uuid4().hex[:8]
    package_code = 'acme.industry.e2ereg%s' % tag
    created = client.call('POST', '/api/v2/governance/registry/artifacts', {
        'publisher': 'acme', 'namespace': 'acme.industry',
        'package_code': package_code, 'package_version': '1.0.0',
        'package_type': 'industry', 'package_sha256': 'c' * 64,
        'signature_ref': 'cosign://acme/e2e@sha256:reg',
        'metadata': {'dependencies': [], 'component_kinds': ['type_dictionary'],
                     'counts': {'components': 1}},
    })
    assert created[0] == 200, created[1]
    artifact_id = created[1]['data']['id']
    verified = client.call(
        'POST', '/api/v2/governance/registry/artifacts/%s/verify'
        % artifact_id, {'env': 'production'})
    assert verified[0] == 200, verified[1]
    promoted = client.call(
        'POST', '/api/v2/governance/registry/artifacts/%s/promote' % artifact_id,
        {'next_status': 'published', 'reason': 'e2e publish'})
    assert promoted[0] == 200, promoted[1]
    assert promoted[1]['data']['status'] == 'published', promoted[1]
    deps = client.call(
        'GET', '/api/v2/governance/registry/artifacts/%s/dependencies'
        % artifact_id)
    assert deps[0] == 200, deps[1]
    impact = client.call(
        'GET', '/api/v2/governance/registry/artifacts/%s/impact?target_version=2.0.0'
        % artifact_id)
    assert impact[0] == 200, impact[1]
    where = client.call(
        'GET', '/api/v2/governance/registry/where-used?package_code=%s'
        % package_code)
    assert where[0] == 200, where[1]
    revoked = client.call(
        'POST', '/api/v2/governance/registry/artifacts/%s/revoke' % artifact_id,
        {'reason': 'e2e revoke'})
    assert revoked[0] == 200, revoked[1]
    assert revoked[1]['data']['status'] == 'revoked', revoked[1]
    again = client.call(
        'POST', '/api/v2/governance/registry/artifacts/%s/revoke' % artifact_id,
        {'reason': 'e2e revoke idempotent'})
    assert again[0] == 200, again[1]
    assert again[1]['data'].get('already_revoked') is True, again[1]
    denied = client.call(
        'POST', '/api/v2/governance/registry/artifacts/%s/revoke' % artifact_id,
        {'reason': ''})
    assert denied[0] in (200, 400, 409), denied[1]


def test_approval_progress_and_expire_live(client):
    """L23 23.17：提交→审批进度→过期批量处置→详情 expired。"""
    tag = uuid.uuid4().hex[:6]
    tenant = 9300000 + int(tag, 16) % 10000
    payload = _rollout_payload(tag, 'production', [(tenant, 'canary')])
    planned = client.call('POST', '/api/v2/governance/changes/plan', payload)
    assert planned[0] == 200, planned[1]
    created = client.call('POST', '/api/v2/governance/changes', payload)
    assert created[0] == 200, created[1]
    code = created[1]['data']['change_code']
    submitted = client.call(
        'POST', '/api/v2/governance/changes/%s/submit' % code, {})
    assert submitted[0] == 200, submitted[1]
    approval = submitted[1]['data'].get('approval_request') or {}
    approval_id = approval.get('id')
    assert approval_id, submitted[1]
    before = client.call(
        'GET', '/api/v2/governance/approvals/%s' % approval_id)
    assert before[0] == 200, before[1]
    assert before[1]['data'].get('approval_progress'), before[1]
    assert before[1]['data'].get('next_actions'), before[1]

    from meta.core.datasource import get_data_source
    from meta.services.approval_service import ApprovalService
    ds = get_data_source('sqlite', database=DB_PATH)
    result = ApprovalService(ds).run_expire_stale(
        now='2099-01-01T00:00:00+00:00', tenant_id=tenant,
        env='production')
    assert result.get('ok') is True, result
    assert approval_id in (result.get('expired_ids') or []), result
    after = client.call(
        'GET', '/api/v2/governance/approvals/%s' % approval_id)
    assert after[0] == 200, after[1]
    assert after[1]['data']['status'] == 'expired', after[1]
    assert any(a in ('create_new_change', 'obtain_approval')
               for a in after[1]['data'].get('next_actions') or []), after[1]
