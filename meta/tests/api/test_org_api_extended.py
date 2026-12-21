import pytest

pytestmark = pytest.mark.integration

import sys
import os
import uuid

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

import pytest
from meta.server import create_app
from meta.tests.shared.fixtures import make_token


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
def regular_token():
    return make_token(
        user_id=9999, username='regular_user', display_name='Regular User',
        roles=['viewer'], permissions=['user:read'],
    )


@pytest.fixture
def created_group(client, admin_token):
    headers = {'Authorization': f'Bearer {admin_token}'}
    code = f'grp_{uuid.uuid4().hex[:8]}'
    # v1.4 P8 Sunset: POST /api/v1/orgs 已废弃, 使用 v2 API
    resp = client.post('/api/v2/bo/org',
        json={'name': 'Test Group', 'code': code},
        headers=headers)
    if resp.status_code not in (200, 201):
        return None
    data = resp.get_json()
    if not data:
        return None
    group_id = data.get('data', {}).get('id') if isinstance(data, dict) else None
    return group_id


def test_get_user_groups_unauthenticated(client):
    resp = client.get('/api/v1/orgs')
    assert resp.status_code == 401


def test_get_user_groups_authenticated(client, admin_token):
    resp = client.get('/api/v1/orgs',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get('success') is True


def test_create_user_group_missing_fields(client, admin_token):
    # v1.4 P8 Sunset: v1 创建入口已移除, 校验逻辑走 v2
    resp = client.post('/api/v2/bo/org',
        json={'name': ''},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 400
    data = resp.get_json()
    assert data.get('success') is False


def test_create_user_group_success(client, admin_token):
    # v1.4 P8 Sunset: v1 创建入口已移除, 使用 v2 API
    code = f'new_{uuid.uuid4().hex[:8]}'
    headers = {'Authorization': f'Bearer {admin_token}'}
    resp = client.post('/api/v2/bo/org',
        json={'name': 'New Group', 'code': code},
        headers=headers)
    assert resp.status_code in (200, 201)
    data = resp.get_json()
    assert data.get('success') is True
    group_id = (data.get('data') or {}).get('id')
    if group_id:
        client.delete(f'/api/v2/bo/org/{group_id}', headers=headers)


def test_get_user_group_by_id(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    # v1.4 P8 Sunset: GET /api/v1/orgs/{id} 已废弃, 使用 v2 API
    resp = client.get(f'/api/v2/bo/org/{created_group}',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


def test_update_user_group(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    # v1.4 P8 Sunset: PUT /api/v1/orgs/{id} 已废弃, 使用 v2 API
    resp = client.put(f'/api/v2/bo/org/{created_group}',
        json={'description': 'Updated description'},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


def test_delete_user_group_unauthorized(client, regular_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    # v1.4 P8 Sunset: DELETE /api/v1/orgs/{id} 已废弃, 使用 v2 API
    resp = client.delete(f'/api/v2/bo/org/{created_group}',
        headers={'Authorization': f'Bearer {regular_token}'})
    assert resp.status_code == 403


def test_get_group_members(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    resp = client.get(f'/api/v1/orgs/{created_group}/members',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


def test_set_group_members(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    resp = client.put(f'/api/v1/orgs/{created_group}/members',
        json={'user_ids': [1]},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


def test_remove_group_member(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    headers = {'Authorization': f'Bearer {admin_token}'}
    client.put(f'/api/v1/orgs/{created_group}/members',
        json={'user_ids': [1]},
        headers=headers)
    resp = client.delete(f'/api/v1/orgs/{created_group}/members/1',
        headers=headers)
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


def test_get_group_roles(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    resp = client.get(f'/api/v1/orgs/{created_group}/roles',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


def test_set_group_roles(client, admin_token, created_group):
    if created_group is None:
        pytest.skip('Group creation failed')
    # /orgs/<id>/roles 仅保留 GET/POST, PUT 已移除 (405)
    resp = client.post(f'/api/v1/orgs/{created_group}/roles',
        json={'permission_set_ids': []},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert (data or {}).get('success') is True


# --- P2 PG 兼容（批 62）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
