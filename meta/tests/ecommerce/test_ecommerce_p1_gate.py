# ALLOW_RAW_SQL: B2C P1 门禁测试直查审计/预占并校验 PII 不落日志
# -*- coding: utf-8 -*-
"""B2C P1-T6 · 权限/PII/并发不超卖/自动审单率指标回归闸门。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api.ecommerce_api import ecommerce_bp, init_services
from meta.services.auth_middleware import token_blacklist_service
from meta.services.channel_common import OmniError
from meta.services.omni_atp_service import OmniAtpService
from meta.services.token_service import TokenService
from meta.tests.ecommerce.test_channel_order_change_service import (
    _add_delivery, _env,
)
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, add_balance, build_omni_conn,
)
from meta.tests.omni.test_omni_order_flow_service import (
    MOMENT, _create_order,
)

pytestmark = pytest.mark.unit


def _client(ds, state):
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(ecommerce_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'})
    return client


def test_p1_write_endpoints_require_sales_order_update(monkeypatch):
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 201, order_id=100, status='draft')
    state = {'user': {'user_id': 1, 'username': 'viewer',
                      'permissions': ['sales_order:read'],
                      'token_version': 0}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    client = _client(ds, state)

    for path, payload in (
            ('/api/ecommerce/orders/100/cancel', {'now': MOMENT}),
            ('/api/ecommerce/orders/100/address-change',
             {'changes': {'to_address_text': '无权限'}, 'now': MOMENT}),
            ('/api/ecommerce/orders/100/shortage', {'now': MOMENT}),
            ('/api/ecommerce/change-requests/1/carrier-result',
             {'external_status': 'completed', 'now': MOMENT})):
        denied = client.post(path, json=payload)
        assert denied.status_code == 403, path
        assert denied.get_json()['code'] == 'forbidden'

    metrics = client.get('/api/ecommerce/metrics/review')
    assert metrics.status_code == 200
    metric_data = metrics.get_json()['data']
    assert 'auto_confirm_rate' in metric_data
    assert 'total_orders' in metric_data

    state['user'] = {'user_id': 1, 'username': 'operator',
                     'permissions': ['sales_order:update'],
                     'token_version': 0}
    allowed = client.post('/api/ecommerce/orders/100/cancel',
                          json={'reason_code': 'BUYER_CANCEL',
                                'now': MOMENT})
    assert allowed.status_code == 200
    assert allowed.get_json()['data']['cancelled'] is True


def test_pii_masked_in_read_model_and_not_in_audit_logs(monkeypatch):
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 201, order_id=100, status='draft')
    conn.execute(
        "UPDATE channel_order_exts SET receiver_name_mask = '张*', "
        "receiver_phone_mask = '138****0000', "
        "receiver_address_mask = '上海市***' WHERE sales_order_id = 100")
    conn.commit()
    state = {'user': {'user_id': 1, 'username': 'ecom_admin',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    client = _client(ds, state)
    plaintext = '上海市浦东新区世纪大道100号'
    changed = client.post('/api/ecommerce/orders/100/address-change', json={
        'changes': {'to_address_text': plaintext}, 'now': MOMENT})
    assert changed.status_code == 200

    orders = client.get('/api/ecommerce/orders')
    assert orders.status_code == 200
    text = orders.get_data(as_text=True)
    assert '138****0000' in text
    assert '13800000000' not in text
    assert plaintext not in text
    row = orders.get_json()['data']['items'][0]
    assert 'receiver_phone_mask' in row
    assert 'receiver_phone' not in row
    assert 'receiver_address' not in row

    logs = conn.execute(
        "SELECT old_value, new_value, extra_data FROM audit_logs "
        "WHERE action IN ('channel_address_change', 'channel_order_cancel')"
    ).fetchall()
    assert logs
    for log in logs:
        joined = '%s|%s|%s' % (
            log['old_value'] or '', log['new_value'] or '',
            log['extra_data'] or '')
        assert plaintext not in joined
    address_log = conn.execute(
        "SELECT new_value FROM audit_logs "
        "WHERE action = 'channel_address_change' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert '上海***' in (address_log['new_value'] or '')


def test_concurrent_lock_and_release_never_oversell():
    _conn, ds = build_omni_conn()
    add_balance(ds, 5)
    service = OmniAtpService(ds)

    locked = []
    for index in range(3):
        try:
            created = service.create_soft_lock(
                LOCATION_ID, ITEM_ID, 2, order_id=500 + index,
                line_id=index + 1, actor='tester')
            locked.append(created)
        except OmniError as exc:
            assert exc.code == 'ATP_INSUFFICIENT'
    assert len(locked) == 2
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 1

    # 释放后再竞争：重复 cancel 不重复释放，重锁仍不超卖
    reservation_id = locked[0]['reservation']['id']
    service.cancel_lock(reservation_id, reason='取消释放')
    with pytest.raises(OmniError):
        service.cancel_lock(reservation_id, reason='重复取消')
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 3
    relocked = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 2, order_id=600, line_id=1, actor='tester')
    assert relocked['created'] is True
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 1

    active_qty = ds.query(
        "SELECT COALESCE(SUM(qty_reserved), 0) AS q "
        "FROM inventory_reservations WHERE status IN "
        "('open', 'partially_fulfilled')")[0]['q']
    assert active_qty == 4
    assert active_qty <= 5
