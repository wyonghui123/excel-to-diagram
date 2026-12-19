# ALLOW_RAW_SQL: API 测试夹具直建内存库
# -*- coding: utf-8 -*-
"""B2C 电商 P0 API 测试（P0-T5）。"""
from __future__ import annotations

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.ecommerce_api import ecommerce_bp, init_services  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.ecommerce.ecommerce_fixtures import (  # noqa: E402
    CONNECTION_ID, ITEM_ID, LOCATION_ID, build_ecom_ds,
)

AUTH = {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'}
SHOPS = '/api/ecommerce/channel-shops'


@pytest.fixture
def api(monkeypatch):
    _conn, ds, _shop_id = build_ecom_ds(shop_active=False)
    state = {'user': {'user_id': 1, 'username': 'ecom_admin',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(ecommerce_bp)
    client = app.test_client()
    client.environ_base.update(AUTH)
    yield client, ds, state


def test_shop_api_crud_transition_permission_and_scope(api):
    client, _ds, state = api
    created = client.post(SHOPS, json={
        'channel_code': 'taobao', 'shop_name': '淘宝旗舰店',
        'external_shop_id': 'TB-1', 'connection_id': CONNECTION_ID,
        'default_location_id': LOCATION_ID,
    })
    assert created.status_code == 201
    shop_id = created.get_json()['data']['id']
    assert created.get_json()['data']['status'] == 'draft'
    listed = client.get(SHOPS)
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1

    activated = client.post('%s/%s/actions/activate' % (SHOPS, shop_id),
                            json={})
    assert activated.status_code == 200
    assert activated.get_json()['data']['status'] == 'active'

    # 权限拒绝
    state['user'] = {'user_id': 2, 'username': 'viewer',
                     'permissions': ['channel_shop:read']}
    denied = client.post(SHOPS, json={'channel_code': 'jd'})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'
    denied_action = client.post('%s/%s/actions/disable' % (SHOPS, shop_id),
                                json={})
    assert denied_action.status_code == 403

    # 跨店访问拒绝
    state['user'] = {'user_id': 3, 'username': 'other_shop',
                     'permissions': ['*'], 'shop_ids': [999]}
    scoped = client.get('%s/%s' % (SHOPS, shop_id))
    assert scoped.status_code == 403
    assert scoped.get_json()['code'] == 'CHANNEL_SHOP_SCOPE_DENIED'
    scope_list = client.get(SHOPS)
    assert scope_list.get_json()['data']['total'] == 0


def test_ecommerce_inbound_raw_map_and_read_models(api):
    client, _ds, state = api
    shop = client.post(SHOPS, json={
        'channel_code': 'taobao', 'shop_name': '店', 'external_shop_id': 'TB-2',
        'connection_id': CONNECTION_ID, 'default_location_id': LOCATION_ID,
    }).get_json()['data']
    shop_id = shop['id']
    assert client.post('%s/%s/actions/activate' % (SHOPS, shop_id),
                       json={}).status_code == 200
    listing = client.post('/api/ecommerce/channel-listings', json={
        'shop_id': shop_id, 'item_id': ITEM_ID, 'uom_id': 3,
        'external_sku_id': 'TB-SKU-9', 'publish_status': 'listed',
    })
    assert listing.status_code == 201

    event = client.post('/api/ecommerce/inbound', json={
        'shop_id': shop_id, 'event_type': 'order_push',
        'external_event_id': 'EV-API-1', 'payload': {'x': 1},
    })
    assert event.status_code == 201
    event_id = event.get_json()['data']['event']['id']
    processed = client.post('/api/ecommerce/inbound-events/%s/process' % event_id,
                            json={})
    assert processed.status_code == 200

    raw = client.post('/api/ecommerce/order-raw/append', json={
        'shop_id': shop_id, 'raw_type': 'order',
        'external_order_no': 'O-API-1',
        'raw_payload': {'tid': 'O-API-1', 'orders': [
            {'sku_id': 'TB-SKU-9', 'num': 1, 'price': 8}]},
    })
    assert raw.status_code == 201
    raw_id = raw.get_json()['data']['raw']['id']
    mapped = client.post('/api/ecommerce/order-raw/%s/map' % raw_id, json={})
    assert mapped.status_code == 200
    assert mapped.get_json()['data']['mapped'] is True
    orders = client.get('/api/ecommerce/orders')
    assert orders.status_code == 200
    assert orders.get_json()['data']['total'] == 1
    assert orders.get_json()['data']['items'][0]['source_order_no'] == 'O-API-1'

    # 异常队列
    bad_raw = client.post('/api/ecommerce/order-raw/append', json={
        'shop_id': shop_id, 'raw_type': 'order',
        'external_order_no': 'O-API-2',
        'raw_payload': {'tid': 'O-API-2', 'orders': [
            {'sku_id': 'MISSING', 'num': 1, 'price': 8}]},
    }).get_json()['data']['raw']
    failed = client.post('/api/ecommerce/order-raw/%s/map' % bad_raw['id'],
                         json={})
    assert failed.get_json()['data']['error_code'] == 'ITEM_MAPPING_MISSING'
    exceptions = client.get('/api/ecommerce/exceptions')
    assert exceptions.status_code == 200
    assert exceptions.get_json()['data']['total'] >= 1

    # 列表/权限拒绝
    state['user'] = {'user_id': 9, 'username': 'nobody', 'permissions': []}
    assert client.get('/api/ecommerce/orders').status_code == 403


def test_listing_api_fixed_virtual_rejected_without_approval(api):
    client, _ds, _state = api
    shop = client.post(SHOPS, json={
        'channel_code': 'taobao', 'shop_name': '店2', 'external_shop_id': 'TB-3',
        'connection_id': CONNECTION_ID, 'default_location_id': LOCATION_ID,
    }).get_json()['data']
    bad = client.post('/api/ecommerce/channel-listings', json={
        'shop_id': shop['id'], 'item_id': ITEM_ID,
        'external_sku_id': 'FV-1', 'stock_sync_mode': 'fixed_virtual',
        'virtual_stock_qty': 3, 'fixed_virtual_approval_id': 999,
    })
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'VIRTUAL_STOCK_NOT_ALLOWED'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
