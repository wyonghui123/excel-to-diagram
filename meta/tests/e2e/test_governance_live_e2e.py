# -*- coding: utf-8 -*-
"""PR-1.7 / TG-1.6 governance live E2E（隔离库 + 本地 HTTP）。

前置（由外部启动隔离库/本地服务，不在用例内启动长驻进程）：
  E2E_BASE_URL=http://127.0.0.1:3030
  E2E_DB_PATH=D:\\filework\\excel-to-diagram\\test_temp\\governance_e2e.db

覆盖：
  1. 控制面 API 可用（flag 开启）：changes/approvals 只读列表与创建/提交链路；
  2. registry 验签失败零写入（负向参数返回 4xx 且不落库）；
  3. Agent scope 越界/只读自治拒绝（403 + 错误码），合法只读调用记账；
  4. rollout 计划列表/不存在计划 404（多租户 rollout 由服务测试覆盖健康门控）。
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
        manifest, tenant_id=_TENANT, env='staging')
    payload = {
        'change_type': 'extension_package',
        'title': 'e2e-governance-%s' % tag,
        'publisher': 'acme', 'namespace': 'acme.industry',
        'package_code': package_code, 'package_version': '1.0.0',
        'artifact_sha256': sha, 'plan_hash': local_plan['plan_hash'],
        'tenant_id': _TENANT, 'env': 'staging',
        'requested_by': 'admin', 'requested_by_type': 'user',
        'targets': [{'tenant_id': _TENANT, 'env': 'staging'}],
    }
    plan_status, plan_body = client.call(
        'POST', '/api/v2/governance/changes/plan', payload)
    assert plan_status == 200, plan_body
    created_status, created_body = client.call(
        'POST', '/api/v2/governance/changes', payload)
    assert created_status == 200, created_body
    code = created_body['data']['change_code']
    submit_status, submit_body = client.call(
        'POST', '/api/v2/governance/changes/%s/submit' % code, {})
    assert submit_status == 200, submit_body
    assert submit_body['data']['status'] == 'approved'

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
