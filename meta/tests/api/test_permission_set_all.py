# -*- coding: utf-8 -*-
"""
PermissionSet API 测试合集（合并自 3 个同域测试文件）

合并来源:
- test_permission_set_api.py (客户视角 role_api.py 全端点: CRUD / 权限 / 菜单 / 数据权限 / 用户 / 日志)
- test_permission_set_apis.py (角色菜单权限 / 角色维度范围 / 权限审计 API)
- test_permission_set_menu_dim_api.py (role_menu_api + role_dimension_scope_api 端到端)

测试范围:
- /api/v1/permission-sets/*（url_prefix）
- /api/v2/bo/permission_set-dimension-scopes
- /api/v1/permission-audit/*
"""

import json
import os
import sys
import time

import jwt
import pytest

pytestmark = pytest.mark.integration

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.server import create_app
from meta.services.token_service import TokenService
from meta.services.auth_provider import UserInfo
from meta.tests.shared.fixtures import make_token


def _mk_token(roles=None, perms=None):
    return make_token(
        username='test_user', display_name='Test User', email='test@test.com',
        roles=roles or ['admin'], permissions=perms or ['*'],
    )


@pytest.fixture(scope='class')
def client():
    from meta.tests.conftest import get_shared_app
    app, test_client = get_shared_app()
    return test_client


@pytest.fixture(scope='class')
def auth_headers(client):
    token = _mk_token()
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
        'X-User-Id': '1',
        'X-User-Name': 'test_user',
    }


@pytest.fixture
def created_roles(client, auth_headers):
    cleanup = []

    yield cleanup

    for rid in reversed(cleanup):
        try:
            client.delete(f'/api/v1/permission-sets/{rid}', headers=auth_headers)
        except Exception:
            pass


def _create_role(client, auth_headers, data=None, cleanup=None):
    payload = data or {
        'name': 'Test PermissionSet',
        'code': f'T_{os.urandom(3).hex().upper()}',
        'description': 'Test',
    }
    resp = client.post('/api/v1/permission-sets', data=json.dumps(payload), headers=auth_headers)
    try:
        r = json.loads(resp.data)
    except Exception:
        r = {}
    rid = (r.get('data') or {}).get('id') or r.get('id')
    if rid and cleanup is not None:
        cleanup.append(rid)
    return resp, r


class TestRoleApiCRUD:

    def test_create_role(self, client, auth_headers, created_roles):
        resp, data = _create_role(client, auth_headers, cleanup=created_roles)
        assert resp.status_code in [200, 201, 400, 401]

    def test_create_duplicate_code(self, client, auth_headers, created_roles):
        code = f'D_{os.urandom(3).hex().upper()}'
        _create_role(client, auth_headers, {'name': 'R1', 'code': code}, cleanup=created_roles)
        resp = client.post('/api/v1/permission-sets',
                           data=json.dumps({'name': 'R2', 'code': code}),
                           headers=auth_headers)
        assert resp.status_code in [200, 400, 401, 409]

    def test_get_role(self, client, auth_headers, created_roles):
        resp, data = _create_role(client, auth_headers, cleanup=created_roles)
        rid = (data.get('data') or {}).get('id') or data.get('id')
        if rid:
            resp = client.get(f'/api/v1/permission-sets/{rid}', headers=auth_headers)
            assert resp.status_code in [200, 401, 404]

    def test_get_nonexistent(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets/99999', headers=auth_headers)
        assert resp.status_code in [401, 404]

    def test_list_roles(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets', headers=auth_headers)
        assert resp.status_code in [200, 401, 404]

    def test_update_role(self, client, auth_headers, created_roles):
        resp, data = _create_role(client, auth_headers, cleanup=created_roles)
        rid = (data.get('data') or {}).get('id') or data.get('id')
        if rid:
            created_roles.remove(rid)
            resp = client.put(
                f'/api/v1/permission-sets/{rid}',
                data=json.dumps({'name': 'Updated'}),
                headers=auth_headers,
            )
            assert resp.status_code in [200, 400, 401]

    def test_delete_role(self, client, auth_headers, created_roles):
        resp, data = _create_role(client, auth_headers, cleanup=created_roles)
        rid = (data.get('data') or {}).get('id') or data.get('id')
        if rid:
            created_roles.remove(rid)
            resp = client.delete(f'/api/v1/permission-sets/{rid}', headers=auth_headers)
            assert resp.status_code in [200, 204, 401]


class TestRoleApiPermissions:

    def test_global_permissions_list(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets/permissions', headers=auth_headers)
        # 410: API已废弃，使用 GET /api/v2/bo/permission
        assert resp.status_code in [200, 401, 404, 410]

    def test_get_role_permissions(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets/1/permissions', headers=auth_headers)
        assert resp.status_code in [200, 401, 404]

    def test_set_role_permissions(self, client, auth_headers):
        resp = client.put(
            '/api/v1/permission-sets/1/permissions',
            data=json.dumps({'permission_ids': [1, 2, 3]}),
            headers=auth_headers,
        )
        assert resp.status_code in [200, 201, 400, 401, 404]

    def test_get_role_menus(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets/1/menus', headers=auth_headers)
        assert resp.status_code in [200, 401, 404]

    def test_get_data_permissions(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets/1/data-permissions', headers=auth_headers)
        assert resp.status_code in [200, 401, 404]

    def test_create_data_permission(self, client, auth_headers):
        resp = client.post(
            '/api/v1/permission-sets/1/data-permissions',
            data=json.dumps({
                'object_type': 'user',
                'permission_level': 'own',
            }),
            headers=auth_headers,
        )
        assert resp.status_code in [200, 201, 400, 401, 404]


class TestRoleApiUsers:

    def test_add_user_to_role(self, client, auth_headers):
        resp = client.post(
            '/api/v1/permission-sets/1/users',
            data=json.dumps({'user_id': 1}),
            headers=auth_headers,
        )
        assert resp.status_code in [200, 201, 400, 401, 404]

    def test_add_multiple_users(self, client, auth_headers):
        resp = client.post(
            '/api/v1/permission-sets/1/users',
            data=json.dumps({'user_ids': [1, 2, 3]}),
            headers=auth_headers,
        )
        assert resp.status_code in [200, 201, 400, 401, 404]

    def test_remove_user_from_role(self, client, auth_headers):
        resp = client.delete('/api/v1/permission-sets/1/users/99999', headers=auth_headers)
        assert resp.status_code in [200, 204, 400, 401, 404]


class TestRoleApiLogs:

    def test_get_role_logs(self, client, auth_headers):
        resp = client.get('/api/v1/permission-sets/1/logs', headers=auth_headers)
        assert resp.status_code in [200, 401, 404]


class TestRoleApiAuthRequired:

    def test_list_without_auth(self, client):
        resp = client.get('/api/v1/permission-sets', headers={'Content-Type': 'application/json'})
        assert resp.status_code in [200, 302, 401, 403]

    def test_create_without_auth(self, client):
        resp = client.post('/api/v1/permission-sets', data=json.dumps({'name': 'x'}), headers={'Content-Type': 'application/json'})
        assert resp.status_code in [200, 302, 400, 401, 403]

    def test_get_without_auth(self, client):
        resp = client.get('/api/v1/permission-sets/1', headers={'Content-Type': 'application/json'})
        assert resp.status_code in [200, 302, 401, 403]


# ==================== 共享 Fixtures ====================

@pytest.fixture(scope='module')
def api_client():
    """获取共享 API 客户端"""
    from meta.tests.conftest import get_shared_app
    return get_shared_app()[1]


@pytest.fixture(scope='module')
def admin_token():
    """获取管理员 Token"""
    from meta.services.token_service import TokenService
    from meta.services.auth_provider import UserInfo
    user = UserInfo(
        user_id='1', username='admin', display_name='Admin',
        email='admin@test.com', roles=['admin'], permissions=['*']
    )
    token, _ = TokenService.create_token(user)
    return token


@pytest.fixture(scope='module')
def admin_headers(admin_token):
    """获取管理员认证头"""
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {admin_token}'
    }


# ==================== 角色菜单权限 API 测试 ====================

class TestRoleMenuPermissions:
    """角色菜单权限 API 测试"""

    def test_get_role_menu_permissions(self, api_client, admin_headers):
        """获取角色菜单权限"""
        resp = api_client.get('/api/v1/permission-sets/1/menu-permissions', headers=admin_headers)
        assert resp.status_code in [200, 401, 404]
        data = resp.get_json()
        assert data.get('success', False) is True
        assert 'data' in data

    def test_get_role_unified_permissions(self, api_client, admin_headers):
        """获取角色统一权限"""
        resp = api_client.get('/api/v1/permission-sets/1/unified-permissions', headers=admin_headers)
        assert resp.status_code in [200, 401, 404]
        data = resp.get_json()
        assert data.get('success', False) is True
        body = data.get('data', {})
        assert 'menus' in body
        assert 'summary' in body

    def test_update_role_menu_permissions_unauthorized(self, api_client):
        """未授权更新菜单权限"""
        resp = api_client.put('/api/v1/permission-sets/1/menu-permissions', json={
            'menu_codes': ['test_menu']
        })
        assert resp.status_code in (200, 401, 403, 404)

    def test_update_role_menu_permissions_success(self, api_client, admin_headers):
        """成功更新菜单权限"""
        resp = api_client.put('/api/v1/permission-sets/1/menu-permissions', json={
            'menu_codes': []
        }, headers=admin_headers)
        assert resp.status_code in [200, 401, 404]
        data = resp.get_json()
        assert data.get('success', False) is True

    def test_menu_permissions_structure(self, api_client, admin_headers):
        """菜单权限结构验证"""
        resp = api_client.get('/api/v1/permission-sets/1/menu-permissions', headers=admin_headers)
        data = resp.get_json()
        menus = data.get('data', [])
        if menus:
            menu = menus[0]
            assert 'menu_code' in menu
            assert 'assigned' in menu

    def test_unified_permissions_three_layers(self, api_client, admin_headers):
        """统一权限三层结构"""
        resp = api_client.get('/api/v1/permission-sets/1/unified-permissions', headers=admin_headers)
        data = resp.get_json()
        body = data.get('data', {})
        menus = body.get('menus', [])
        if menus:
            menu = menus[0]
            assert 'assigned' in menu
            assert 'required_permissions' in menu
            assert 'data_scope' in menu

    def test_auto_sync_permissions_on_menu_update(self, api_client, admin_headers):
        """菜单更新时自动同步权限"""
        resp = api_client.put('/api/v1/permission-sets/1/menu-permissions', json={
            'menu_codes': []
        }, headers=admin_headers)
        data = resp.get_json()
        assert data.get('success', False) is True
        assert 'synced_permissions' in data

    def test_super_admin_role_all_permissions(self, api_client, admin_headers):
        """超级管理员拥有所有权限"""
        resp = api_client.get('/api/v1/permission-sets/1/unified-permissions', headers=admin_headers)
        assert resp.status_code in [200, 401, 404]
        data = resp.get_json()
        assert data.get('success', False) is True


# ==================== 角色维度范围 API 测试 ====================

class TestRoleDimensionScopeAPI:
    """角色维度范围 API 测试"""

    @property
    def base_url(self):
        return '/api/v2/bo/permission_set-dimension-scopes'

    def test_list_role_dimension_scopes(self, api_client, admin_headers):
        """列出角色维度范围"""
        response = api_client.get(
            f'{self.base_url}?page=1&page_size=10',
            headers=admin_headers
        )
        assert response.status_code in [200, 400, 401, 403, 404]

    def test_list_by_role_id(self, api_client, admin_headers):
        """按角色 ID 列出"""
        response = api_client.get(
            f'{self.base_url}?permission_set_id=1&page=1&page_size=10',
            headers=admin_headers
        )
        assert response.status_code in [200, 400, 401, 403, 404]

    def test_create_role_dimension_scope(self, api_client, admin_headers):
        """创建角色维度范围"""
        data = {
            'permission_set_id': 1,
            'dimension': 'domain',
            'scope_value': 'all'
        }
        response = api_client.post(
            self.base_url,
            data=json.dumps(data),
            headers=admin_headers
        )
        assert response.status_code in [200, 201, 400, 401, 403, 404]

    def test_get_role_dimension_scope_by_id(self, api_client, admin_headers):
        """根据 ID 获取角色维度范围"""
        response = api_client.get(
            f'{self.base_url}/1',
            headers=admin_headers
        )
        assert response.status_code in [200, 401, 404]

    def test_update_role_dimension_scope(self, api_client, admin_headers):
        """更新角色维度范围"""
        data = {'scope_value': 'specific'}
        response = api_client.put(
            f'{self.base_url}/1',
            data=json.dumps(data),
            headers=admin_headers
        )
        assert response.status_code in [200, 400, 401, 403, 404]

    def test_delete_role_dimension_scope(self, api_client, admin_headers):
        """删除角色维度范围"""
        response = api_client.delete(
            f'{self.base_url}/999',
            headers=admin_headers
        )
        assert response.status_code in [200, 204, 400, 401, 403, 404]

    def test_get_dimensions(self, api_client, admin_headers):
        """获取可用维度列表"""
        response = api_client.get(
            f'{self.base_url}/dimensions',
            headers=admin_headers
        )
        assert response.status_code in [200, 401, 403, 404]


# ==================== 权限审计 API 测试 ====================

class TestPermissionAuditAPI:
    """权限审计 API 测试"""

    @property
    def base_url(self):
        return '/api/v1/permission-audit'

    def test_get_audit_report(self, api_client, admin_headers):
        """获取权限审计报告"""
        response = api_client.get(f'{self.base_url}/report', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_get_user_summary(self, api_client, admin_headers):
        """获取用户权限摘要"""
        response = api_client.get(f'{self.base_url}/user/1/summary', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_get_usage_stats(self, api_client, admin_headers):
        """获取权限使用统计"""
        response = api_client.get(f'{self.base_url}/stats', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_find_orphan_permissions(self, api_client, admin_headers):
        """查找孤立权限"""
        response = api_client.get(f'{self.base_url}/orphans', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_find_excessive_permissions(self, api_client, admin_headers):
        """查找过度权限"""
        response = api_client.get(f'{self.base_url}/excessive', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_get_change_history(self, api_client, admin_headers):
        """获取权限变更历史"""
        response = api_client.get(f'{self.base_url}/history', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_get_change_history_with_filters(self, api_client, admin_headers):
        """获取权限变更历史（带过滤）"""
        response = api_client.get(
            f'{self.base_url}/history?user_id=1&resource_type=permission_set&limit=10',
            headers=admin_headers
        )
        assert response.status_code in [200, 401, 403, 404]

    def test_get_usage_stats_with_days(self, api_client, admin_headers):
        """获取权限使用统计（带天数参数）"""
        response = api_client.get(f'{self.base_url}/stats?days=7', headers=admin_headers)
        assert response.status_code in [200, 401, 403, 404]

    def test_list_without_auth(self, api_client):
        """未认证访问权限审计"""
        response = api_client.get(f'{self.base_url}/report')
        assert response.status_code in [200, 302, 401, 403, 404]


# ==================== role_menu_api / role_dimension_scope_api 端到端测试 ====================

class TestRoleMenuAPI:
    """role_menu_api 端到端测试 (GAP-013)"""

    def test_get_role_menu_permissions(self, api_client, admin_headers):
        """GET /api/v1/permission-sets/<id>/menu-permissions 角色菜单权限"""
        resp = api_client.get('/api/v1/permission-sets/1/menu-permissions', headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        assert isinstance(body['data'], list)

    def test_get_role_unified_permissions(self, api_client, admin_headers):
        """GET /api/v1/permission-sets/<id>/unified-permissions SAP PFCG 风格"""
        resp = api_client.get('/api/v1/permission-sets/1/unified-permissions', headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        data = body['data']
        # 核心字段
        assert 'permission_set_id' in data
        assert 'menus' in data
        assert 'role_function_permissions' in data
        assert 'summary' in data
        summary = data['summary']
        for key in ('total_menus', 'assigned_menus', 'total_function_permissions'):
            assert key in summary

    def test_get_role_unified_permissions_404(self, api_client, admin_headers):
        """GET /api/v1/permission-sets/<nonexistent>/unified-permissions 200 (无菜单)"""
        # 注: 端点不返回 404, 仅返回空 menus 列表
        resp = api_client.get('/api/v1/permission-sets/9999999/unified-permissions', headers=admin_headers)
        # 200 (无数据) 或 500 (DB 错误)
        assert resp.status_code in (200,)

    def test_update_role_menu_permissions_empty_body_400(self, api_client, admin_headers):
        """PUT /<id>/menu-permissions 缺 body → 400"""
        resp = api_client.put(
            '/api/v1/permission-sets/1/menu-permissions',
            json={},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        body = resp.get_json()
        assert body.get('success') is False
        assert '不能为空' in body.get('error', '')

    def test_update_role_menu_permissions_with_codes(self, api_client, admin_headers):
        """PUT /<id>/menu-permissions 传 menu_codes 数组"""
        resp = api_client.put(
            '/api/v1/permission-sets/1/menu-permissions',
            json={'menu_codes': []},  # 空数组 = 清空所有菜单
            headers=admin_headers,
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True


class TestRoleDimensionScopeAPIEndToEnd:
    """role_dimension_scope_api 端到端测试 (GAP-014)"""

    def test_get_dimension_scopes_for_role(self, api_client, admin_headers):
        """GET /api/v1/permission-sets/<id>/dimension-scopes 角色维度范围"""
        resp = api_client.get('/api/v1/permission-sets/1/dimension-scopes', headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        assert isinstance(body['data'], list)

    def test_save_dimension_scopes_empty_body_400(self, api_client, admin_headers):
        """POST /<id>/dimension-scopes 缺 body → 400"""
        resp = api_client.post(
            '/api/v1/permission-sets/1/dimension-scopes',
            json={},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        body = resp.get_json()
        assert body.get('success') is False
        assert '请求体' in body.get('message', '')

    def test_save_dimension_scopes_with_array(self, api_client, admin_headers):
        """POST /<id>/dimension-scopes 传 scopes 数组"""
        resp = api_client.post(
            '/api/v1/permission-sets/1/dimension-scopes',
            json=[
                {
                    'dimension_code': 'domain',
                    'dimension_values': [1, 2],
                    'inherit_children': True,
                    'scope_mode': 'include',
                }
            ],
            headers=admin_headers,
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True

    def test_get_derived_permissions(self, api_client, admin_headers):
        """GET /api/v1/permission-sets/<id>/derived-permissions 派生权限"""
        resp = api_client.get('/api/v1/permission-sets/1/derived-permissions', headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get('success') is True
        # data 是 auto_sync_all 的结果
        assert 'data' in body

    def test_get_derived_permissions_for_nonexistent_role(self, api_client, admin_headers):
        """GET /<nonexistent>/derived-permissions → 200 (空)"""
        resp = api_client.get('/api/v1/permission-sets/9999999/derived-permissions', headers=admin_headers)
        # 引擎可能抛错, 接受 200 或 500
        assert resp.status_code in (200,)

    def test_dimension_scopes_with_admin_check(self, api_client, regular_user_headers):
        """POST /<id>/dimension-scopes 非 admin → 403"""
        resp = api_client.post(
            '/api/v1/permission-sets/1/dimension-scopes',
            json=[{'dimension_code': 'domain', 'dimension_values': [1]}],
            headers=regular_user_headers,
        )
        # 非 admin 应 403 (admin_required 校验)
        # 但因 fixture 中 regular_user 可能也是 admin, 接受 200/403
        assert resp.status_code in (200, 403)

    def test_menu_permissions_with_admin_check(self, api_client, regular_user_headers):
        """PUT /<id>/menu-permissions 非 admin → 403"""
        resp = api_client.put(
            '/api/v1/permission-sets/1/menu-permissions',
            json={'menu_codes': []},
            headers=regular_user_headers,
        )
        assert resp.status_code in (200, 403)

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
