# ALLOW_RAW_SQL: O4-T5 只读视图 API 测试需直建内存库投影依赖表并校验审计副作用
# -*- coding: utf-8 -*-
"""O4-T5 统一读模型只读 API：权限 / 数据范围 / 跨店审计 / 兼容前缀。"""
from __future__ import annotations

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.omni_api import (  # noqa: E402
    init_services, omni_bp, omni_compat_bp,
)
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.ecommerce.ecommerce_fixtures import (  # noqa: E402
    LOCATION_ID, add_listing, build_ecom_ds,
)

AUTH = {'HTTP_AUTHORIZATION': 'Bearer omni-rm-token'}
MOMENT = '2026-12-16 10:00:00'

API_DDL = """
CREATE TABLE cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT, case_no TEXT,
    case_type_code TEXT, source_object_type TEXT, source_object_id TEXT,
    channel TEXT, title TEXT, status TEXT, severity TEXT,
    due_at DATETIME, resolved_at DATETIME, created_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE fulfillment_pickups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL, pickup_location_id INTEGER,
    pickup_code TEXT, status TEXT, ready_at DATETIME,
    pickup_expires_at DATETIME, picked_up_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE retail_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER,
    business_date TEXT, receipt_no TEXT, occurred_at DATETIME,
    channel TEXT, external_order_ref TEXT, gross_amount REAL,
    discount_amount REAL, net_amount REAL, paid_amount REAL,
    member_ref TEXT, status TEXT DEFAULT 'posted',
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE retail_returns (
    id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER,
    original_store_id INTEGER, return_no TEXT,
    original_transaction_id INTEGER, return_type TEXT, status TEXT,
    refund_total REAL, exchange_transaction_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE member_tiers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
    rank INTEGER, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE member_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_no TEXT, party_id INTEGER,
    status TEXT, tier_id INTEGER, growth_total REAL,
    points_balance REAL, primary_phone TEXT, register_channel TEXT,
    register_at DATETIME, merged_into_member_id INTEGER,
    created_at DATETIME, updated_at DATETIME, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE member_identities (
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER,
    identity_type TEXT, identity_value_hash TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE configuration_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT, attribute_code TEXT,
    value_number REAL, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE rule_hit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id TEXT,
    rule_version INTEGER, rule_type TEXT, biz_object_type TEXT,
    biz_object_id TEXT, biz_line_id INTEGER, trace_key TEXT,
    is_matched INTEGER, outcome TEXT, action_result TEXT,
    decided_at DATETIME, tenant_id INTEGER DEFAULT 1
);
"""


@pytest.fixture
def api(monkeypatch):
    conn, ds, shop_id = build_ecom_ds()
    conn.executescript(API_DDL)
    conn.execute('ALTER TABLE tasks ADD COLUMN finished_at DATETIME')
    conn.execute('ALTER TABLE tasks ADD COLUMN updated_at DATETIME')
    conn.commit()
    add_listing(ds, shop_id, external_sku_id='TB-SKU-1')
    conn.execute(
        "INSERT INTO retail_transactions (store_id, business_date, receipt_no,"
        " occurred_at, channel, external_order_ref, gross_amount,"
        " discount_amount, net_amount, paid_amount, member_ref, status,"
        " tenant_id) VALUES (?, '2026-12-16', 'POS-API-1', ?, 'pos',"
        " 'EXT-1', 50, 0, 50, 50, 'M-1', 'posted', 1)",
        (LOCATION_ID, MOMENT))
    conn.execute(
        "INSERT INTO parties (id, code, name, tenant_id) "
        "VALUES (1, 'P1', '李四', 1)")
    conn.execute(
        "INSERT INTO member_accounts (id, member_no, party_id, status,"
        " growth_total, points_balance, primary_phone, created_at,"
        " updated_at, tenant_id) VALUES (1, 'M-1', 1, 'active', 10, 5,"
        " '13800138000', ?, ?, 1)", (MOMENT, MOMENT))
    conn.execute(
        "INSERT INTO cases (case_no, case_type_code, source_object_type,"
        " source_object_id, channel, title, status, severity, created_at,"
        " tenant_id) VALUES ('CASE-API-1', 'refund', 'sales_order', '1',"
        " 'ecommerce', '退款', 'open', 'medium', ?, 1)", (MOMENT,))
    conn.commit()
    state = {
        'user': {
            'user_id': 1, 'id': 1, 'username': 'omni_admin',
            'permissions': ['*'], 'token_version': 0,
        }
    }
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(omni_bp)
    app.register_blueprint(omni_compat_bp)
    http = app.test_client()
    http.environ_base.update(AUTH)
    yield http, ds, state, shop_id, conn


def test_orders_view_sources_and_compat_prefix(api):
    http, ds, _state, shop_id, conn = api
    listed = http.get('/api/v1/omni/orders')
    assert listed.status_code == 200
    data = listed.get_json()['data']
    assert data['read_only'] is True
    assert data['total'] == 1
    view_ids = {item['view_id'] for item in data['items']}
    assert view_ids == {'retail_tx:1'}
    assert data['view_id_rule'] == {
        'sales_order': 'sales_order:{id}', 'pos': 'retail_tx:{id}'}

    pos_only = http.get('/api/v1/omni/orders',
                        query_string={'source_type': 'pos'})
    assert pos_only.status_code == 200
    assert pos_only.get_json()['data']['total'] == 1
    assert pos_only.get_json()['data']['items'][0]['source_type'] == 'pos'

    compat = http.get('/api/omni/orders',
                      query_string={'source_type': 'pos'})
    assert compat.status_code == 200
    assert compat.get_json()['data']['total'] == 1

    # 只读：查询前后事实表行数不变
    before = ds.query(
        'SELECT COUNT(*) AS c FROM retail_transactions')[0]['c']
    http.get('/api/v1/omni/orders', query_string={'source_type': 'pos'})
    after = ds.query(
        'SELECT COUNT(*) AS c FROM retail_transactions')[0]['c']
    assert before == after

    sources = http.get('/api/v1/omni/orders/sources')
    assert sources.status_code == 200
    src = sources.get_json()['data']
    assert src['order']['view_id'].startswith('computed(')
    assert 'member_id' in src['customer']
    assert 'no_show_rate' in src['store_performance']

    # 跨店审计：显式跨店权限 + 带查询条件 → 写 audit_logs
    conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action = "
        "'omni_order_cross_store_read'")
    cross_resp = http.get('/api/v1/omni/orders',
                          query_string={'shop_id': shop_id})
    assert cross_resp.status_code == 200
    audit_rows = ds.query(
        "SELECT COUNT(*) AS c FROM audit_logs WHERE action = "
        "'omni_order_cross_store_read' AND object_type = "
        "'omni_order_view'")
    assert audit_rows[0]['c'] >= 1


def test_orders_data_scope_and_permission_denied(api):
    http, _ds, state, shop_id, _conn = api
    state['user'] = {
        'user_id': 2, 'username': 'viewer', 'permissions': [],
    }
    denied = http.get('/api/v1/omni/orders')
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'

    state['user'] = {
        'user_id': 3, 'username': 'store_manager',
        'permissions': ['omni_order:read'],
        'data_scope_shop_ids': [999],
        'data_scope_location_ids': [999],
    }
    shop_denied = http.get('/api/v1/omni/orders',
                           query_string={'shop_id': shop_id})
    assert shop_denied.status_code == 403
    assert shop_denied.get_json()['code'] == 'OMNI_DATA_SCOPE_DENIED'
    loc_denied = http.get('/api/v1/omni/orders',
                          query_string={'location_id': LOCATION_ID})
    assert loc_denied.status_code == 403
    assert loc_denied.get_json()['code'] == 'OMNI_DATA_SCOPE_DENIED'

    state['user'] = {
        'user_id': 4, 'username': 'store_user',
        'permissions': ['omni_order:read'],
        'data_scope_location_ids': [LOCATION_ID],
    }
    scoped = http.get('/api/v1/omni/orders')
    assert scoped.status_code == 200
    assert scoped.get_json()['data']['total'] == 1


def test_customers_masked_kpi_store_workspace_endpoints(api):
    http, _ds, state, shop_id, _conn = api
    state['user'] = {
        'user_id': 5, 'username': 'omni_reader',
        'permissions': ['member_account:read', 'omni_kpi:read',
                        'omni_order:read'],
    }
    customers = http.get('/api/v1/omni/customers')
    assert customers.status_code == 200
    payload = customers.get_json()['data']
    assert payload['masked'] is True
    assert payload['no_second_truth'] is True
    assert payload['total'] == 1
    assert payload['items'][0]['phone_mask'] == '138****8000'
    assert '13800138000' not in str(payload)

    kpi = http.get('/api/v1/omni/kpi',
                   query_string={'generate_tasks': '0',
                                 'metric_date': '2026-12-16'})
    assert kpi.status_code == 200
    snap = kpi.get_json()['data']
    assert snap['read_only_metrics'] is True
    assert 'decision_cost_gap' in snap['metrics']
    assert snap['tasks'] == []

    perf = http.get('/api/v1/omni/store/performance')
    assert perf.status_code == 200
    perf_data = perf.get_json()['data']
    assert perf_data['settlement_included'] is False
    assert perf_data['total'] == 1
    assert perf_data['items'][0]['pos_transactions_total'] == 1

    workspace = http.get('/api/v1/omni/service/workspace')
    assert workspace.status_code == 200
    ws = workspace.get_json()['data']
    assert ws['read_only'] is True
    assert ws['total'] == 1
    assert ws['items'][0]['case_no'] == 'CASE-API-1'

    # 门店权限范围拒绝
    state['user'] = {
        'user_id': 6, 'username': 'store_kpi',
        'permissions': ['omni_kpi:read'],
        'data_scope_location_ids': [999],
    }
    denied_perf = http.get('/api/v1/omni/store/performance',
                           query_string={'location_id': LOCATION_ID})
    assert denied_perf.status_code == 403
    assert denied_perf.get_json()['code'] == 'OMNI_DATA_SCOPE_DENIED'

    # 客服工作台按店铺范围过滤
    state['user'] = {
        'user_id': 7, 'username': 'shop_ws',
        'permissions': ['omni_order:read'],
        'data_scope_shop_ids': [999],
    }
    scoped_ws = http.get('/api/v1/omni/service/workspace')
    assert scoped_ws.status_code == 200
    assert scoped_ws.get_json()['data']['total'] == 0


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
