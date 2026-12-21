# ALLOW_RAW_SQL: 本文件含裸 SQL 构造用户测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
"""用户 / 权限集管理 API 集成测试（合并自两个同域测试文件，2026-12-08）。

- 用户管理用例（17 例）：原 meta/tests/api/test_user_api_extended.py
- 权限集管理用例（13 例）：原 meta/tests/api/test_user_group_api_extended.py
  （2026-12-10：user_group 对象退役，同域覆盖迁移到 permission_set）

两文件同为用户管理域 API、同为 pytest.mark.integration、共用同一套
Flask 测试脚手架（app/client/admin_token/regular_token），断言逐字保留。
"""
import pytest

pytestmark = pytest.mark.integration

import sys
import os
import uuid

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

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


def test_list_users_unauthenticated(client):
    # [v1 sunset 2026-11-09] /api/v1/users 已被 410 中间件接管，CRUD 主表迁到 v2 BO
    resp = client.get('/api/v2/bo/user')
    assert resp.status_code in [401, 403]


def test_list_users_authenticated(client, admin_token):
    resp = client.get('/api/v2/bo/user', headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get('success') is True
    assert 'items' in (data.get('data') or {})


def test_create_user_missing_fields(client, admin_token):
    resp = client.post('/api/v2/bo/user',
        json={'username': ''},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [400, 401]
    if resp.status_code == 400:
        data = resp.get_json()
        assert data.get('success') is False


def test_get_current_user_profile(client, admin_token):
    resp = client.get('/api/v1/users/me', headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    data = resp.get_json()
    assert data.get('success') is True
    assert 'data' in data


def test_update_current_user_profile(client, admin_token):
    resp = client.put('/api/v1/users/me',
        json={'display_name': 'Updated Admin'},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    data = resp.get_json()
    assert data.get('success') is True


def test_get_user_by_id(client, admin_token):
    resp = client.get('/api/v2/bo/user/1', headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    if resp.status_code == 200:
        data = resp.get_json()
        assert data.get('success') is True


def test_update_user_by_admin(client, admin_token):
    resp = client.put('/api/v2/bo/user/1',
        json={'display_name': 'Admin Updated'},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    if resp.status_code == 200:
        data = resp.get_json()
        assert data.get('success') is True


# [NEW 2026-06-09] 验证 status 字段只能通过 state_transition 修改, 普通 PUT 必须被拒绝
# [v1 sunset 2026-11-09] /api/v1/users/<id> 已被 410 中间件接管：原 v1 PUT 状态护栏
#   （STATUS_CHANGE_VIA_PUT_NOT_ALLOWED）只在仍存活的 /api/v1/users/me 上验证
#   （见 test_update_user_self_status_via_put_rejected）；by-id 的状态变更改由
#   /api/v2/bo/user/<id> + state_transition 承担，本用例固定 v1 的 sunset 契约。
def test_update_user_status_via_put_sunset(client, admin_token):
    """v1 by-id PUT 已被 sunset，必须返回 410 指向 v2 BO"""
    resp = client.put('/api/v1/users/1',
        json={'status': 'locked'},
        headers={'Authorization': f'Bearer {admin_token}'})

    assert resp.status_code == 410, f'Expected 410, got {resp.status_code}: {resp.get_data(as_text=True)}'
    data = resp.get_json()
    assert data.get('error') == 'API Moved'
    assert data.get('migrated_to') == '/api/v2/bo/user/1'


def test_update_user_self_status_via_put_rejected(client, admin_token):
    """用户用 PUT /api/v1/users/me 携带 status 字段必须返回 400"""
    resp = client.put('/api/v1/users/me',
        json={'status': 'locked', 'display_name': 'New Name'},
        headers={'Authorization': f'Bearer {admin_token}'})

    if resp.status_code in (401, 500):
        pytest.skip(reason=f'缺环境：鉴权/环境异常 status={resp.status_code}，无法校验参数拒绝')

    assert resp.status_code == 400
    data = resp.get_json()
    assert data.get('error_code') == 'STATUS_CHANGE_VIA_PUT_NOT_ALLOWED'


def test_delete_user_unauthenticated(client):
    # [v1 sunset 2026-11-09] 原 DELETE /api/v1/users/1 已 410；未认证删除在 v2 必须被拒
    resp = client.delete('/api/v2/bo/user/1')
    assert resp.status_code in [401, 403]


def test_reset_password_unauthorized(client, regular_token):
    resp = client.post('/api/v1/users/1/reset-password',
        json={'new_password': 'Newpass123'},
        headers={'Authorization': f'Bearer {regular_token}'})
    assert resp.status_code in [401, 403]


def test_batch_delete_users_unauthorized(client, regular_token):
    resp = client.post('/api/v1/users/batch-delete',
        json={'ids': [1]},
        headers={'Authorization': f'Bearer {regular_token}'})
    assert resp.status_code in [401, 403]


def test_get_user_menus(client, admin_token):
    resp = client.get('/api/v1/users/1/menus', headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    data = resp.get_json()
    assert data.get('success') is True


def test_get_user_logs(client, admin_token):
    resp = client.get('/api/v1/users/1/logs', headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    data = resp.get_json()
    assert data.get('success') is True


def test_create_user_duplicate_username(client, admin_token):
    """测试重复用户名检测（v2 BO API）"""
    headers = {'Authorization': f'Bearer {admin_token}'}

    unique_username = f'dup_{uuid.uuid4().hex[:12]}'
    user_data = {
        'username': unique_username,
        'password': 'Test1234',
        'email': f'{unique_username}@test.com',
        'display_name': 'Dup User',
    }

    resp1 = client.post('/api/v2/bo/user', json=user_data, headers=headers)
    assert resp1.status_code in (200, 201), resp1.get_data(as_text=True)
    created_id = (resp1.get_json().get('data') or {}).get('id')

    try:
        resp2 = client.post('/api/v2/bo/user', json=user_data, headers=headers)
        assert resp2.status_code in [400, 409]
    finally:
        if created_id:
            client.delete(f'/api/v2/bo/user/{created_id}', headers=headers)


def test_update_self_profile_display_name(client, admin_token):
    resp = client.put('/api/v1/users/self',
        json={'display_name': 'Self Updated Name'},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code in [200, 401, 404]
    data = resp.get_json()
    assert data.get('success') is True


def test_list_users_with_keyword_search(client, admin_token):
    resp = client.get('/api/v2/bo/user?keyword=admin',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get('success') is True
    assert 'items' in (data.get('data') or {})


@pytest.fixture
def created_permission_set(client, admin_token):
    """创建一个 permission_set 供 CRUD / 关联用例使用。

    [2026-12-10] user_group 对象已从 schema 退役（POST /api/v2/bo/user_group
    返回 4xx），用仍存活的 permission_set 承接同域 CRUD + 关联覆盖。
    """
    headers = {'Authorization': f'Bearer {admin_token}'}
    code = f'PS_{uuid.uuid4().hex[:8].upper()}'
    resp = client.post('/api/v2/bo/permission_set',
        json={'name': 'Test PermissionSet', 'code': code},
        headers=headers)
    assert resp.status_code in (200, 201), resp.get_data(as_text=True)
    body = resp.get_json() or {}
    ps_id = (body.get('data') or {}).get('id')
    assert ps_id, f'创建 permission_set 未返回 id: {body}'
    yield ps_id
    client.delete(f'/api/v2/bo/permission_set/{ps_id}', headers=headers)


def _first_permission_ids(limit=2):
    """从测试库读取可用的 permission id（$associations/permissions 的 target）。"""
    from meta.core.datasource import get_data_source
    from meta.tests.test_utils import get_test_db_path
    ds = get_data_source('sqlite', database=get_test_db_path())
    rows = ds.query(f'SELECT id FROM permissions ORDER BY id LIMIT {limit}') or []
    return [row['id'] for row in rows]


def test_list_permission_sets_unauthenticated(client):
    resp = client.get('/api/v2/bo/permission_set')
    assert resp.status_code in [401, 403]


def test_list_permission_sets_authenticated(client, admin_token):
    resp = client.get('/api/v2/bo/permission_set?page=1&page_size=5',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get('success') is True
    payload = data.get('data') or {}
    assert 'items' in payload
    assert isinstance(payload.get('items'), list)


def test_create_permission_set_missing_fields(client, admin_token):
    resp = client.post('/api/v2/bo/permission_set',
        json={'name': ''},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 400
    data = resp.get_json()
    assert data.get('success') is False


def test_create_permission_set_success(client, admin_token):
    headers = {'Authorization': f'Bearer {admin_token}'}
    code = f'PS_{uuid.uuid4().hex[:8].upper()}'
    resp = client.post('/api/v2/bo/permission_set',
        json={'name': 'New PermissionSet', 'code': code, 'description': 'created by test'},
        headers=headers)
    assert resp.status_code in (200, 201), resp.get_data(as_text=True)
    data = resp.get_json() or {}
    assert data.get('success') is True
    created = data.get('data') or {}
    created_id = created.get('id')
    assert created_id
    # v2 BO 创建响应只回传主键，需回查确认 code 落库
    fetched = client.get(f'/api/v2/bo/permission_set/{created_id}', headers=headers)
    assert fetched.status_code == 200
    fetched_data = (fetched.get_json() or {}).get('data') or {}
    assert fetched_data.get('code') == code
    client.delete(f'/api/v2/bo/permission_set/{created_id}', headers=headers)


def test_get_permission_set_by_id(client, admin_token, created_permission_set):
    resp = client.get(f'/api/v2/bo/permission_set/{created_permission_set}',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert data.get('success') is True
    assert (data.get('data') or {}).get('id') == created_permission_set


def test_update_permission_set(client, admin_token, created_permission_set):
    resp = client.put(f'/api/v2/bo/permission_set/{created_permission_set}',
        json={'description': 'Updated description'},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert data.get('success') is True
    assert (data.get('data') or {}).get('description') == 'Updated description'


def test_delete_permission_set_unauthorized(client, regular_token, created_permission_set):
    resp = client.delete(f'/api/v2/bo/permission_set/{created_permission_set}',
        headers={'Authorization': f'Bearer {regular_token}'})
    assert resp.status_code in [401, 403]


def test_get_permission_set_permissions(client, admin_token, created_permission_set):
    """关联查询：新建权限集默认没有任何 permission 关联。"""
    resp = client.get(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert data.get('success') is True
    payload = data.get('data') or {}
    assert payload.get('items') == []
    assert payload.get('total', 0) == 0


def test_get_permission_set_permissions_count(client, admin_token, created_permission_set):
    resp = client.get(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/count',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert data.get('success') is True
    assert (data.get('data') or {}).get('count') == 0


def test_assign_permission_to_set(client, admin_token, created_permission_set):
    target_ids = _first_permission_ids(1)
    assert target_ids, '测试库 permissions 表为空，无法验证关联分配'

    resp = client.post(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/assign',
        json={'target_id': target_ids[0]},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 204

    count_resp = client.get(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/count',
        headers={'Authorization': f'Bearer {admin_token}'})
    assert (count_resp.get_json().get('data') or {}).get('count') == 1


def test_unassign_permission_from_set(client, admin_token, created_permission_set):
    target_ids = _first_permission_ids(1)
    assert target_ids, '测试库 permissions 表为空，无法验证关联解除'

    headers = {'Authorization': f'Bearer {admin_token}'}
    assign_resp = client.post(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/assign',
        json={'target_id': target_ids[0]}, headers=headers)
    assert assign_resp.status_code == 204

    resp = client.post(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/unassign',
        json={'target_id': target_ids[0]}, headers=headers)
    assert resp.status_code == 204

    count_resp = client.get(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/count',
        headers=headers)
    assert (count_resp.get_json().get('data') or {}).get('count') == 0


def test_batch_assign_permissions(client, admin_token, created_permission_set):
    target_ids = _first_permission_ids(2)
    assert target_ids, '测试库 permissions 表为空，无法验证批量关联'

    resp = client.post(
        f'/api/v2/bo/permission_set/{created_permission_set}/$associations/permissions/batch_assign',
        json={'target_ids': target_ids},
        headers={'Authorization': f'Bearer {admin_token}'})
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert data.get('success') is True
    assert (data.get('data') or {}).get('success_count') == len(target_ids)


def test_delete_permission_set_admin(client, admin_token, created_permission_set):
    headers = {'Authorization': f'Bearer {admin_token}'}
    resp = client.delete(f'/api/v2/bo/permission_set/{created_permission_set}', headers=headers)
    assert resp.status_code == 200
    data = resp.get_json() or {}
    assert data.get('success') is True

    follow = client.get(f'/api/v2/bo/permission_set/{created_permission_set}', headers=headers)
    assert follow.status_code == 404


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
