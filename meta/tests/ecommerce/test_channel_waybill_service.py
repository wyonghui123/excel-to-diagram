# ALLOW_RAW_SQL: B2C P1-T4 电子面单/轨迹测试直查内存库 deliveries/tasks/holds
# -*- coding: utf-8 -*-
"""B2C P1-T4 · 电子面单、一单多包回传幂等、时限/轨迹/隐私号与风险审计。"""
from __future__ import annotations

import pytest

from meta.services.channel_adapter_registry import (
    ChannelAdapterBase, register_adapter, unregister_adapter,
)
from meta.services.channel_common import OmniError
from meta.services.channel_shop_service import ChannelShopService
from meta.services.channel_waybill_service import ChannelWaybillService
from meta.tests.ecommerce.ecommerce_fixtures import CONNECTION_ID, LOCATION_ID
from meta.tests.omni.test_omni_order_flow_service import (
    MOMENT, _create_order, _setup,
)

pytestmark = pytest.mark.unit


def _svc(ds):
    return ChannelWaybillService(ds)


def test_waybill_request_platform_and_idempotent():
    conn, ds, shop_id = _setup()
    _create_order(conn, 200, shop_id)
    svc = _svc(ds)
    caps = svc.capabilities(shop_id)
    assert caps['adapter_registered'] is True
    assert caps['waybill'] is True
    assert caps['tracking'] is True

    first = svc.request_waybill(
        200, {'shipment_no': 'S1', 'carrier_id': 9, 'carrier_name': '中通'},
        actor='tester', moment=MOMENT)
    assert first['success'] is True
    assert first['idempotent'] is False
    assert first['waybill_no'].startswith('TB')
    assert first['external_ref'] == 'TB-WB:%s' % first['waybill_no']
    assert first['channel'] == 'taobao'

    again = svc.request_waybill(
        200, {'shipment_no': 'S1', 'carrier_id': 9},
        actor='tester', moment=MOMENT)
    assert again['idempotent'] is True
    assert again['waybill_no'] == first['waybill_no']
    deliveries = ds.query(
        'SELECT * FROM deliveries WHERE order_id = 200 AND delivery_no = ?',
        ['S1'])
    assert len(deliveries) == 1
    assert deliveries[0]['waybill_no'] == first['waybill_no']


def test_waybill_failure_retry_and_carrier_swap():
    conn, ds, shop_id = _setup()
    _create_order(conn, 201, shop_id)
    svc = _svc(ds)
    failed = svc.request_waybill(
        201, {'shipment_no': 'S201'}, actor='tester', moment=MOMENT)
    assert failed['success'] is False
    assert failed['status'] == 'failed'
    assert failed['retryable'] is True
    assert failed['error']['error_code'] == 'CARRIER_REQUIRED'
    task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                    [failed['task_id']])
    assert len(task) == 1
    assert task[0]['alert_type'] == 'channel_waybill_failed'
    assert not ds.query(
        'SELECT * FROM deliveries WHERE order_id = 201')

    retried = svc.request_waybill(
        201, {'shipment_no': 'S201', 'carrier_id': 10,
              'carrier_name': '圆通'}, actor='tester', moment=MOMENT)
    assert retried['success'] is True
    assert retried['channel'] == 'taobao'
    task_after = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                          [failed['task_id']])
    assert len(task_after) == 1
    assert task_after[0]['status'] == 'resolved'


def test_self_order_waybill_and_print_receipt():
    conn, ds, shop_id = _setup()
    _create_order(conn, 202, shop_id, with_ext=False)
    svc = _svc(ds)
    result = svc.request_waybill(
        202, {'shipment_no': 'L202'}, actor='tester', moment=MOMENT)
    assert result['success'] is True
    assert result['channel'] == 'self'
    assert result['waybill_no'].startswith('SELF')
    printed = svc.mark_printed(
        202, 'L202', printer='P1', copies=2, actor='tester', moment=MOMENT)
    assert printed['printed'] is True
    assert printed['idempotent'] is False
    assert printed['copies'] == 2
    repeat = svc.mark_printed(
        202, 'L202', printer='P1', copies=2, actor='tester', moment=MOMENT)
    assert repeat['printed'] is True
    assert repeat['idempotent'] is True
    with pytest.raises(OmniError) as excinfo:
        svc.mark_printed(202, 'NO-WAYBILL', actor='tester', moment=MOMENT)
    assert excinfo.value.code == 'WAYBILL_NOT_FOUND'


def test_multi_package_ship_feedback_idempotent():
    conn, ds, shop_id = _setup()
    _create_order(conn, 203, shop_id)
    svc = _svc(ds)
    shipments = [
        {'shipment_no': 'S203-1', 'waybill_no': 'W203-1',
         'carrier_id': 9, 'carrier_name': '中通'},
        {'shipment_no': 'S203-2', 'waybill_no': 'W203-2',
         'carrier_id': 9, 'carrier_name': '中通'},
    ]
    first = svc.ship_shipments(203, shipments, actor='tester', moment=MOMENT)
    assert first['all_synced'] is True
    assert first['synced_count'] == 2
    assert first['idempotent_count'] == 0
    for item in first['results']:
        assert item['key'] == 'ship:%s:%s' % (shop_id, item['shipment_no'])
        assert item['status'] == 'synced'
    deliveries = ds.query(
        "SELECT * FROM deliveries WHERE order_id = 203 ORDER BY delivery_no")
    assert len(deliveries) == 2
    assert all(row['status'] == 'shipped' for row in deliveries)

    again = svc.ship_shipments(203, shipments, actor='tester', moment=MOMENT)
    assert again['all_synced'] is True
    assert again['synced_count'] == 2
    assert again['idempotent_count'] == 2
    assert len(ds.query(
        'SELECT * FROM deliveries WHERE order_id = 203')) == 2


class _WechatAdapter(ChannelAdapterBase):
    channel_code = 'wechat_shop'

    def capabilities(self):
        return {'waybill': False, 'shipment_feedback': True,
                'shipment_info_upload_required': True, 'tracking': False,
                'privacy_number_refresh': False}

    def notify_shipment(self, config, payload):
        return {'accepted': True, 'external_ref': 'WC-SHIP:%s'
                % payload.get('shipment_no')}

    def upload_shipment_info(self, config, payload):
        if not payload.get('waybill_no') or not payload.get('carrier_name'):
            return {'accepted': False, 'error_code': 'SHIPMENT_INFO_INVALID'}
        return {'accepted': True,
                'external_ref': 'WC-INFO:%s' % payload.get('waybill_no')}


class _NoFeedbackAdapter(ChannelAdapterBase):
    channel_code = 'xhs'

    def capabilities(self):
        return {'shipment_feedback': False}


def test_capabilities_enforce_shipment_info_upload():
    conn, ds, _shop_id = _setup()
    adapter = _WechatAdapter()
    register_adapter(adapter)
    try:
        shop_service = ChannelShopService(ds)
        shop = shop_service.create_shop({
            'channel_code': 'wechat_shop', 'shop_name': '微信小店',
            'external_shop_id': 'WC-001', 'connection_id': CONNECTION_ID,
            'default_location_id': LOCATION_ID,
        }, actor='tester')
        wc_shop_id = int(shop['id'])
        shop_service.transition(wc_shop_id, 'activate', actor='tester')
        _create_order(conn, 204, wc_shop_id)
        svc = _svc(ds)
        caps = svc.capabilities(wc_shop_id)
        assert caps['shipment_info_upload_required'] is True
        assert caps['waybill'] is False

        missing = svc.ship_shipments(
            204, [{'shipment_no': 'S204'}], actor='tester', moment=MOMENT)
        assert missing['all_synced'] is False
        entry = missing['results'][0]
        assert entry['status'] == 'failed'
        assert entry['error']['error_code'] == 'SHIPMENT_INFO_REQUIRED'
        task = ds.query('SELECT * FROM tasks WHERE code = ?', [entry['task_id']])
        assert task[0]['task_kind'] == 'channel_waybill_manual'
        assert not ds.query('SELECT * FROM deliveries WHERE order_id = 204')

        ok = svc.ship_shipments(204, [{
            'shipment_no': 'S204', 'waybill_no': 'W204',
            'carrier_name': '顺丰'}], actor='tester', moment=MOMENT)
        assert ok['all_synced'] is True
        assert ok['results'][0]['synced'] is True
    finally:
        unregister_adapter('wechat_shop')


def test_capabilities_unsupported_feedback_creates_task():
    conn, ds, _shop_id = _setup()
    register_adapter(_NoFeedbackAdapter())
    try:
        shop_service = ChannelShopService(ds)
        shop = shop_service.create_shop({
            'channel_code': 'xhs', 'shop_name': '小红书店',
            'external_shop_id': 'XHS-001', 'connection_id': CONNECTION_ID,
            'default_location_id': LOCATION_ID,
        }, actor='tester')
        xhs_shop_id = int(shop['id'])
        shop_service.transition(xhs_shop_id, 'activate', actor='tester')
        _create_order(conn, 205, xhs_shop_id)
        svc = _svc(ds)
        result = svc.ship_shipments(
            205, [{'shipment_no': 'S205', 'waybill_no': 'W205'}],
            actor='tester', moment=MOMENT)
        assert result['all_synced'] is False
        assert result['results'][0]['status'] == 'unsupported'
        task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                        [result['results'][0]['task_id']])
        assert len(task) == 1
        assert task[0]['alert_type'] == 'channel_order_exception'
    finally:
        unregister_adapter('xhs')


def test_ship_deadline_warning_and_overdue_tasks():
    conn, ds, shop_id = _setup()
    _create_order(conn, 206, shop_id)
    _create_order(conn, 207, shop_id)
    ds.execute(
        'UPDATE channel_order_exts SET ship_deadline_at = ? '
        'WHERE sales_order_id = 206', ['2026-12-15 11:00:00'])
    ds.execute(
        'UPDATE channel_order_exts SET ship_deadline_at = ? '
        'WHERE sales_order_id = 207', ['2026-12-15 09:00:00'])
    svc = _svc(ds)
    result = svc.check_shipment_deadlines(moment=MOMENT)
    warning_ids = [item['sales_order_id'] for item in result['warnings']]
    overdue_ids = [item['sales_order_id'] for item in result['overdues']]
    assert warning_ids == [206]
    assert overdue_ids == [207]
    overdue_task = ds.query('SELECT * FROM tasks WHERE code = ?',
                            ['ship_deadline_overdue:207'])
    assert len(overdue_task) == 1
    assert overdue_task[0]['task_kind'] == 'ship_deadline_overdue'
    assert overdue_task[0]['priority'] == 'P0'
    again = svc.check_shipment_deadlines(moment=MOMENT)
    assert len(again['warnings']) == 1 and len(again['overdues']) == 1
    assert len(ds.query('SELECT * FROM tasks WHERE code = ?',
                        ['ship_deadline_warning:206'])) == 1

    svc.ship_shipments(206, [{'shipment_no': 'S206', 'waybill_no': 'W206'}],
                       actor='tester', moment=MOMENT)
    after = svc.check_shipment_deadlines(moment=MOMENT)
    assert all(item['sales_order_id'] != 206 for item in after['warnings'])
    warning_task = ds.query('SELECT * FROM tasks WHERE code = ?',
                            ['ship_deadline_warning:206'])
    assert warning_task[0]['status'] == 'done'


def test_pull_tracking_exception_and_stalled():
    conn, ds, shop_id = _setup()
    _create_order(conn, 208, shop_id)
    svc = _svc(ds)
    shipped = svc.ship_shipments(
        208, [{'shipment_no': 'S208', 'waybill_no': 'W208'}],
        actor='tester', moment=MOMENT)
    assert shipped['all_synced'] is True

    rejected = svc.pull_tracking(
        208, shipment_no='S208', actor='tester', moment=MOMENT,
        tracking_events=[
            {'time': '2026-12-15 12:00:00', 'status': 'in_transit',
             'description': '已发出'},
            {'time': '2026-12-15 18:00:00', 'status': 'rejected',
             'description': '买家拒收'},
        ])
    assert rejected['supported'] is True
    kinds = [item['kind'] for item in rejected['exceptions']]
    assert 'rejected' in kinds
    task = ds.query(
        'SELECT * FROM tasks WHERE code = ?',
        ['tracking_exception:208:S208:rejected'])
    assert len(task) == 1
    assert task[0]['task_kind'] == 'tracking_exception'

    delivered = svc.pull_tracking(
        208, shipment_no='S208', actor='tester', moment=MOMENT,
        tracking_events=[
            {'time': '2026-12-15 18:00:00', 'status': 'delivered',
             'description': '已签收'},
        ])
    assert delivered['items'][0]['status'] == 'delivered'
    assert delivered['exceptions'] == []

    stalled = svc.pull_tracking(
        208, shipment_no='S208', actor='tester',
        moment='2026-12-20 10:00:00',
        tracking_events=[
            {'time': '2026-12-15 18:00:00', 'status': 'in_transit',
             'description': '运输中'},
        ])
    stalled_kinds = [item['kind'] for item in stalled['exceptions']]
    assert 'stalled' in stalled_kinds
    assert len(ds.query(
        'SELECT * FROM tasks WHERE code = ?',
        ['tracking_stalled:208:S208'])) == 1


def test_privacy_number_refresh_near_expiry():
    conn, ds, shop_id = _setup()
    _create_order(conn, 209, shop_id)
    _create_order(conn, 210, shop_id, with_ext=False)
    svc = _svc(ds)
    not_near = svc.refresh_privacy_number(
        209, 'S209', privacy_number_ref='P209',
        expires_at='2026-12-20 10:00:00', actor='tester', moment=MOMENT)
    assert not_near['refreshed'] is False
    assert not_near['reason'] == 'NOT_NEAR_EXPIRY'

    near = svc.refresh_privacy_number(
        209, 'S209', privacy_number_ref='P209',
        expires_at='2026-12-15 20:00:00',
        new_expires_at='2026-12-17 20:00:00',
        actor='tester', moment=MOMENT)
    assert near['refreshed'] is True
    assert near['idempotent'] is False
    assert near['privacy_number_ref'].startswith('TB-PRIV:')
    assert near['expires_at'] == '2026-12-17 20:00:00'
    repeat = svc.refresh_privacy_number(
        209, 'S209', privacy_number_ref='P209',
        expires_at='2026-12-15 20:00:00', actor='tester', moment=MOMENT)
    assert repeat['refreshed'] is True
    assert repeat['idempotent'] is True
    assert repeat['privacy_number_ref'] == near['privacy_number_ref']

    with pytest.raises(OmniError) as excinfo:
        svc.refresh_privacy_number(209, 'S209', actor='tester', moment=MOMENT)
    assert excinfo.value.code == 'PRIVACY_REF_REQUIRED'
    self_result = svc.refresh_privacy_number(
        210, 'S210', privacy_number_ref='P210', actor='tester', moment=MOMENT)
    assert self_result['supported'] is False
    assert self_result['reason'] == 'SELF_ORDER'


def test_audit_fulfillment_risks_collection_timeout():
    conn, ds, shop_id = _setup()
    _create_order(conn, 211, shop_id)
    svc = _svc(ds)
    svc.ship_shipments(
        211, [{'shipment_no': 'S211', 'waybill_no': 'W211'}],
        actor='tester', moment=MOMENT)
    ds.execute(
        'INSERT INTO deliveries (delivery_no, order_id, status, waybill_no, '
        "created_at) VALUES ('S211-NOWB', 211, 'shipped', NULL, ?)",
        [MOMENT])
    late = '2026-12-16 12:00:00'
    result = svc.audit_fulfillment_risks(moment=late, collect_hours=24)
    timeout_nos = [item['delivery_no'] for item in result['collection_timeouts']]
    assert 'S211' in timeout_nos
    risk_reasons = {(item['delivery_no'], item['reason'])
                    for item in result['false_shipment_risks']}
    assert ('S211', 'NO_COLLECTION_TRACKING') in risk_reasons
    assert ('S211-NOWB', 'WAYBILL_MISSING') in risk_reasons
    assert len(ds.query(
        'SELECT * FROM tasks WHERE code = ?',
        ['collection_timeout:211:S211'])) == 1
    assert len(ds.query(
        'SELECT * FROM tasks WHERE code = ?',
        ['false_shipment_risk:211:S211'])) == 1
    again = svc.audit_fulfillment_risks(moment=late, collect_hours=24)
    assert len(again['collection_timeouts']) == len(result['collection_timeouts'])
    assert len(ds.query(
        'SELECT * FROM tasks WHERE task_kind = ?',
        ['collection_timeout'])) == 1


def test_waybill_api_smoke(monkeypatch):
    from flask import Flask

    from meta.api.ecommerce_api import ecommerce_bp, init_services
    from meta.services.auth_middleware import token_blacklist_service
    from meta.services.token_service import TokenService

    conn, ds, shop_id = _setup()
    _create_order(conn, 212, shop_id)
    perms = [
        'channel_shop:read', 'sales_order:read', 'sales_order:update',
    ]
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: {
            'user_id': 1, 'username': 'ecom_admin',
            'permissions': perms, 'token_version': 0}))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(ecommerce_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'})

    caps = client.get('/api/ecommerce/channel-shops/%s/capabilities' % shop_id)
    assert caps.status_code == 200
    assert caps.get_json()['data']['waybill'] is True

    waybill = client.post('/api/ecommerce/orders/212/waybills', json={
        'shipment_no': 'S212', 'carrier_id': 9, 'carrier_name': '中通',
        'now': MOMENT})
    assert waybill.status_code == 200
    assert waybill.get_json()['data']['success'] is True

    printed = client.post('/api/ecommerce/orders/212/waybills/printed', json={
        'shipment_no': 'S212', 'printer': 'P1', 'now': MOMENT})
    assert printed.status_code == 200
    assert printed.get_json()['data']['printed'] is True

    shipped = client.post('/api/ecommerce/orders/212/shipments', json={
        'shipments': [{'shipment_no': 'S212'}], 'now': MOMENT})
    assert shipped.status_code == 200
    assert shipped.get_json()['data']['all_synced'] is True

    tracking = client.post('/api/ecommerce/orders/212/tracking/pull', json={
        'shipment_no': 'S212',
        'tracking_events': [{'time': '2026-12-15 12:00:00',
                             'status': 'in_transit'}],
        'now': MOMENT})
    assert tracking.status_code == 200
    assert tracking.get_json()['data']['supported'] is True

    risks = client.post('/api/ecommerce/fulfillment-risks/audit', json={
        'now': '2026-12-16 12:00:00'})
    assert risks.status_code == 200
    assert 'collection_timeouts' in risks.get_json()['data']
