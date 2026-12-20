# -*- coding: utf-8 -*-
"""[v5.45 T3] 角色权限体检端点契约测试

覆盖率缺口复核（2026-12-13）：静态索引把 ``/api/v1/permission-sets/*`` 判为
"零字面引用"，复核发现 ``meta/tests/api/test_permission_set_all.py`` 已覆盖
menu-permissions / unified-permissions 的成功路径与 401/400 边界，因此本文件
**不重复**这些用例，只补真正的缺口：

- ``GET  /api/v1/permission-sets/<id>/permission-audit``（admin_required）
- ``POST /api/v1/permission-sets/<id>/permission-audit/cleanup``（admin_required）

这两条路由此前在生产侧也不可用：端点内惰性导入的
``meta.services.role_consistency_audit`` 已改名为
``meta.services.permission_set_consistency_audit``，导入失败被兜底成 500，
前端 P02 ``permissionService.js`` 的"权限体检 / 一键清理"因此不可用。
本轮修正 import 后，这里锁死修复后的契约：200 结构 / 403 管理员边界 /
401 未登录边界；并补一条 PUT menu-permissions 的**精确** 403
（既有用例用 ``in (200, 403)`` 兜底，无法证明管理员边界生效）。

数据安全：写路径一律使用不存在的 ``permission_set_id``，只验证契约，
不改动真实角色的菜单/权限配置。
"""

import pytest

pytestmark = pytest.mark.integration

BASE = '/api/v1/permission-sets'

ADMIN_PERMS = ['*']
PLAIN_PERMS = ['user:read']

MISSING_ID = 9999999


def _token_headers(username, roles, permissions):
    """用共享 app 的 TokenService 生成 Bearer 头（与 test_audit_api_contract 同路数）。"""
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
def menu_clients():
    """返回 (共享 client, admin 头, 普通角色头, 无鉴权头)。"""
    from meta.tests.conftest import get_shared_app

    _, client = get_shared_app()
    return (
        client,
        _token_headers('menu_admin', ['admin'], ADMIN_PERMS),
        _token_headers('menu_viewer', ['viewer'], PLAIN_PERMS),
        {'Content-Type': 'application/json'},
    )


class TestPermissionAuditReport:
    """GET /<id>/permission-audit — 6 项一致性体检报告"""

    def test_admin_gets_report_contract(self, menu_clients):
        client, admin_headers, _, _ = menu_clients
        response = client.get(f'{BASE}/1/permission-audit', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True

        data = body['data']
        assert {'ok', 'permission_set_id', 'issues', 'summary'} <= set(data)
        assert data['permission_set_id'] == 1
        assert isinstance(data['issues'], list)
        # 每个 issue 都必须是可渲染的结构（前端按 severity 分组展示）
        for issue in data['issues']:
            assert {'check', 'severity', 'title', 'description', 'count', 'items'} <= set(issue)
            assert issue['severity'] in ('error', 'warning', 'info')
            assert issue['count'] == len(issue['items'])

        summary = data['summary']
        assert {'total_issues', 'errors', 'warnings', 'infos', 'has_super'} <= set(summary)
        assert summary['total_issues'] >= len(data['issues'])

    def test_unknown_permission_set_returns_empty_report(self, menu_clients):
        """不存在的权限集：不 500，返回空问题清单（体检对空角色是安全的）。"""
        client, admin_headers, _, _ = menu_clients
        response = client.get(f'{BASE}/{MISSING_ID}/permission-audit', headers=admin_headers)

        assert response.status_code == 200
        data = response.get_json()['data']
        assert data['permission_set_id'] == MISSING_ID
        assert data['issues'] == []

    def test_plain_role_is_forbidden(self, menu_clients):
        client, _, plain_headers, _ = menu_clients
        response = client.get(f'{BASE}/1/permission-audit', headers=plain_headers)

        assert response.status_code == 403
        body = response.get_json()
        assert body['success'] is False
        assert '管理员' in body['message']

    def test_missing_token_is_unauthorized(self, menu_clients):
        client, _, _, no_auth = menu_clients
        response = client.get(f'{BASE}/1/permission-audit', headers=no_auth)

        assert response.status_code == 401


class TestPermissionAuditCleanup:
    """POST /<id>/permission-audit/cleanup — 残留排除记录清理"""

    def test_cleanup_on_unknown_permission_set_is_noop(self, menu_clients):
        client, admin_headers, _, _ = menu_clients
        response = client.post(f'{BASE}/{MISSING_ID}/permission-audit/cleanup', headers=admin_headers)

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True

        data = body['data']
        assert {'deleted_orphan_perms', 'deleted_residual_excludes', 'deleted_count'} <= set(data)
        # [安全边界] 授权行一律不自动删除，字段固定为空列表
        assert data['deleted_orphan_perms'] == []
        assert data['deleted_residual_excludes'] == []
        assert data['deleted_count'] == 0

    def test_plain_role_is_forbidden(self, menu_clients):
        client, _, plain_headers, _ = menu_clients
        response = client.post(f'{BASE}/1/permission-audit/cleanup', headers=plain_headers)

        assert response.status_code == 403
        assert response.get_json()['success'] is False

    def test_missing_token_is_unauthorized(self, menu_clients):
        client, _, _, no_auth = menu_clients
        response = client.post(f'{BASE}/1/permission-audit/cleanup', headers=no_auth)

        assert response.status_code == 401


class TestPutMenuPermissionsAdminBoundary:
    """PUT /<id>/menu-permissions — 精确的 401/403 边界（成功路径见既有 file）"""

    def test_plain_role_is_forbidden(self, menu_clients):
        client, _, plain_headers, _ = menu_clients
        response = client.put(
            f'{BASE}/{MISSING_ID}/menu-permissions',
            json={'menu_codes': []},
            headers=plain_headers,
        )

        assert response.status_code == 403
        assert response.get_json()['success'] is False

    def test_missing_token_is_unauthorized(self, menu_clients):
        client, _, _, no_auth = menu_clients
        response = client.put(
            f'{BASE}/{MISSING_ID}/menu-permissions',
            json={'menu_codes': []},
            headers=no_auth,
        )

        assert response.status_code == 401


# --- P2 PG 兼容（批 52）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
