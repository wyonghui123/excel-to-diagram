# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: [D14-05] 造数需要直接写入 PUBLIC/INTERNAL 两条 case_message（服务层写入会强制首响联动），再用通用 BO 接口验证行级可见性
"""[D14-05] case_message 内部备注的行级读面过滤（通用 BO 接口）。

依据: docs/specs/spec-bo-generalization-p8-2026-12-12.md §18.3
      内部备注（visibility=INTERNAL）仅持 `case_message:read_internal` 可见；
      仅有 `case_message:read` 的账号在通用 BO 列表/详情都不得看到。
"""
import json
import os

import pytest

pytestmark = pytest.mark.integration


def _headers(permissions, user_id='1'):
    from meta.tests.shared.fixtures import make_token
    token = make_token(
        user_id=user_id, username='vis_user', display_name='Vis User',
        # 角色用 admin 以通过数据维度作用域，功能权限只用传入的 permissions 精确控制
        roles=[{'name': 'admin', 'code': 'admin'}],
        permissions=permissions,
    )
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
    }


@pytest.fixture(scope='module')
def shared():
    from meta.tests.conftest import get_shared_app
    return get_shared_app()


@pytest.fixture(scope='module')
def admin_headers():
    return _headers(['*'])


@pytest.fixture(scope='module')
def reader_headers():
    return _headers(['case_message:read', 'case:read'])


@pytest.fixture(scope='module')
def reader_detail_headers():
    # 隔离 user_id 避开共享库里 admin 用户的数据维度作用域，单条读只验证行级可见性
    return _headers(['case_message:read', 'case:read'], user_id='987654')


@pytest.fixture(scope='module')
def internal_detail_headers():
    return _headers(
        ['case_message:read', 'case:read', 'case_message:read_internal'],
        user_id='987654',
    )


@pytest.fixture(scope='module')
def internal_reader_headers():
    return _headers([
        'case_message:read', 'case:read', 'case_message:read_internal',
    ])


@pytest.fixture(scope='module')
def rows(shared):
    from meta.api.bo import common as bo_common
    case_id = 900000 + int(os.urandom(2).hex(), 16)
    ds = bo_common._get_data_source()
    marker = os.urandom(3).hex()
    ids = {}
    for visibility in ('PUBLIC', 'INTERNAL'):
        cur = ds.execute(
            'INSERT INTO case_messages '
            '(case_id, visibility, direction, body, tenant_id) '
            'VALUES (?, ?, ?, ?, ?)',
            [case_id, visibility, 'AGENT',
             f'_d14_05_{visibility}_{marker}', 1],
        )
        ids[visibility] = cur.lastrowid
    ds.commit()
    yield {'case_id': case_id, 'ids': ids, 'marker': marker, 'ds': ds}
    conn = getattr(ds, 'conn', None)
    if conn is not None:
        conn.execute("DELETE FROM case_messages WHERE case_id = ?", (case_id,))
        conn.commit()


def _list_ids(client, headers, case_id):
    resp = client.get(
        f'/api/v2/bo/case_message?case_id={case_id}&page=1&page_size=50',
        headers=headers,
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)[:300]
    body = json.loads(resp.data)
    items = (body.get('data') or {}).get('items') or []
    return {item.get('id'): item for item in items}


def test_admin_sees_internal(shared, admin_headers, rows):
    app, client = shared
    items = _list_ids(client, admin_headers, rows['case_id'])
    assert rows['ids']['PUBLIC'] in items
    assert rows['ids']['INTERNAL'] in items


def test_reader_without_internal_permission_hidden_in_list(
    shared, reader_headers, rows,
):
    app, client = shared
    items = _list_ids(client, reader_headers, rows['case_id'])
    assert rows['ids']['PUBLIC'] in items
    assert rows['ids']['INTERNAL'] not in items


def test_reader_without_internal_permission_detail_is_404(
    shared, reader_detail_headers, rows,
):
    app, client = shared
    ok_resp = client.get(
        f"/api/v2/bo/case_message/{rows['ids']['PUBLIC']}",
        headers=reader_detail_headers,
    )
    assert ok_resp.status_code == 200
    denied_resp = client.get(
        f"/api/v2/bo/case_message/{rows['ids']['INTERNAL']}",
        headers=reader_detail_headers,
    )
    assert denied_resp.status_code == 404


def test_reader_with_internal_permission_sees_internal(
    shared, internal_reader_headers, rows,
):
    app, client = shared
    items = _list_ids(client, internal_reader_headers, rows['case_id'])
    assert rows['ids']['INTERNAL'] in items


def test_reader_with_internal_permission_detail_allowed(
    shared, internal_detail_headers, rows,
):
    app, client = shared
    resp = client.get(
        f"/api/v2/bo/case_message/{rows['ids']['INTERNAL']}",
        headers=internal_detail_headers,
    )
    assert resp.status_code == 200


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
