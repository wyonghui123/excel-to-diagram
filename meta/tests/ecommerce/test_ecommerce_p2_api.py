# ALLOW_RAW_SQL: API 测试夹具直建内存库与销售订单/渠道订单扩展行（发票回写路由）
# -*- coding: utf-8 -*-
"""B2C 电商 P2 API 测试（P2-T5）：售后镜像、结算账单、财务只读输入、发票上传。"""
from __future__ import annotations

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.ecommerce_api import ecommerce_bp, init_services  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.ecommerce.ecommerce_fixtures import (  # noqa: E402
    CONNECTION_ID, LOCATION_ID, build_ecom_ds,
)

AUTH = {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'}
SHOPS = '/api/ecommerce/channel-shops'
AFTER_SALES = '/api/ecommerce/after-sales'
BILLS = '/api/ecommerce/settlement-bills'
MOMENT = '2026-12-15 10:00:00'


@pytest.fixture
def api(monkeypatch):
    conn, ds, _shop_id = build_ecom_ds(shop_active=False)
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
    yield client, ds, state, conn


def _create_active_shop(client, external_shop_id='TB-P2-1'):
    shop = client.post(SHOPS, json={
        'channel_code': 'taobao', 'shop_name': '淘宝 P2 店',
        'external_shop_id': external_shop_id,
        'connection_id': CONNECTION_ID,
        'default_location_id': LOCATION_ID,
    })
    assert shop.status_code == 201
    shop_id = int(shop.get_json()['data']['id'])
    activated = client.post('%s/%s/actions/activate' % (SHOPS, shop_id),
                            json={})
    assert activated.status_code == 200
    return shop_id


def _sync_payload(shop_id, external_no='AS-API-1'):
    return {
        'shop_id': shop_id,
        'external_after_sale_no': external_no,
        'external_order_no': 'EXT-API-1',
        'after_sale_type': 'refund_only',
        'external_status': 'approved',
        'actual_refund_amount': 0,
        'now': MOMENT,
    }


def _insert_order_with_ext(conn, shop_id, order_id=700):
    conn.execute(
        'INSERT INTO sales_orders (id, order_no, document_type_id, order_date, '
        'customer_account_id, org_id, sales_org_id, currency_id, exchange_rate, '
        "net_amount, gross_amount, channel, order_source, source_order_no, "
        "status, created_at, updated_at, tenant_id) VALUES (?, ?, 1, "
        "'2026-12-15', 1, 1, 1, 1, 1, 100, 100, 'ecommerce', 'taobao', "
        "'EXT-API-INV', 'draft', ?, ?, 1)",
        [order_id, 'EC%s' % order_id, MOMENT, MOMENT])
    conn.execute(
        'INSERT INTO channel_order_exts (sales_order_id, shop_id, '
        'external_order_no, external_status, is_pre_sale, created_at, '
        'updated_at, tenant_id) VALUES (?, ?, ?, ?, 0, ?, ?, 1)',
        [order_id, shop_id, 'EXT-API-INV', 'WAIT_SELLER_SEND_GOODS',
         MOMENT, MOMENT])
    conn.commit()


def test_after_sale_api_sync_list_scope_and_actions(api):
    client, _ds, state, _conn = api
    shop_id = _create_active_shop(client)

    synced = client.post('%s/sync' % AFTER_SALES, json=_sync_payload(shop_id))
    assert synced.status_code == 200
    data = synced.get_json()['data']
    assert data['success'] is True
    after_sale_id = data['after_sale_id']
    assert data['after_sale']['external_after_sale_no'] == 'AS-API-1'

    listed = client.get('%s?shop_id=%s' % (AFTER_SALES, shop_id))
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1
    detail = client.get('%s/%s' % (AFTER_SALES, after_sale_id))
    assert detail.status_code == 200
    assert detail.get_json()['data']['id'] == after_sale_id

    # 校验错误映射到 400
    bad = client.post('%s/sync' % AFTER_SALES, json={
        'shop_id': shop_id, 'external_after_sale_no': 'AS-API-BAD',
        'external_order_no': 'EXT-API-1', 'after_sale_type': 'refund_only',
        'external_status': 'approved', 'applied_amount': -5,
    })
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'CHANNEL_AFTER_SALE_AMOUNT_NEGATIVE'

    # 退货物流登记
    logistics = client.post(
        '%s/%s/return-logistics' % (AFTER_SALES, after_sale_id),
        json={'return_tracking_no': 'RT-API-1',
              'now': '2026-12-16 10:00:00'})
    assert logistics.status_code == 200
    moved = logistics.get_json()['data']['after_sale']
    assert moved['return_tracking_no'] == 'RT-API-1'
    assert moved['status'] == 'returning'

    # 凭证提交（淘宝适配器未实现 SPI → 返回失败结果而非 5xx）
    evidence = client.post(
        '%s/%s/evidence' % (AFTER_SALES, after_sale_id),
        json={'type': 'photo', 'url': 'https://example.com/a.jpg',
              'now': '2026-12-16 10:05:00'})
    assert evidence.status_code == 200
    assert evidence.get_json()['data']['success'] is False
    assert 'EVIDENCE_SUBMIT_FAILED' in evidence.get_json()['data']['issues']

    deadlines = client.post('%s/check-deadlines' % AFTER_SALES,
                            json={'now': MOMENT})
    assert deadlines.status_code == 200
    assert deadlines.get_json()['data']['checked'] >= 1

    # 跨店范围拒绝
    state['user'] = {'user_id': 3, 'username': 'other_shop',
                     'permissions': ['*'], 'shop_ids': [999]}
    denied_detail = client.get('%s/%s' % (AFTER_SALES, after_sale_id))
    assert denied_detail.status_code == 403
    assert denied_detail.get_json()['code'] == 'CHANNEL_SHOP_SCOPE_DENIED'
    denied_sync = client.post('%s/sync' % AFTER_SALES,
                              json=_sync_payload(shop_id, 'AS-API-2'))
    assert denied_sync.status_code == 403
    assert denied_sync.get_json()['code'] == 'CHANNEL_SHOP_SCOPE_DENIED'
    scoped_list = client.get(AFTER_SALES)
    assert scoped_list.status_code == 200
    assert scoped_list.get_json()['data']['total'] == 0

    # 权限拒绝
    state['user'] = {'user_id': 4, 'username': 'viewer', 'permissions': []}
    assert client.post('%s/sync' % AFTER_SALES,
                       json=_sync_payload(shop_id)).status_code == 403
    assert client.get(AFTER_SALES).status_code == 403


def test_settlement_api_import_confirm_scope_and_profit_inputs(api):
    client, _ds, state, _conn = api
    shop_id = _create_active_shop(client, 'TB-P2-2')
    payload = {
        'shop_id': shop_id, 'bill_no': 'API-B-1', 'bill_type': 'settlement',
        'total_amount': -10, 'fee_amount': 10,
        'lines': [{'line_no': 1, 'line_type': 'commission', 'amount': -10}],
        'now': MOMENT,
    }
    imported = client.post('%s/import' % BILLS, json=payload)
    assert imported.status_code == 201
    data = imported.get_json()['data']
    assert data['idempotent'] is False
    bill_id = data['bill']['id']
    assert data['matched_count'] == 1
    assert data['difference_count'] == 0
    line_id = data['lines'][0]['id']

    listed = client.get('%s?shop_id=%s' % (BILLS, shop_id))
    assert listed.status_code == 200
    assert listed.get_json()['data']['total'] == 1
    assert client.get('%s/%s' % (BILLS, bill_id)).status_code == 200

    # 财务只读输入
    profit = client.get('/api/ecommerce/finance/profit-inputs')
    assert profit.status_code == 200
    pdata = profit.get_json()['data']
    assert pdata['readonly'] is True
    assert pdata['no_gl_posting'] is True
    assert pdata['settlement']['bill_count'] == 1

    # 权限：无 confirm 权限 → 403；有 → 200
    state['user'] = {'user_id': 5, 'username': 'finance_read',
                     'permissions': ['channel_settlement_bill:read']}
    forbidden = client.post('%s/%s/confirm' % (BILLS, bill_id), json={})
    assert forbidden.status_code == 403
    assert forbidden.get_json()['code'] == 'forbidden'

    state['user'] = {'user_id': 6, 'username': 'finance_confirm',
                     'permissions': ['channel_settlement_bill:confirm',
                                     'channel_settlement_bill:read',
                                     'channel_settlement_bill:match']}
    confirmed = client.post('%s/%s/confirm' % (BILLS, bill_id),
                            json={'now': MOMENT})
    assert confirmed.status_code == 200
    assert confirmed.get_json()['data']['bill']['status'] == 'confirmed'

    # confirmed 后重匹配 → 409；已匹配行忽略 → 409
    rematch = client.post('%s/%s/match' % (BILLS, bill_id), json={})
    assert rematch.status_code == 409
    assert rematch.get_json()['code'] == 'CHANNEL_SETTLEMENT_BILL_CONFIRMED'
    ignored = client.post(
        '/api/ecommerce/settlement-lines/%s/ignore' % line_id,
        json={'reason': 'x'})
    assert ignored.status_code == 409
    assert ignored.get_json()['code'] == 'CHANNEL_SETTLEMENT_BILL_CONFIRMED'

    # 跨店范围拒绝
    state['user'] = {'user_id': 7, 'username': 'other_shop',
                     'permissions': ['*'], 'shop_ids': [999]}
    assert client.get('%s/%s' % (BILLS, bill_id)).status_code == 403
    assert client.get(BILLS).get_json()['data']['total'] == 0
    assert client.post('%s/import' % BILLS,
                       json=payload).get_json()['code'] == (
        'CHANNEL_SHOP_SCOPE_DENIED')


def test_invoice_upload_api_unsupported_fallback_and_permission(api):
    client, _ds, state, conn = api
    shop_id = _create_active_shop(client, 'TB-P2-3')
    _insert_order_with_ext(conn, shop_id, order_id=700)

    info = client.get('/api/ecommerce/orders/700/invoice-info')
    assert info.status_code == 200
    idata = info.get_json()['data']
    assert idata['uploaded'] is False
    assert idata['invoice_info'] is None

    missing = client.get('/api/ecommerce/orders/999/invoice-info')
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'CHANNEL_ORDER_EXT_NOT_FOUND'

    uploaded = client.post('/api/ecommerce/orders/700/invoice-upload', json={
        'invoice_no': 'INV-API-1', 'amount': 100, 'now': MOMENT})
    assert uploaded.status_code == 200
    udata = uploaded.get_json()['data']
    assert udata['success'] is False
    assert udata['supported'] is False
    assert udata['fallback'] == 'manual'
    assert udata['task_id'].startswith('CH-INV-')
    assert 'INVOICE_UPLOAD_UNSUPPORTED' in udata['issues']

    after = client.get('/api/ecommerce/orders/700/invoice-info')
    assert after.get_json()['data']['invoice_info']['upload_status'] == (
        'manual_pending')

    # 权限分离：只读可取，更新拒绝
    state['user'] = {'user_id': 8, 'username': 'ext_reader',
                     'permissions': ['channel_order_ext:read']}
    assert client.get(
        '/api/ecommerce/orders/700/invoice-info').status_code == 200
    denied = client.post('/api/ecommerce/orders/700/invoice-upload',
                         json={'invoice_no': 'INV-API-2'})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
