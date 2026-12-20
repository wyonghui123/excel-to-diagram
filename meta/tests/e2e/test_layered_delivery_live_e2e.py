# -*- coding: utf-8 -*-
"""分层配置/规则模型基础设施 localhost 真实 E2E 测试。

# ALLOW_RAW_SQL: 仅向隔离 E2E 库(test_temp/e2e_live.db)写入前置夹具行
# （rating_scales / decision_tables / decision_table_entries），不触碰业务库。

前置（服务与隔离库由外部启动，不在用例内启动长驻服务）：
  E2E_BASE_URL=http://127.0.0.1:3030
  E2E_DB_PATH=D:\\filework\\excel-to-diagram\\test_temp\\e2e_live.db

覆盖：
  1. 认证 + 规则健康检查 + 能力/视图配置 + M10c where-used（含 BO YAML rule_sets）
  2. 配置包 CD-4：plan 零写入 → apply → 幂等重放 → 账本/详情 → 导出 round-trip
  3. 扩展包 AI-L6r：生命周期门禁 → 安装态 → 升级审批 fail-closed → 回滚/卸载
  4. 主数据种子 AI-L4r：plan → apply → 幂等重放 → 独立账本 → 租户 scope 拒绝
  5. M10c 规则运营：CSV 导出/预检/写入 draft、场景保存/运行、diff、bundle diff
"""
from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from meta.core import customizing_package as cp  # noqa: E402
from meta.core import extension_package_contract as extension  # noqa: E402
from meta.core import upgrade_preview_contract as preview  # noqa: E402

BASE_URL = os.environ.get('E2E_BASE_URL', '').rstrip('/')
DB_PATH = os.environ.get('E2E_DB_PATH', '')

pytestmark = pytest.mark.skipif(
    not BASE_URL or not DB_PATH,
    reason='需要 E2E_BASE_URL 与 E2E_DB_PATH（localhost 隔离后端 E2E）')

_RUN_BASE = 100000 + (time.time_ns() // 1000000) % 600000
_TENANT_SEQ = [0]


def _tenant() -> int:
    _TENANT_SEQ[0] += 1
    return _RUN_BASE + _TENANT_SEQ[0]


class LiveClient:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))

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
            with self.opener.open(req, timeout=90) as resp:
                status = resp.status
                body = resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            body = exc.read()
        try:
            parsed = json.loads(body.decode('utf-8')) if body else None
        except ValueError:
            parsed = {'raw': body.decode('utf-8', 'replace')}
        return status, parsed


def _db_conn() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH, timeout=30)


def _db_scalar(sql: str, params=()):
    conn = _db_conn()
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _db_execute(sql: str, params=()) -> None:
    conn = _db_conn()
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _type_row(code: str, name: str) -> dict:
    return {
        'code': code,
        'name': name,
        'scope_bo': 'sales_order',
        'level': 'header',
        'direction': 0,
        'is_default': False,
        'delivery_relevant': True,
        'status': 'active',
        'document_category': 'standard',
    }


def _cp_manifest(package_code: str, rows: list, *, version='1.0.0',
                 scope='*') -> dict:
    return cp.build_package_manifest(
        package_code=package_code, publisher='acme', version=version,
        scope=scope,
        components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': rows}),
        ])


def _extension_manifest(rows: list, *, version='1.0.0', scope='*') -> dict:
    return extension.build_extension_manifest(
        package_code='acme.industry.erp',
        publisher='acme',
        namespace='acme.industry',
        package_type='industry',
        version=version,
        platform_compat='>=1.0.0 <2.0.0',
        scope=scope,
        components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': rows}),
        ],
        master_data_seed_refs=[{
            'seed_code': 'acme.items',
            'version': '1.0.0',
            'hash': 'a' * 64,
            'scope': '*',
        }],
    )


@pytest.fixture(scope='session')
def client() -> LiveClient:
    live = LiveClient(BASE_URL)
    assert live.login('admin') == 200
    return live


def test_01_health_auth_view_config_and_where_used_live(client):
    status, body = client.call('GET', '/api/v2/rules/health')
    assert status == 200 and body['success'] is True
    data = body['data']
    delivery = data['package_delivery']
    assert delivery['healthy'] is True
    assert delivery['alerts'] == []
    assert delivery['package_deployments']['available'] is True
    assert delivery['seed_deployments']['available'] is True
    assert delivery['installations']['available'] is True
    assert data['extensions']['ok'] is True
    assert data['extensions']['errors'] == []

    status, body = client.call('GET', '/api/v2/rules/view-config')
    assert status == 200 and body['success'] is True
    assert isinstance(body['data'], dict) and body['data']

    # M10c 21.4：BO YAML 规则集引用（items.yaml 的两条 default 规则）
    status, body = client.call(
        'GET', '/api/v2/rules/ops/where-used?target_type=custom_field'
               '&target_key=item.gross_weight')
    assert status == 200 and body['success'] is True
    impact = body['data']
    assert impact['ok'] is True and impact['blocked'] is True
    rule_refs = impact['groups']['rule_sets']
    assert len(rule_refs) >= 2
    codes = {item['code'] for item in rule_refs}
    assert 'bo_yaml:item.default_gross_weight_service' in codes
    assert 'bo_yaml:item.default_gross_weight_from_net' in codes
    assert all(item['relation'] == 'bo_rule_field_reference'
               for item in rule_refs)

    status, body = client.call(
        'GET', '/api/v2/rules/ops/where-used?target_type=ghost'
               '&target_key=missing')
    assert status == 400 and body['success'] is False
    assert body.get('error_code') == 'RULE_OPS_TARGET_INVALID'


def test_02_cp_package_plan_apply_replay_ledger_export_live(client):
    tenant = _tenant()
    code = 'E2E_SO_%s' % tenant
    manifest = _cp_manifest(
        'acme.e2e_cd4', [_type_row(code, 'E2E 标准销售订单')],
        scope=[str(tenant)])
    payload = {'manifest': manifest, 'tenant_id': tenant, 'env': 'staging'}

    # scope 外租户 plan 直接拒绝（fail-closed）
    status, denied = client.call(
        'POST', '/api/v2/rules/packages/plan',
        {'manifest': manifest, 'tenant_id': tenant + 1, 'env': 'staging'})
    assert status == 403 and denied['success'] is False

    status, body = client.call('POST', '/api/v2/rules/packages/plan', payload)
    assert status == 200 and body['success'] is True
    plan = body['data']
    assert plan['dry_run'] is True and plan['applied'] is False
    assert plan['write_count'] == 0
    assert plan['action'] == 'package-install'
    assert plan['approval_env'] == 'APPROVED_PACKAGE_INSTALL'
    assert len(plan['plan_hash']) == 64
    assert len(plan['package_sha256']) == 64
    assert _db_scalar(
        'SELECT COUNT(*) FROM package_deployments WHERE tenant_id = ?',
        (tenant,)) == 0

    status, body = client.call('POST', '/api/v2/rules/packages/apply', payload)
    assert status == 200 and body['success'] is True
    applied = body['data']
    assert applied['applied'] is True and applied['idempotent'] is False
    assert applied['write_count'] >= 1
    ledger = applied['ledger']
    assert ledger['status'] == 'applied'
    assert ledger['package_code'] == 'acme.e2e_cd4'
    assert ledger['tenant_id'] == tenant
    assert _db_scalar(
        "SELECT COUNT(*) FROM type_definitions WHERE tenant_id = ? AND code = ?",
        (tenant, code)) == 1

    status, body = client.call(
        'GET', '/api/v2/rules/packages/deployments?tenant_id=%d&env=staging'
               '&package_code=acme.e2e_cd4' % tenant)
    assert status == 200 and body['success'] is True
    listed = body['data']
    assert listed['total'] == 1
    assert listed['items'][0]['id'] == ledger['id']
    assert listed['items'][0]['plan_hash'] == plan['plan_hash']

    status, body = client.call(
        'GET', '/api/v2/rules/packages/deployments/%d' % ledger['id'])
    assert status == 200 and body['success'] is True
    assert body['data']['id'] == ledger['id']
    status, missing = client.call(
        'GET', '/api/v2/rules/packages/deployments/99999999')
    assert status == 404 and missing['success'] is False

    # 幂等重放：零写入、同账本
    status, body = client.call('POST', '/api/v2/rules/packages/apply', payload)
    assert status == 200 and body['success'] is True
    replay = body['data']
    assert replay['applied'] is False and replay['idempotent'] is True
    assert replay['write_count'] == 0
    assert replay['ledger']['id'] == ledger['id']
    assert _db_scalar(
        'SELECT COUNT(*) FROM package_deployments WHERE tenant_id = ?',
        (tenant,)) == 1

    # 导出 round-trip：zip 可验证、行内容为租户实际配置
    status, body = client.call('POST', '/api/v2/rules/packages/export', {
        'package_code': 'acme.e2e_cd4.export',
        'publisher': 'acme',
        'version': '1.0.0',
        'tenant_id': tenant,
        'scope': '*',
    })
    assert status == 200 and body['success'] is True
    exported = body['data']
    assert len(exported['zip_sha256']) == 64
    assert len(exported['manifest_sha256']) == 64
    assert exported['touches_master_data_rows'] is False
    zip_bytes = base64.b64decode(exported['zip_base64'])
    verified = cp.verify_package_zip(zip_bytes)
    by_kind = {c['kind']: c for c in verified['components']}
    assert 'type_dictionary' in by_kind
    exported_rows = by_kind['type_dictionary']['payload']['type_definition']
    assert any(row['code'] == code for row in exported_rows)


def test_03_extension_install_gate_upgrade_denied_rollback_uninstall_live(
        client):
    tenant = _tenant()
    rows_v1 = [_type_row('E2E_EXT_%s' % tenant, '扩展订单 v1')]
    manifest_v1 = _extension_manifest(rows_v1, scope=[str(tenant)])

    # 生命周期门禁：draft 不可安装
    status, body = client.call('POST', '/api/v2/rules/packages/plan', {
        'manifest': manifest_v1, 'tenant_id': tenant, 'env': 'staging',
        'lifecycle_state': 'draft'})
    assert status == 409 and body['success'] is False

    status, body = client.call('POST', '/api/v2/rules/packages/plan', {
        'manifest': manifest_v1, 'tenant_id': tenant, 'env': 'staging'})
    assert status == 200 and body['success'] is True
    plan = body['data']
    assert plan['action'] == 'package-install'
    assert plan['approval_env'] == 'APPROVED_PACKAGE_INSTALL'
    assert plan['seed_track'] == 'independent_l4_seed'
    assert plan['seed_track_result'][0]['status'] == 'pending_seed_track'

    status, body = client.call('POST', '/api/v2/rules/packages/apply', {
        'manifest': manifest_v1, 'tenant_id': tenant, 'env': 'staging'})
    assert status == 200 and body['success'] is True
    installed = body['data']
    assert installed['applied'] is True
    installation = installed['installation']
    assert installation['status'] == 'installed'
    assert installation['installed_version'] == '1.0.0'
    assert installation['managed']['component_kinds'] == ['type_dictionary']
    ledger_id = installed['ledger']['id']
    installation_id = installation['id']
    assert _db_scalar(
        'SELECT COUNT(*) FROM seed_deployments WHERE tenant_id = ?',
        (tenant,)) == 0
    assert _db_scalar(
        "SELECT COUNT(*) FROM type_definitions WHERE tenant_id = ? AND code = ?",
        (tenant, rows_v1[0]['code'])) == 1

    status, body = client.call(
        'GET', '/api/v2/rules/packages/installations?tenant_id=%d'
               '&package_code=acme.industry.erp' % tenant)
    assert status == 200 and body['success'] is True
    assert body['data']['total'] == 1
    assert body['data']['items'][0]['id'] == installation_id
    status, body = client.call(
        'GET', '/api/v2/rules/packages/installations/%d' % installation_id)
    assert status == 200 and body['success'] is True
    assert body['data']['installed_version'] == '1.0.0'

    # 升级：本服务未配置 APPROVED_PACKAGE_UPGRADE，真实 HTTP 必须 403 fail-closed
    manifest_v2 = _extension_manifest(
        [_type_row('E2E_EXT_%s' % tenant, '扩展订单 v2')],
        version='1.0.1', scope=[str(tenant)])
    upgrade_payload = {
        'manifest': manifest_v2, 'tenant_id': tenant, 'env': 'staging',
        'previous_version': '1.0.0',
        'base_rows': {'type_dictionary': {
            'type_definition': list(rows_v1)}},
    }
    status, body = client.call(
        'POST', '/api/v2/rules/packages/plan', upgrade_payload)
    assert status == 200 and body['success'] is True
    assert body['data']['action'] == 'package-upgrade'
    assert body['data']['approval_env'] == 'APPROVED_PACKAGE_UPGRADE'
    status, denied = client.call(
        'POST', '/api/v2/rules/packages/apply', upgrade_payload)
    assert status == 403 and denied['success'] is False
    # 审批失败零写入：安装态和账本不变
    status, body = client.call(
        'GET', '/api/v2/rules/packages/installations/%d' % installation_id)
    assert body['data']['installed_version'] == '1.0.0'
    assert body['data']['status'] == 'installed'
    assert _db_scalar(
        'SELECT COUNT(*) FROM package_deployments WHERE tenant_id = ?',
        (tenant,)) == 1

    # 回滚初始安装（无 previous_version → 安装态 uninstalled）
    key_fields = tuple(
        cp.component_spec('type_dictionary')[
            'entities']['type_definition']['key_fields'])
    row_key = list(preview.row_key(rows_v1[0], key_fields))
    requests = [['type_dictionary', 'type_definition', row_key]]
    status, body = client.call(
        'POST', '/api/v2/rules/packages/installations/%d/rollback' % ledger_id,
        {'tenant_id': tenant, 'revert_requests': requests,
         'approved_reverts': requests})
    assert status == 200 and body['success'] is True
    rolled = body['data']
    assert rolled['rolled_back'] is True
    assert rolled['ledger']['status'] == 'reverted'
    assert rolled['ledger']['rollback_ref'] == 'ledger:%d' % ledger_id
    assert rolled['installation']['status'] == 'uninstalled'
    status, body = client.call(
        'GET', '/api/v2/rules/packages/installations/%d' % installation_id)
    assert body['data']['status'] == 'uninstalled'

    # 另一租户：安装 → 卸载 → 幂等重复卸载 + 跨租户隔离
    tenant2 = _tenant()
    rows2 = [_type_row('E2E_EXT_%s' % tenant2, '扩展订单卸载')]
    manifest2 = _extension_manifest(rows2, scope=[str(tenant2)])
    status, body = client.call('POST', '/api/v2/rules/packages/apply', {
        'manifest': manifest2, 'tenant_id': tenant2, 'env': 'staging'})
    assert status == 200 and body['success'] is True
    inst2 = body['data']['installation']
    status, body = client.call(
        'POST', '/api/v2/rules/packages/installations/%d/uninstall' % inst2['id'],
        {'tenant_id': tenant + 900000})
    assert status == 404
    status, body = client.call(
        'POST', '/api/v2/rules/packages/installations/%d/uninstall' % inst2['id'],
        {'tenant_id': tenant2})
    assert status == 200 and body['success'] is True
    assert body['data']['uninstalled'] is True
    assert body['data']['installation']['status'] == 'uninstalled'
    assert body['data']['ledger']['status'] == 'reverted'
    status, body = client.call(
        'POST', '/api/v2/rules/packages/installations/%d/uninstall' % inst2['id'],
        {'tenant_id': tenant2})
    assert status == 200 and body['success'] is True
    assert body['data']['idempotent'] is True
    assert body['data']['uninstalled'] is False


def test_04_master_data_seed_plan_apply_replay_ledger_and_scope_live(client):
    tenant = _tenant()
    scale_code = 'E2E_SCALE_%s' % tenant
    _db_execute(
        "INSERT INTO rating_scales (code, name, status, tenant_id) "
        "VALUES (?, ?, 'active', ?)", (scale_code, 'E2E 评分尺度', tenant))
    scale_id = _db_scalar(
        'SELECT id FROM rating_scales WHERE tenant_id = ? AND code = ?',
        (tenant, scale_code))
    assert scale_id is not None
    manifest = {
        'seed_code': 'acme.rating_levels.e2e',
        'version': '1.0.0',
        'business_object': 'rating_scale_level',
        'scope': [str(tenant)],
        'conflict_strategy': 'preserve',
        'business_key_fields': ['scale_id', 'score'],
    }
    rows = [{
        'scale_id': scale_id, 'score': 1.0, 'label': 'A',
        'band_code': 'LOW', 'sort_order': 1,
    }]
    payload = {'manifest': manifest, 'rows': rows,
               'tenant_id': tenant, 'env': 'staging'}

    status, body = client.call('POST', '/api/v2/rules/seeds/plan', payload)
    assert status == 200 and body['success'] is True
    plan = body['data']
    assert plan['dry_run'] is True and plan['write_count'] == 0
    assert plan['action'] == 'seed-apply'
    assert plan['approval_env'] == 'APPROVED_SEED_APPLY'
    assert plan['summary']['insert'] == 1
    assert plan['errors'] == []
    assert _db_scalar(
        'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = ?',
        (tenant,)) == 0
    assert _db_scalar(
        'SELECT COUNT(*) FROM seed_deployments WHERE tenant_id = ?',
        (tenant,)) == 0

    # scope 不匹配 → 403 拒绝
    status, body = client.call(
        'POST', '/api/v2/rules/seeds/plan',
        {'manifest': manifest, 'rows': rows, 'tenant_id': tenant + 1,
         'env': 'staging'})
    assert status == 403 and body['success'] is False

    status, body = client.call('POST', '/api/v2/rules/seeds/apply', payload)
    assert status == 200 and body['success'] is True
    applied = body['data']
    assert applied['applied'] is True and applied['idempotent'] is False
    assert applied['write_count'] == 1
    ledger = applied['ledger']
    assert ledger['seed_code'] == 'acme.rating_levels.e2e'
    assert ledger['status'] == 'applied'
    assert _db_scalar(
        'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = ? '
        "AND label = 'A'", (tenant,)) == 1
    # 独立 L4 账本：不写包账本
    assert _db_scalar(
        'SELECT COUNT(*) FROM package_deployments WHERE tenant_id = ?',
        (tenant,)) == 0

    status, body = client.call('POST', '/api/v2/rules/seeds/apply', payload)
    assert status == 200 and body['success'] is True
    replay = body['data']
    assert replay['applied'] is False and replay['idempotent'] is True
    assert replay['write_count'] == 0
    assert replay['ledger']['id'] == ledger['id']
    assert _db_scalar(
        'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = ?',
        (tenant,)) == 1
    assert _db_scalar(
        'SELECT COUNT(*) FROM seed_deployments WHERE tenant_id = ?',
        (tenant,)) == 1

    status, body = client.call(
        'GET', '/api/v2/rules/seeds/deployments?tenant_id=%d&env=staging' % tenant)
    assert status == 200 and body['success'] is True
    assert body['data']['total'] == 1
    assert body['data']['items'][0]['id'] == ledger['id']
    status, body = client.call(
        'GET', '/api/v2/rules/seeds/deployments/%d' % ledger['id'])
    assert status == 200 and body['success'] is True
    assert body['data']['id'] == ledger['id']
    status, missing = client.call(
        'GET', '/api/v2/rules/seeds/deployments/99999999')
    assert status == 404 and missing['success'] is False


def test_05_rule_ops_csv_scenarios_and_diff_live(client):
    tag = 'e2e_cost_%s' % _RUN_BASE
    fact_field = 'cf_e2e_amt_%s' % _RUN_BASE
    output = {
        'severity': 'error', 'message': '超过限额',
        'disposition': 'block', 'code': 'LIMIT_EXCEEDED',
    }
    _db_execute(
        "INSERT INTO rule_custom_fields (tenant_id, object_id, field_id, "
        "label, data_type, status, previous_ids) "
        "VALUES (1, 'sales_order', ?, 'E2E 金额', 'number', 'active', '[]')",
        (fact_field,))
    _db_execute(
        "INSERT INTO decision_tables (code, name, object_id, decision_type, "
        "hit_policy, status, version, tenant_id) "
        "VALUES (?, ?, 'sales_order', 'validation', 'first', 'active', 'v1', 1)",
        (tag, tag))
    table_id = _db_scalar(
        'SELECT id FROM decision_tables WHERE code = ? AND tenant_id = 1',
        (tag,))
    _db_execute(
        "INSERT INTO decision_table_entries (table_id, seq, condition_json, "
        "output_json, enabled, tenant_id) VALUES (?, 1, ?, ?, 1, 1)",
        (table_id,
         json.dumps({'field': fact_field, 'op': 'ge', 'value': 1000}),
         json.dumps(output)))

    status, body = client.call(
        'GET', '/api/v2/rules/ops/decision-tables/%s/csv/export' % tag)
    assert status == 200 and body['success'] is True
    exported = body['data']
    assert exported['entry_count'] == 1
    assert exported['columns']
    csv_text = exported['csv']
    assert 'LIMIT_EXCEEDED' in csv_text

    changed_csv = csv_text.replace('LIMIT_EXCEEDED', 'BIG_LIMIT')
    status, body = client.call(
        'POST', '/api/v2/rules/ops/decision-tables/%s/csv/import' % tag,
        {'csv': changed_csv, 'dry_run': True})
    assert status == 200 and body['success'] is True
    preview_result = body['data']
    assert preview_result['ok'] is True
    assert preview_result['written'] is False
    assert preview_result['changed'] is True
    assert preview_result['diff']['modified']

    status, body = client.call(
        'POST', '/api/v2/rules/ops/decision-tables/%s/csv/import' % tag,
        {'csv': changed_csv, 'expected_hash': preview_result['hash']})
    assert status == 200 and body['success'] is True, body
    assert body['data']['written'] is True
    assert _db_scalar(
        "SELECT COUNT(*) FROM decision_tables WHERE code = ? AND status = 'draft'",
        (tag,)) == 1

    status, body = client.call(
        'GET', '/api/v2/rules/ops/decision-tables/%s/diff' % tag)
    assert status == 200 and body['success'] is True
    diff = body['data']
    assert diff['ok'] is True and diff['same'] is False
    assert diff['draft_present'] is True and diff['active_present'] is True
    assert diff['entries']['added'] or diff['entries']['modified']

    status, body = client.call(
        'POST', '/api/v2/rules/ops/decision-tables/%s/scenarios' % tag,
        {'name': 'E2E 超限场景', 'record': {fact_field: 1500}})
    assert status == 200 and body['success'] is True
    case_id = body['data']['case_id']
    status, body = client.call(
        'POST', '/api/v2/rules/ops/decision-tables/%s/scenarios/run' % tag,
        {'case_id': case_id, 'config_mode': 'baseline'})
    assert status == 200 and body['success'] is True
    run = body['data']
    assert run['ok'] is True
    assert run['decision'] == 'blocked'
    assert run['scenario_case_id'] == case_id
    assert run['table_code'] == tag
    status, body = client.call(
        'GET', '/api/v2/rules/ops/decision-tables/%s/scenarios' % tag)
    assert status == 200 and body['success'] is True
    assert body['data']['total'] == 1
    status, body = client.call(
        'DELETE', '/api/v2/rules/ops/decision-tables/%s/scenarios/%s'
                  % (tag, case_id))
    assert status == 200 and body['success'] is True
    assert body['data']['deleted'] is True

    status, body = client.call('POST', '/api/v2/rules/ops/bundles/diff', {
        'before': {'decision_tables': [{'code': 'a', 'version': 'v1'}]},
        'after': {'decision_tables': [{'code': 'a', 'version': 'v2'}]},
    })
    assert status == 200 and body['success'] is True
    assert body['data']['same'] is False
    assert body['data']['changed_sections'][0]['section'] == 'decision_tables'
