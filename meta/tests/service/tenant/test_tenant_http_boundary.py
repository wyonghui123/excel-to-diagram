# -*- coding: utf-8 -*-
"""HTTP 层跨租户边界回归（B14）。

双租户数据（tenant 1 / tenant 2），覆盖 5 个 top 读/写 HTTP 入口：
  1. 销售订单  BO API /api/v2/bo/sales_order/<id> 与列表
  2. 履约单    /api/v1/fulfillment-orders/<id>/orchestration
  3. 工单      /api/v1/work-orders/<id>/hold
  4. 取号      /api/v2/meta/number-sequences
  5. 附件      /api/v1/attachments/<id>/content 与列表

口径：租户 A 不得读到租户 B 的资源（404 / 既有 NOT_FOUND 语义），列表不得泄漏。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit

TENANT_A = 1
TENANT_B = 2

_TOKEN_A = 'tok-tenant-a'
_TOKEN_B = 'tok-tenant-b'

_USERS = {
    _TOKEN_A: {
        'user_id': 9001,
        'username': 'tenant_a_admin',
        'display_name': 'Tenant A Admin',
        'roles': ['admin'],
        'permissions': ['*'],
        'tenant_id': TENANT_A,
    },
    _TOKEN_B: {
        'user_id': 9002,
        'username': 'tenant_b_admin',
        'display_name': 'Tenant B Admin',
        'roles': ['admin'],
        'permissions': ['*'],
        'tenant_id': TENANT_B,
    },
}


def _headers(token: str) -> dict:
    return {'Authorization': f'Bearer {token}'}


@pytest.fixture
def fake_auth(monkeypatch):
    """绕过真实 JWT 校验，返回带 tenant_id 的管理员用户。"""
    from meta.services import auth_middleware

    def _verify(token, *args, **kwargs):
        return _USERS.get(token)

    monkeypatch.setattr(auth_middleware.TokenService, 'verify_token',
                        staticmethod(_verify))
    monkeypatch.setattr(auth_middleware.token_blacklist_service, 'is_blacklisted',
                        lambda *a, **k: False)
    monkeypatch.setattr(auth_middleware, 'evaluate_code', lambda *a, **k: True)
    return _USERS


def _build_app(*blueprints):
    from flask import Flask, g

    app = Flask(__name__)
    app.config['TESTING'] = True
    for bp in blueprints:
        app.register_blueprint(bp)

    @app.before_request
    def _bind_tenant():
        from meta.services import auth_middleware

        token = auth_middleware._extract_token()
        info = _USERS.get(token)
        if info and info.get('tenant_id') is not None:
            g.tenant_id = int(info['tenant_id'])

    return app


def _extract_rows(resp):
    """兼容 ok(...) 包装：返回 data 里的列表或 items/sequences 列表。"""
    body = resp.get_json() or {}
    if isinstance(body.get('success'), bool) and not body.get('success'):
        return []
    data = body.get('data', body)
    if isinstance(data, dict):
        for key in ('items', 'list', 'records', 'rows',
                    'sequences', 'attachments'):
            value = data.get(key)
            if isinstance(value, list):
                return value
        return []
    return data if isinstance(data, list) else []


def _seed_sales_orders(db):
    from meta.tests.factories._raw_sql_bridge import insert

    insert(db.conn, 'sales_orders', rows=[
        {'id': 1, 'order_no': 'SO-T1', 'document_type_id': 1,
         'order_date': '2026-01-01', 'customer_account_id': 1, 'org_id': 1,
         'sales_org_id': 1, 'currency_id': 1, 'status': 'draft',
         'tenant_id': TENANT_A},
        {'id': 2, 'order_no': 'SO-T2', 'document_type_id': 1,
         'order_date': '2026-01-01', 'customer_account_id': 1, 'org_id': 1,
         'sales_org_id': 1, 'currency_id': 1, 'status': 'draft',
         'tenant_id': TENANT_B},
    ])
    db.conn.commit()


# ─── 1. 销售订单（BO 通用 API） ──────────────────────────────────────────


@pytest.fixture
def bo_app(db, monkeypatch, fake_auth):
    """轻量 BO app：真实 bo_bp + 绑定 db.ds 的 BOFramework。"""
    from meta.api.bo.blueprints import bo_bp
    from meta.api.bo import common as bo_common
    from meta.api.bo import crud as bo_crud  # noqa: F401  确保路由已注册
    from meta.core.bo_framework import BOFramework
    from meta.core.db_config_detector import detect_runtime_config
    from meta.core.interceptors.context_interceptor import ContextInterceptor
    from meta.core.interceptors.persistence_interceptor import PersistenceInterceptor
    from meta.core.interceptors.tenant_isolation_interceptor import (
        TenantIsolationInterceptor,
    )

    detect_runtime_config(db.path)
    framework = BOFramework(db.ds)
    framework.register_interceptor(ContextInterceptor())
    framework.register_interceptor(TenantIsolationInterceptor())
    framework.register_interceptor(PersistenceInterceptor())
    monkeypatch.setattr(bo_common, 'bo_framework', framework)
    monkeypatch.setattr(bo_common, '_data_source', db.ds)
    app = _build_app(bo_bp)
    return app.test_client()


def test_sales_order_cross_tenant_read_404(bo_app, db):
    _seed_sales_orders(db)

    own = bo_app.get('/api/v2/bo/sales_order/1', headers=_headers(_TOKEN_A))
    assert own.status_code == 200, own.get_data(as_text=True)

    cross = bo_app.get('/api/v2/bo/sales_order/2', headers=_headers(_TOKEN_A))
    assert cross.status_code == 404, cross.get_data(as_text=True)


def test_sales_order_list_not_leaking(bo_app, db):
    _seed_sales_orders(db)

    resp = bo_app.get('/api/v2/bo/sales_order?page=1&page_size=50',
                      headers=_headers(_TOKEN_A))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    rows = _extract_rows(resp)
    ids = {row.get('id') for row in rows if isinstance(row, dict)}
    assert 1 in ids
    assert 2 not in ids


def test_sales_order_cross_tenant_write_rejected(bo_app, db):
    _seed_sales_orders(db)

    resp = bo_app.put('/api/v2/bo/sales_order/2',
                      json={'customer_po_no': 'HACK'},
                      headers=_headers(_TOKEN_A))
    assert resp.status_code in (403, 404), resp.get_data(as_text=True)
    row = db.conn.execute(
        'SELECT customer_po_no FROM sales_orders WHERE id = 2').fetchone()
    assert row['customer_po_no'] in (None, '')


# ─── 2. 履约单编排 ───────────────────────────────────────────────────────


def _seed_fulfillment_orders(db):
    from meta.tests.factories._raw_sql_bridge import insert

    insert(db.conn, 'fulfillment_orders', rows=[
        {'id': 11, 'fulfillment_no': 'FO-T1', 'order_id': 1,
         'fulfillment_type': 'delivery', 'status': 'planned',
         'tenant_id': TENANT_A},
        {'id': 12, 'fulfillment_no': 'FO-T2', 'order_id': 2,
         'fulfillment_type': 'delivery', 'status': 'planned',
         'tenant_id': TENANT_B},
    ])
    db.conn.commit()


@pytest.fixture
def fulfillment_app(db, fake_auth):
    from meta.api.fulfillment_orchestration_api import (
        fulfillment_orchestration_bp,
        init_service,
    )

    init_service(db.ds)
    return _build_app(fulfillment_orchestration_bp).test_client()


def test_fulfillment_order_cross_tenant_read_404(fulfillment_app, db):
    _seed_fulfillment_orders(db)

    own = fulfillment_app.get(
        '/api/v1/fulfillment-orders/11/orchestration',
        headers=_headers(_TOKEN_A))
    assert own.status_code == 200, own.get_data(as_text=True)

    cross = fulfillment_app.get(
        '/api/v1/fulfillment-orders/12/orchestration',
        headers=_headers(_TOKEN_A))
    assert cross.status_code == 404, cross.get_data(as_text=True)
    assert (cross.get_json() or {}).get('code') == 'FULFILLMENT_ORDER_NOT_FOUND'


def test_fulfillment_order_cross_tenant_write_404(fulfillment_app, db):
    _seed_fulfillment_orders(db)

    resp = fulfillment_app.post(
        '/api/v1/fulfillment-orders/12/orchestration/retry',
        headers=_headers(_TOKEN_A))
    assert resp.status_code == 404, resp.get_data(as_text=True)
    assert (resp.get_json() or {}).get('code') == 'FULFILLMENT_ORDER_NOT_FOUND'


# ─── 3. 工单执行 ─────────────────────────────────────────────────────────


def _seed_work_orders(db):
    from meta.tests.factories._raw_sql_bridge import insert

    insert(db.conn, 'work_orders', rows=[
        {'id': 101, 'work_order_no': 'WO-T1', 'order_type': 'service',
         'status': 'In Progress', 'execution_mode': 'internal',
         'tenant_id': TENANT_A},
        {'id': 102, 'work_order_no': 'WO-T2', 'order_type': 'service',
         'status': 'In Progress', 'execution_mode': 'internal',
         'tenant_id': TENANT_B},
    ])
    db.conn.commit()


@pytest.fixture
def work_order_app(db, fake_auth):
    from meta.api.work_order_api import init_service, work_order_bp

    init_service(db.ds)
    return _build_app(work_order_bp).test_client()


def test_work_order_cross_tenant_write_404(work_order_app, db):
    _seed_work_orders(db)

    resp = work_order_app.post('/api/v1/work-orders/102/hold',
                               json={'note': 'cross'},
                               headers=_headers(_TOKEN_A))
    assert resp.status_code == 404, resp.get_data(as_text=True)
    assert (resp.get_json() or {}).get('code') == 'ST_NOT_FOUND'


def test_work_order_cross_tenant_blockers_404(work_order_app, db):
    _seed_work_orders(db)

    resp = work_order_app.get('/api/v1/work-orders/102/close-blockers',
                              headers=_headers(_TOKEN_A))
    assert resp.status_code == 404, resp.get_data(as_text=True)


def test_work_order_own_tenant_can_hold(work_order_app, db):
    _seed_work_orders(db)

    resp = work_order_app.post('/api/v1/work-orders/101/hold',
                               json={'note': 'own'},
                               headers=_headers(_TOKEN_A))
    assert resp.status_code == 200, resp.get_data(as_text=True)


# ─── 4. 取号（编号序列） ─────────────────────────────────────────────────


def _seed_number_sequences(db):
    from meta.tests.factories._raw_sql_bridge import insert

    db.conn.execute(
        'CREATE TABLE IF NOT EXISTS _sequences ('
        '  sequence_name TEXT PRIMARY KEY,'
        '  current_value INTEGER NOT NULL DEFAULT 0,'
        '  updated_at TEXT'
        ')')
    insert(db.conn, 'number_sequences', rows=[
        {'id': 9101, 'code': 'B14-SO-T1', 'name': '序列 B14-SO-T1',
         'pattern': 'B14-SO-T1-{YYYYMMDD}-{seq:4}', 'start_value': 1,
         'on_exhaust': 'error', 'status': 'active', 'tenant_id': TENANT_A},
        {'id': 9102, 'code': 'B14-SO-T2', 'name': '序列 B14-SO-T2',
         'pattern': 'B14-SO-T2-{YYYYMMDD}-{seq:4}', 'start_value': 1,
         'on_exhaust': 'error', 'status': 'active', 'tenant_id': TENANT_B},
    ])
    db.conn.commit()


@pytest.fixture
def meta_app(db, monkeypatch, fake_auth):
    from meta.api.bo import common as bo_common
    from meta.api.bo.blueprints import meta_v2_bp
    from meta.api.bo import meta_v2 as meta_v2_module  # noqa: F401

    monkeypatch.setattr(bo_common, '_data_source', db.ds)
    return _build_app(meta_v2_bp).test_client()


def test_number_sequences_list_not_leaking(meta_app, db):
    _seed_number_sequences(db)

    resp = meta_app.get('/api/v2/meta/number-sequences',
                        headers=_headers(_TOKEN_A))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    rows = _extract_rows(resp)
    codes = {row.get('code') for row in rows if isinstance(row, dict)}
    assert 'B14-SO-T1' in codes
    assert 'B14-SO-T2' not in codes


# ─── 5. 附件 ─────────────────────────────────────────────────────────────


ATTACHMENT_USER = {'user_id': 1, 'user_name': 'tester', 'is_admin': True}


@pytest.fixture
def attachment_app(db, tmp_path, monkeypatch, fake_auth):
    from meta.api.attachment_api import attachment_bp
    from meta.services import attachment_service, attachment_storage
    init_attachment_service = attachment_service.init_attachment_service

    storage_root = tmp_path / 'attachments'
    storage_root.mkdir()
    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(storage_root))
    monkeypatch.setenv('ATTACHMENT_MAX_FILE_SIZE_MB', '5')
    monkeypatch.setenv('ATTACHMENT_MAX_PER_TARGET', '0')
    attachment_storage.reset()
    # 确保 registry 已装载（db fixture 可能已装，幂等）
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
        register_from_directory(get_yaml_schema_dir())
    from meta.services import attachment_service as _attachment_service
    _attachment_service._table_cache.clear()
    init_attachment_service(db.ds)
    try:
        yield _build_app(attachment_bp).test_client()
    finally:
        init_attachment_service(None)
        attachment_storage.reset()


def _seed_attachments(db):
    from io import BytesIO

    from werkzeug.datastructures import FileStorage

    from meta.services.attachment_service import upload_and_link

    _seed_sales_orders(db)
    ids = {}
    for tenant, target_id, name in ((TENANT_A, 1, 'a.txt'),
                                    (TENANT_B, 2, 'b.txt')):
        result = upload_and_link(
            FileStorage(stream=BytesIO(f'content-{tenant}'.encode('utf-8')),
                        filename=name, content_type='text/plain'),
            'sales_order',
            target_id,
            user=ATTACHMENT_USER,
            tenant_id=tenant,
        )
        ids[tenant] = result['attachment']['id']
    return ids


def test_attachment_cross_tenant_read_404(attachment_app, db):
    ids = _seed_attachments(db)

    own = attachment_app.get(
        f'/api/v1/attachments/{ids[TENANT_A]}/content',
        headers=_headers(_TOKEN_A))
    assert own.status_code == 200, own.get_data(as_text=True)

    cross = attachment_app.get(
        f'/api/v1/attachments/{ids[TENANT_B]}/content',
        headers=_headers(_TOKEN_A))
    assert cross.status_code == 404, cross.get_data(as_text=True)


def test_attachment_cross_tenant_delete_404(attachment_app, db):
    ids = _seed_attachments(db)

    resp = attachment_app.delete(
        f'/api/v1/attachments/{ids[TENANT_B]}',
        headers=_headers(_TOKEN_A))
    assert resp.status_code == 404, resp.get_data(as_text=True)
    row = db.conn.execute(
        'SELECT status FROM attachments WHERE id = ?',
        (ids[TENANT_B],)).fetchone()
    assert row is not None and row['status'] == 'active'


def test_attachment_list_not_leaking(attachment_app, db):
    _seed_attachments(db)

    resp = attachment_app.get(
        '/api/v1/attachments/by-target?target_type=sales_order&target_id=2',
        headers=_headers(_TOKEN_A))
    assert resp.status_code in (200, 404), resp.get_data(as_text=True)
    if resp.status_code == 200:
        rows = _extract_rows(resp)
        assert not rows
