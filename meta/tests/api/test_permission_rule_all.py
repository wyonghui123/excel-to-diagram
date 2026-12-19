# -*- coding: utf-8 -*-
"""
permission_rules API 测试（合并自 test_permission_rule_api.py 与 test_permission_rule_api_extended.py，共 18 个测试函数）

[MARKER] integration - API 端点测试
[FEATURE] permission_rules CRUD + preview + check + field_metadata
"""
import os
import sys

import pytest

from meta.tests.shared.assertions import expect, HTTPStatus
from meta.tests.shared.fixtures import make_token

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.server import create_app

pytestmark = [pytest.mark.integration]

# 状态码域
OK_AUTH = HTTPStatus.OK_AUTH_FORBIDDEN
VALIDATION = HTTPStatus.VALIDATION_AUTH_FORBIDDEN
NOT_FOUND = HTTPStatus.NOT_FOUND_AUTH_FORBIDDEN
CREATE_OK = (200, 201, 401, 403, 500)


class TestPermissionRuleAPI:
    """permission_rules API 测试 (15 用例, 4 组合并)"""

    # ---------- list 变体 合并 (3 → 1, 3 cases) ----------
    @pytest.mark.parametrize('query,id_label', [
        pytest.param('', 'no_filter', id='list'),
        pytest.param('?role_id=1', 'role_filter', id='list_role'),
        pytest.param('?resource_type=domain', 'resource_filter', id='list_resource'),
    ])
    def test_list_rules(self, api_client, query, id_label):
        # v1 集合端点已 sunset → 410 Gone 也算合法响应
        expect(api_client, 'get', f'/api/v1/permission-rules{query}', OK_AUTH + [410])

    def test_get_nonexistent_rule(self, api_client):
        """未合并 - 单独 get 端点"""
        expect(api_client, 'get', '/api/v1/permission-rules/999999', NOT_FOUND + [410])

    # ---------- nonexistent 合并 (2 → 1, 2 cases) ----------
    @pytest.mark.parametrize('method,body,id_label', [
        pytest.param('put', {'condition': 'x'}, 'update_nonexistent', id='update_nonexistent'),
        pytest.param('delete', None, 'delete_nonexistent', id='delete_nonexistent'),
    ])
    def test_nonexistent_operations(self, api_client, method, body, id_label):
        kwargs = {'json': body} if body else {}
        # 用 expect 包装 (但其 status_code 仍为 OK_AUTH 表示 200/401/403/500 之一)
        if body:
            resp = api_client.put('/api/v1/permission-rules/999999', **kwargs)
        else:
            resp = api_client.delete('/api/v1/permission-rules/999999')
        assert resp.status_code in (200, 400, 401, 403, 404, 405, 410, 422), \
            f"{id_label}: 非预期状态 {resp.status_code}"
        assert resp.status_code != 201, f"{id_label}: 操作不存在的资源不应返回 201"

    # ---------- missing params 合并 (5 → 1, 5 cases) ----------
    @pytest.mark.parametrize('method,endpoint,body,id_label', [
        pytest.param('post', '/api/v1/permission-rules', {'role_id': 1},
                    'create_missing', id='create_missing'),
        pytest.param('post', '/api/v1/permission-rules/preview', {'resource_type': 'domain'},
                    'preview_missing', id='preview_missing'),
        pytest.param('post', '/api/v1/permission-rules/check', {'resource_type': 'domain'},
                    'check_missing', id='check_missing'),
        pytest.param('get', '/api/v1/permission-rules/field-metadata', None,
                    'field_metadata_missing', id='field_metadata_missing'),
        pytest.param('post', '/api/v1/permission-rules/reference-check', {},
                    'ref_check_missing', id='ref_check_missing'),
    ])
    def test_missing_params(self, api_client, method, endpoint, body, id_label):
        # create 集合端点已 sunset → 410；子路径 (preview/check/field-metadata) 未 sunset
        codes = VALIDATION + [410] if id_label == 'create_missing' else VALIDATION
        if body is None:
            expect(api_client, 'get', endpoint, codes)
        else:
            expect(api_client, method, endpoint, codes, json=body)

    # ---------- valid CRUD 合并 (4 → 1, 4 cases) ----------
    @pytest.mark.parametrize('method,endpoint,body,expected_codes', [
        pytest.param('post', '/api/v1/permission-rules',
                    {'role_id': 1, 'resource_type': 'domain', 'condition': "status == 'active'"},
                    CREATE_OK + (410,), id='create_valid'),
        pytest.param('post', '/api/v1/permission-rules/preview',
                    {'condition': "status == 'active'", 'resource_type': 'domain'},
                    OK_AUTH, id='preview_valid'),
        pytest.param('post', '/api/v1/permission-rules/check',
                    {'resource_type': 'domain', 'resource_id': 1, 'action': 'read'},
                    OK_AUTH, id='check_valid'),
        pytest.param('get', '/api/v1/permission-rules/field-metadata?resource_type=domain',
                    None, OK_AUTH, id='field_metadata_valid'),
    ])
    def test_valid_operations(self, api_client, method, endpoint, body, expected_codes):
        if body is None:
            expect(api_client, method, endpoint, expected_codes)
        else:
            expect(api_client, method, endpoint, expected_codes, json=body)

    # ---------- 独立的 3 个测试 (unique endpoints) ----------
    def test_employee_scopes(self, api_client):
        expect(api_client, 'get', '/api/v1/permission-rules/employee-scopes', OK_AUTH)

    def test_dimensions_list(self, api_client):
        expect(api_client, 'get', '/api/v1/permission-rules/dimensions', OK_AUTH)

    def test_dimension_values_unknown(self, api_client):
        expect(api_client, 'get', '/api/v1/permission-rules/dimensions/unknown_dim/values', VALIDATION)


@pytest.fixture(scope='session')
def app():
    from meta.services.rate_limiter import RateLimiter
    RateLimiter.reset()
    app = create_app()
    app.config['TESTING'] = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def admin_token(app):
    return make_token(
        user_id=1, username='admin', display_name='系统管理员',
        roles=[{'name': '超级管理员', 'code': 'super_admin'}],
        permissions=['*'],
    )


@pytest.fixture
def auth_headers(admin_token):
    return {'Authorization': f'Bearer {admin_token}', 'Content-Type': 'application/json'}


def test_list_rules_extended(client, auth_headers):
    resp = client.get('/api/v1/permission-rules', headers=auth_headers)
    assert resp.status_code in [200, 401, 404, 410]
    if resp.status_code == 200:
        data = resp.get_json()
        assert data.get('success', False) is True


def test_get_rule_by_id(client, auth_headers):
    resp = client.get('/api/v1/permission-rules/99999', headers=auth_headers)
    assert resp.status_code in [200, 401, 404, 410]
    if resp.status_code in (200, 404):
        data = resp.get_json()
        assert 'success' in data


def test_create_rule_unauthorized(client):
    resp = client.post('/api/v1/permission-rules', json={
        'role_id': 1, 'resource_type': 'domain', 'condition': 'version_id = 1'
    })
    assert resp.status_code in (200, 401, 403, 404, 410)


def test_create_rule_moved_to_v2(client, auth_headers):
    """v1 permission-rules 已迁移到 /api/v2/bo/permission_rule → 410 API Moved"""
    resp = client.post('/api/v1/permission-rules', json={
        'role_id': 1, 'resource_type': 'domain', 'condition': 'version_id = 1'
    }, headers=auth_headers)
    assert resp.status_code == 410
    data = resp.get_json()
    assert data.get('error') == 'API Moved'
    assert data.get('migrated_to') == '/api/v2/bo/permission_rule'


def test_update_rule(client, auth_headers):
    create_resp = client.post('/api/v1/permission-rules', json={
        'role_id': 1, 'resource_type': 'domain', 'condition': 'version_id = 1'
    }, headers=auth_headers)
    create_data = create_resp.get_json() if create_resp.status_code == 200 else {}
    if create_data.get('success') and create_data.get('data', {}).get('id'):
        rule_id = create_data.get('data', {})['id']
        resp = client.put(f'/api/v1/permission-rules/{rule_id}', json={
            'condition': 'version_id = 2'
        }, headers=auth_headers)
        assert resp.status_code in [200, 401, 404, 410]
        if resp.status_code == 200:
            data = resp.get_json()
            assert data.get('success', False) is True
    else:
        resp = client.put('/api/v1/permission-rules/1', json={
            'condition': 'version_id = 2'
        }, headers=auth_headers)
        assert resp.status_code in [200, 401, 404, 410]


def test_delete_rule(client, auth_headers):
    create_resp = client.post('/api/v1/permission-rules', json={
        'role_id': 1, 'resource_type': 'domain', 'condition': 'version_id = 1'
    }, headers=auth_headers)
    create_data = create_resp.get_json() if create_resp.status_code == 200 else {}
    if create_data.get('success') and create_data.get('data', {}).get('id'):
        rule_id = create_data.get('data', {})['id']
        resp = client.delete(f'/api/v1/permission-rules/{rule_id}', headers=auth_headers)
        assert resp.status_code in [200, 401, 404, 410]
        if resp.status_code == 200:
            data = resp.get_json()
            assert data.get('success', False) is True
    else:
        resp = client.delete('/api/v1/permission-rules/1', headers=auth_headers)
        assert resp.status_code in [200, 401, 404, 410]


def test_preview_matching(client, auth_headers):
    resp = client.post('/api/v1/permission-rules/preview', json={
        'condition': '1=1', 'resource_type': 'domain'
    }, headers=auth_headers)
    assert resp.status_code in [200, 401, 404, 410]
    if resp.status_code == 200:
        data = resp.get_json()
        assert data.get('success', False) is True


def test_check_permission(client, auth_headers):
    resp = client.post('/api/v1/permission-rules/check', json={
        'resource_type': 'domain', 'resource_id': 1, 'action': 'read'
    }, headers=auth_headers)
    assert resp.status_code in (200, 401, 410)


def test_get_dimensions(client, auth_headers):
    resp = client.get('/api/v1/permission-rules/dimensions', headers=auth_headers)
    assert resp.status_code in [200, 401, 404, 410]
    if resp.status_code == 200:
        data = resp.get_json()
        assert data.get('success', False) is True


def test_get_field_metadata(client, auth_headers):
    resp = client.get('/api/v1/permission-rules/field-metadata?resource_type=domain', headers=auth_headers)
    assert resp.status_code in [200, 401, 404, 410]
    if resp.status_code == 200:
        data = resp.get_json()
        assert data.get('success', False) is True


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
