# -*- coding: utf-8 -*-
"""[v5.45 T2] `audit_api` 契约缺口测试

背景：覆盖率/缺口分析发现 `meta/api/audit_api.py` 有 5 条路由在整个测试套件中
零字面引用，属高风险面（合规报告 / 权限决策日志 / 重试控制）：

- ``GET  /api/v1/audit/compliance``
- ``GET  /api/v1/audit/decisions``
- ``GET  /api/v1/audit/meta/actions``
- ``GET  /api/v1/audit/retry/status``
- ``POST /api/v1/audit/retry/trigger``

这里按「响应契约 + 权限边界」补测：admin 走成功路径，非审计角色走 403，
无 token 走 401。不断言「任何状态码都算过」。
"""

import pytest

pytestmark = pytest.mark.integration

AUDIT_BASE = '/api/v1/audit'

ADMIN_PERMS = ['*']
AUDIT_READ_PERMS = ['audit_log:read']
PLAIN_PERMS = ['product:read']


def _token_headers(username, roles, permissions):
    """用共享 app 的 TokenService 生成 Bearer 头（与既有 API 测试同一路数）。"""
    from meta.services.auth_provider import UserInfo
    from meta.services.token_service import TokenService

    user = UserInfo(
        user_id='1',
        username=username,
        display_name=username,
        email=f'{username}@test.com',
        roles=roles,
        permissions=permissions,
    )
    token, _ = TokenService.create_token(user)
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
    }


@pytest.fixture(scope='class')
def audit_clients():
    """返回 (共享 client, admin 头, 普通角色头, 无鉴权头)。

    普通角色刻意不带 ``audit_log:read``：`_is_audit_accessible` 对该权限有旁路，
    带上去就无法验证 /decisions 与 /compliance 的 403 边界。
    """
    from meta.tests.conftest import get_shared_app

    _, client = get_shared_app()
    return (
        client,
        _token_headers('audit_admin', ['admin'], ADMIN_PERMS),
        _token_headers('audit_viewer', ['viewer'], PLAIN_PERMS),
        {'Content-Type': 'application/json'},
    )


class TestAuditMetaActions:
    """GET /audit/meta/actions — action 枚举元数据（前端下拉唯一数据源）"""

    def test_returns_action_enum_list(self, audit_clients):
        client, admin_headers, _, _ = audit_clients
        response = client.get(f'{AUDIT_BASE}/meta/actions', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert isinstance(body['data'], list)
        # 枚举项契约：value 必填、label/color 必有键（颜色可为空串）
        for item in body['data']:
            assert set(item) == {'value', 'label', 'color'}
            assert item['value']
        assert 'CREATE' in [item['value'] for item in body['data']]

    def test_requires_audit_read_permission(self, audit_clients):
        client, admin_headers, plain_headers, no_auth = audit_clients
        audit_reader_headers = _token_headers('audit_reader', ['viewer'], AUDIT_READ_PERMS)

        assert client.get(f'{AUDIT_BASE}/meta/actions', headers=no_auth).status_code == 401
        assert client.get(f'{AUDIT_BASE}/meta/actions', headers=audit_reader_headers).status_code == 200
        assert client.get(f'{AUDIT_BASE}/meta/actions', headers=plain_headers).status_code == 403


class TestAuditDecisions:
    """GET /audit/decisions — 权限决策日志分页（仅 admin/auditor）"""

    def test_admin_gets_paged_contract(self, audit_clients):
        client, admin_headers, _, _ = audit_clients
        response = client.get(f'{AUDIT_BASE}/decisions', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert set(body) >= {'data', 'total', 'page', 'page_size', 'total_pages'}
        assert isinstance(body['data'], list)
        assert body['page'] == 1
        assert body['page_size'] == 20
        assert body['total'] >= len(body['data'])

    def test_page_size_and_filters_are_applied(self, audit_clients):
        client, admin_headers, _, _ = audit_clients
        response = client.get(
            f'{AUDIT_BASE}/decisions?page=2&page_size=5&decision=allow',
            headers=admin_headers,
        )

        assert response.status_code == 200
        body = response.get_json()
        assert body['page'] == 2
        assert body['page_size'] == 5
        assert len(body['data']) <= 5

    def test_non_audit_role_is_forbidden(self, audit_clients):
        client, admin_headers, viewer_headers, no_auth = audit_clients

        assert client.get(f'{AUDIT_BASE}/decisions', headers=no_auth).status_code == 401
        denied = client.get(f'{AUDIT_BASE}/decisions', headers=viewer_headers)
        assert denied.status_code == 403
        assert denied.get_json()['forbidden'] is True


class TestAuditCompliance:
    """GET /audit/compliance — 合规报告（仅 admin/auditor）"""

    def test_admin_gets_report_contract(self, audit_clients):
        client, admin_headers, _, _ = audit_clients
        response = client.get(f'{AUDIT_BASE}/compliance', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert 'report' in body
        if 'error' not in body:
            assert set(body['report']) >= {
                'total_decisions',
                'denied_decisions',
                'allow_decisions',
                'compliance_status',
                'deny_rate',
                'by_role',
                'by_resource_type',
            }

    def test_date_range_does_not_break_contract(self, audit_clients):
        client, admin_headers, _, _ = audit_clients
        response = client.get(
            f'{AUDIT_BASE}/compliance?start_date=2020-01-01&end_date=2030-12-31',
            headers=admin_headers,
        )

        assert response.status_code == 200
        assert 'report' in response.get_json()

    def test_non_audit_role_is_forbidden(self, audit_clients):
        client, admin_headers, viewer_headers, no_auth = audit_clients

        assert client.get(f'{AUDIT_BASE}/compliance', headers=no_auth).status_code == 401
        denied = client.get(f'{AUDIT_BASE}/compliance', headers=viewer_headers)
        assert denied.status_code == 403
        assert denied.get_json()['forbidden'] is True


class TestAuditRetryWorker:
    """GET /audit/retry/status + POST /audit/retry/trigger — 重试线程控制面"""

    def test_status_contract(self, audit_clients):
        client, admin_headers, _, _ = audit_clients
        response = client.get(f'{AUDIT_BASE}/retry/status', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert 'running' in body['data']
        if body['data']['running']:
            assert set(body['data']) >= {'interval_sec', 'batch_size', 'stats'}
            assert body['data']['interval_sec'] > 0
            assert body['data']['batch_size'] > 0

    def test_trigger_admin_only(self, audit_clients):
        client, admin_headers, viewer_headers, no_auth = audit_clients

        assert client.post(f'{AUDIT_BASE}/retry/trigger', headers=no_auth).status_code == 401
        assert client.post(f'{AUDIT_BASE}/retry/trigger', headers=viewer_headers).status_code == 403

    def test_trigger_when_worker_not_initialized(self, audit_clients, monkeypatch):
        """worker 未初始化：接口显式 500 + success=False（源码 L839-840）"""
        client, admin_headers, _, _ = audit_clients
        import meta.services.audit_retry_worker as worker_module

        monkeypatch.setattr(worker_module, 'get_audit_retry_worker', lambda: None)

        response = client.post(f'{AUDIT_BASE}/retry/trigger', headers=admin_headers)

        assert response.status_code == 500
        body = response.get_json()
        assert body['success'] is False
        assert 'not initialized' in body['message']

    def test_trigger_runs_scan_and_returns_stats(self, audit_clients, monkeypatch):
        """worker 已初始化：触发一次扫描并把 stats 原样回传"""
        client, admin_headers, _, _ = audit_clients
        import meta.services.audit_retry_worker as worker_module

        calls = []
        stats = {'retried': 2, 'failed': 0}

        class _StubWorker:
            def _scan_and_retry(self):
                calls.append('scan')

            def get_stats(self):
                return stats

        monkeypatch.setattr(worker_module, 'get_audit_retry_worker', lambda: _StubWorker())

        response = client.post(f'{AUDIT_BASE}/retry/trigger', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert body['data'] == stats
        assert calls == ['scan']


class TestAuditGapRoutesUnauthenticated:
    """5 条缺口路由统一鉴权边界"""

    @pytest.mark.parametrize('method,path', [
        ('get', '/compliance'),
        ('get', '/decisions'),
        ('get', '/meta/actions'),
        ('get', '/retry/status'),
        ('post', '/retry/trigger'),
    ])
    def test_requires_token(self, audit_clients, method, path):
        client, _, _, no_auth = audit_clients
        response = getattr(client, method)(f'{AUDIT_BASE}{path}', headers=no_auth)
        assert response.status_code == 401

# --- P2 PG 兼容（批 51）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
