# ALLOW_RAW_SQL: 用例在内存库自建 R1 表（v560 DDL）与最小 locations 种子
# -*- coding: utf-8 -*-
"""零售 R1.5 / R2：门店只读端点契约测试。

校验：
  1. 可营业 → 200 + ``store_open.open=true`` + 营业日；
  2. 营业日历闭店 → 仍 200，``open=false`` 且 ``reason=calendar_closed``；
  3. 门店未配置 profile → 404 ``STORE_PROFILE_MISSING``；
  4. 门店暂停营业 → 200，``reason=profile_inactive``；
  5. 可售量 → 200 + ``items[{item_id,on_hand,reserved,available}]``；
     非门店 / 门店不存在 → 404，参数缺失 → 400。
"""

import sqlite3
from datetime import datetime

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.retail_api import init_services, retail_bp  # noqa: E402
from meta.migrations.v560__retail_store_tables import (  # noqa: E402
    INDEX_SQLS, TABLE_ORDER, TABLE_SQLS,
)
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.retail_common import (  # noqa: E402
    RetailError, classify_error,
)
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

STORE_ID = 10
NON_STORE_ID = 11
NO_PROFILE_STORE_ID = 13

# [D14-02] 端点已接入登录/权限守卫：测试统一以管理员登录态访问，鉴权用例单独覆盖
TEST_USER = {
    'user_id': 1, 'id': 1, 'username': 'retail_tester',
    'permissions': ['*'], 'token_version': 0,
}
AUTH_HEADER = {'HTTP_AUTHORIZATION': 'Bearer test-token'}


@pytest.fixture(autouse=True)
def _auth(monkeypatch):
    monkeypatch.setattr(
        TokenService, 'verify_token', staticmethod(lambda token: dict(TEST_USER)))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)

LOCATIONS_DDL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    location_type TEXT,
    warehouse_role TEXT,
    status TEXT DEFAULT 'active',
    org_id INTEGER,
    tenant_id INTEGER
)
"""

BALANCE_DDL = """
CREATE TABLE IF NOT EXISTS inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL DEFAULT 0,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted',
    qty_on_hand REAL NOT NULL DEFAULT 0,
    qty_reserved REAL NOT NULL DEFAULT 0,
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned',
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0,
    custodian_party_id INTEGER NOT NULL DEFAULT 0,
    updated_at DATETIME,
    tenant_id INTEGER
)
"""


@pytest.fixture
def client():
    conn = _tds.new_compat_conn()
    conn.execute(LOCATIONS_DDL)
    conn.execute(BALANCE_DDL)
    for table in TABLE_ORDER:
        conn.execute(TABLE_SQLS[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    data_source = MemDataSource(conn)
    for loc_id, role in ((STORE_ID, 'store'), (NO_PROFILE_STORE_ID, 'store'),
                         (NON_STORE_ID, 'storage')):
        data_source.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': role,
            'status': 'active', 'org_id': 1, 'tenant_id': 1})
    data_source.insert('store_profiles', {
        'id': 100, 'location_id': STORE_ID, 'franchise_type': 'direct',
        'price_control_mode': 'central', 'day_cutoff_time': '00:00',
        'status': 'active', 'tenant_id': 1})
    for item_id, qty in ((100, 12), (200, 4)):
        data_source.insert('inventory_balances', {
            'org_id': 1, 'location_id': STORE_ID, 'item_id': item_id,
            'stock_status': 'unrestricted', 'qty_on_hand': qty,
            'stock_segment_type': 'owned', 'tenant_id': 1})

    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(data_source)
    app.register_blueprint(retail_bp)
    test_client = app.test_client()
    test_client.environ_base.update(AUTH_HEADER)
    yield test_client, data_source
    conn.close()


def test_store_is_open(client):
    http, _ds = client
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    assert body['data']['profile']['location_id'] == STORE_ID
    store_open = body['data']['store_open']
    assert store_open['open'] is True
    assert store_open['reason'] is None
    assert store_open['calendar_status'] == 'open'
    assert len(store_open['business_date']) == 10


def test_store_closed_by_calendar(client):
    http, data_source = client
    # 切点 00:00：当天任意时刻的营业日 = 自然日，用当天日期造闭店记录
    business_date = datetime.now().strftime('%Y-%m-%d')
    data_source.insert('store_calendars', {
        'id': 1, 'store_id': STORE_ID, 'business_date': business_date,
        'status': 'closed', 'tenant_id': 1})
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    store_open = response.get_json()['data']['store_open']
    assert store_open['open'] is False
    assert store_open['reason'] == 'calendar_closed'
    assert store_open['calendar_status'] == 'closed'


def test_store_without_profile_is_404(client):
    http, _ds = client
    response = http.get('/api/v1/retail/stores/%s' % NO_PROFILE_STORE_ID)
    assert response.status_code == 404
    body = response.get_json()
    assert body['success'] is False
    assert body['code'] == 'STORE_PROFILE_MISSING'


def test_suspended_store_is_not_open(client):
    http, data_source = client
    data_source.update('store_profiles', 100, {'status': 'suspended'})
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    store_open = response.get_json()['data']['store_open']
    assert store_open['open'] is False
    assert store_open['reason'] == 'profile_inactive'
    assert store_open['profile_status'] == 'suspended'

# ---------------------------------------------------------------------------
# GET /api/v1/retail/availability（R2）
# ---------------------------------------------------------------------------

def test_availability_returns_items(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/availability?store_id=%s&item_ids=100,200,999' % STORE_ID)
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    assert body['data']['store_id'] == STORE_ID
    items = body['data']['items']
    assert [row['item_id'] for row in items] == [100, 200, 999]
    assert [row['available'] for row in items] == [12, 4, 0]


def test_availability_requires_store_and_items(client):
    http, _ds = client
    missing_store = http.get('/api/v1/retail/availability?item_ids=100')
    assert missing_store.status_code == 400
    assert missing_store.get_json()['code'] == 'STORE_LOCATION_REQUIRED'

    missing_items = http.get(
        '/api/v1/retail/availability?store_id=%s' % STORE_ID)
    assert missing_items.status_code == 400
    assert missing_items.get_json()['code'] == 'ITEM_IDS_REQUIRED'


def test_availability_rejects_non_store_location(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/availability?store_id=%s&item_ids=100' % NON_STORE_ID)
    assert response.status_code == 404
    assert response.get_json()['code'] == 'STORE_LOCATION_NOT_STORE'


def test_availability_rejects_missing_store(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/availability?store_id=999&item_ids=100')
    assert response.status_code == 404
    assert response.get_json()['code'] == 'STORE_LOCATION_NOT_FOUND'


# ---------------------------------------------------------------------------
# [D14-02] 鉴权：未登录 401；无权限写端点 403
# ---------------------------------------------------------------------------

def test_unauthenticated_requests_rejected():
    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(retail_bp)
    anonymous = app.test_client()
    get_resp = anonymous.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert get_resp.status_code == 401
    post_resp = anonymous.post('/api/v1/retail/transactions', json={})
    assert post_resp.status_code == 401


def test_write_endpoints_require_permission(client, monkeypatch):
    monkeypatch.setattr(
        TokenService, 'verify_token', staticmethod(lambda token: {
            'user_id': 2, 'id': 2, 'username': 'no_perm_user',
            'permissions': [], 'token_version': 0,
        }))
    http, _ds = client
    cases = [
        ('/api/v1/retail/transactions', {'json': {}}),
        ('/api/v1/retail/transactions/1/sync', {'json': {}}),
        ('/api/v1/retail/day-close', {'json': {}}),
        ('/api/v1/retail/day-close/1/reconcile', {'json': {}}),
        ('/api/v1/retail/day-close/1/close', {'json': {}}),
    ]
    for path, kwargs in cases:
        response = http.post(path, **kwargs)
        assert response.status_code == 403, path
        assert response.get_json()['error_code'] == 'forbidden'


# ---------------------------------------------------------------------------
# D-R105 统一错误分类与响应契约
# ---------------------------------------------------------------------------

def test_error_classification_matrix():
    cases = {
        'OFFLINE_ACTION_FORBIDDEN': ('VALIDATION', 400),
        'RETAIL_TXN_MEMBER_REF_REQUIRED': ('VALIDATION', 400),
        'RETAIL_RETURN_FORBIDDEN': ('AUTH', 403),
        'UNAUTHORIZED': ('AUTH', 401),
        'STORE_PROFILE_MISSING': ('NOT_FOUND', 404),
        'RETAIL_DAY_CLOSE_LOCKED': ('CONFLICT', 409),
        'RETAIL_SYNC_TRANSIENT': ('TRANSIENT', 503),
        'INTERNAL_ERROR': ('INTERNAL', 500),
    }
    for code, (error_class, _http) in cases.items():
        assert classify_error(code) == error_class, code
        error = RetailError(code, '测试错误')
        assert error.error_class == error_class
        payload = error.to_dict()
        assert payload['success'] is False
        assert payload['error_class'] == error_class
        assert payload['retryable'] is (error_class == 'TRANSIENT')
        assert payload['code'] == code


def test_error_response_includes_class_and_retryable(client):
    http, _ds = client
    not_found = http.get('/api/v1/retail/stores/%s' % NO_PROFILE_STORE_ID)
    assert not_found.status_code == 404
    body = not_found.get_json()
    assert body['error_class'] == 'NOT_FOUND'
    assert body['retryable'] is False
    invalid = http.get('/api/v1/retail/availability?item_ids=100')
    assert invalid.status_code == 400
    body = invalid.get_json()
    assert body['error_class'] == 'VALIDATION'
    assert body['retryable'] is False


def test_unhandled_error_returns_internal_json_with_trace_id(
        client, monkeypatch):
    http, _ds = client
    from meta.api import retail_api

    def _boom(*_args, **_kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(retail_api.StoreProfileService,
                        'require_profile', _boom)
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID,
                        headers={'X-Trace-Id': 'trace-abc'})
    assert response.status_code == 500
    body = response.get_json()
    assert body['success'] is False
    assert body['code'] == 'INTERNAL_ERROR'
    assert body['error_class'] == 'INTERNAL'
    assert body['retryable'] is False
    assert body['trace_id'] == 'trace-abc'
