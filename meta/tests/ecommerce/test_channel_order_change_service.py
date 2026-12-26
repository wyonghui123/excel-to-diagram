# ALLOW_RAW_SQL: B2C P1-T5 取消/改址/拦截测试直建内存库表并直查变更/暂挂/任务
# -*- coding: utf-8 -*-
"""B2C P1-T5 · 取消/改址/拦截协同（释放预占、三阶段门禁、幂等回传）。"""
from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

from meta.api.ecommerce_api import ecommerce_bp, init_services
from meta.services.auth_middleware import token_blacklist_service
from meta.services.channel_adapters.taobao import TaobaoAdapter
from meta.services.channel_common import OmniError, loads_json
from meta.services.channel_ingest_service import ChannelIngestService
from meta.services.channel_order_change_service import (
    ChannelOrderChangeService,
)
from meta.services.token_service import TokenService
from meta.tests.ecommerce.ecommerce_fixtures import ITEM_ID, LOCATION_ID
from meta.tests.omni.test_omni_order_flow_service import (
    MOMENT, _create_order, _setup,
)

pytestmark = pytest.mark.unit

CHANGE_TABLES = """
CREATE TABLE IF NOT EXISTS change_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_object_type TEXT, target_object_id TEXT,
    target_revision_no INTEGER, status TEXT DEFAULT 'draft',
    reason_code TEXT, summary TEXT, submitted_by TEXT, submitted_at TEXT,
    external_ref_no TEXT, external_status TEXT,
    applied_at TEXT, applied_by TEXT, revision_no INTEGER DEFAULT 0,
    created_by TEXT, updated_by TEXT, created_at TEXT, updated_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS change_request_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    change_request_id INTEGER NOT NULL, line_key INTEGER,
    field_name TEXT, old_value TEXT, new_value TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS handling_units (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL, status TEXT DEFAULT 'open',
    tracking_no TEXT, shipped_at TEXT, voided_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS carrier_capability (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier_name TEXT, service_level TEXT DEFAULT 'standard',
    capability TEXT, status TEXT DEFAULT 'active',
    effective_from TEXT, effective_to TEXT
);
"""

DELIVERY_COLUMNS = (
    ('to_address_text', 'TEXT'),
    ('to_party_id', 'INTEGER'),
    ('to_location_id', 'INTEGER'),
    ('delivery_slot_id', 'INTEGER'),
    ('planned_date', 'TEXT'),
    ('service_level', 'TEXT'),
    ('shipped_at', 'TEXT'),
    ('revision_no', 'INTEGER DEFAULT 0'),
)
RESERVATION_COLUMNS = (
    ('remark', 'TEXT'),
    ('updated_at', 'DATETIME'),
    ('org_id', 'INTEGER'),
)


def _env():
    conn, ds, shop_id = _setup()
    conn.executescript(CHANGE_TABLES)
    for name, col_type in DELIVERY_COLUMNS:
        try:
            conn.execute(
                'ALTER TABLE deliveries ADD COLUMN %s %s' % (name, col_type))
        except Exception:  # noqa: BLE001
            pass
    for name, col_type in RESERVATION_COLUMNS:
        try:
            conn.execute(
                'ALTER TABLE inventory_reservations ADD COLUMN %s %s'
                % (name, col_type))
        except Exception:  # noqa: BLE001
            pass
    conn.commit()
    conn.row_factory = sqlite3.Row
    return conn, ds, shop_id


def _add_delivery(conn, delivery_id: int, order_id: int = 100,
                  status: str = 'draft', tracking_no: str = None,
                  carrier_name: str = 'sf', address: str = '旧地址') -> int:
    conn.execute(
        'INSERT INTO deliveries (id, delivery_no, doc_type, direction, '
        'status, order_id, waybill_no, tracking_no, carrier_name, '
        'to_address_text, revision_no, created_at, updated_at, tenant_id) '
        "VALUES (?, ?, 'shipment', 'outbound', ?, ?, ?, ?, ?, ?, 0, ?, ?, 1)",
        [delivery_id, 'D%s' % delivery_id, status, order_id,
         tracking_no, tracking_no, carrier_name, address, MOMENT, MOMENT])
    conn.commit()
    return delivery_id


def _add_hu(conn, hu_id: int, delivery_id: int,
            tracking_no: str = 'SF123', shipped_at: str = None) -> int:
    conn.execute(
        'INSERT INTO handling_units (id, delivery_id, status, tracking_no, '
        "shipped_at, updated_at) VALUES (?, ?, 'open', ?, ?, ?)",
        [hu_id, delivery_id, tracking_no, shipped_at, MOMENT])
    conn.commit()
    return hu_id


def _add_capability(conn, carrier_name: str = 'sf',
                    capability: str = 'redirect',
                    service_level: str = 'standard',
                    status: str = 'active',
                    effective_from: str = '2026-01-01') -> None:
    conn.execute(
        'INSERT INTO carrier_capability (carrier_name, service_level, '
        'capability, status, effective_from, effective_to) '
        'VALUES (?, ?, ?, ?, ?, NULL)',
        [carrier_name, service_level, capability, status, effective_from])
    conn.commit()


def _add_reservation(conn, line_id: int, reservation_id: int = 1,
                     status: str = 'open') -> int:
    conn.execute(
        'INSERT INTO inventory_reservations (id, reservation_no, status, '
        'org_id, item_id, uom_id, demand_object_type, demand_object_id, '
        'demand_line_id, qty_reserved, reservation_key) '
        "VALUES (?, ?, ?, 1, ?, 3, 'sales_order_line', ?, 0, 1, ?)",
        [reservation_id, 'RSV-%s' % reservation_id, status, ITEM_ID,
         line_id, 'rsv-%s' % reservation_id])
    conn.commit()
    return reservation_id


def _add_route_hold(conn, order_id: int) -> int:
    cur = conn.execute(
        'INSERT INTO holds (object_type, record_id, rule_key, code, reason, '
        'applied_by, applied_at, tenant_id) '
        "VALUES ('sales_order', ?, 'route:hold', 'ROUTE', '审核暂挂', "
        "'tester', ?, 1)", [order_id, MOMENT])
    conn.commit()
    return int(cur.lastrowid)


def test_cancel_releases_locks_and_is_idempotent_with_feedback():
    conn, ds, shop_id = _env()
    line_id = _create_order(conn, 100, shop_id)
    reservation_id = _add_reservation(conn, line_id)
    route_hold_id = _add_route_hold(conn, 100)

    svc = ChannelOrderChangeService(ds)
    result = svc.cancel_order(
        100, reason_code='BUYER_CANCEL', reason='买家取消',
        source='platform', actor='tester', moment=MOMENT)

    assert result['cancelled'] is True
    assert result['idempotent'] is False
    assert result['released_reservation_ids'] == [reservation_id]
    assert result['released_hold_ids'] == [route_hold_id]
    assert result['feedback']['synced'] is True
    assert result['feedback']['external_ref'] == 'TB-CANCEL:EXT-100'

    order = conn.execute(
        'SELECT status FROM sales_orders WHERE id = 100').fetchone()
    assert order['status'] == 'cancelled'
    rsv = conn.execute(
        'SELECT status, remark FROM inventory_reservations WHERE id = ?',
        [reservation_id]).fetchone()
    assert rsv['status'] == 'cancelled'
    assert 'cancelled:BUYER_CANCEL' in (rsv['remark'] or '')
    released_hold = conn.execute(
        'SELECT released_at, released_by FROM holds WHERE id = ?',
        [route_hold_id]).fetchone()
    assert released_hold['released_at'] == MOMENT

    cancel_holds = conn.execute(
        "SELECT reason FROM holds WHERE object_type = 'order_cancel' "
        "AND record_id = 100").fetchall()
    assert len(cancel_holds) == 1
    payload = loads_json(cancel_holds[0]['reason'], {})
    assert payload['feedback_synced'] is True
    assert payload['reason_code'] == 'BUYER_CANCEL'

    again = svc.cancel_order(100, actor='tester', moment=MOMENT)
    assert again['idempotent'] is True
    assert again['released_reservation_ids'] == [reservation_id]
    assert again['released_hold_ids'] == [route_hold_id]
    count = conn.execute(
        "SELECT COUNT(*) AS c FROM holds WHERE object_type = 'order_cancel' "
        "AND record_id = 100").fetchone()
    assert count['c'] == 1


def test_cancel_feedback_failure_creates_task_and_retries(monkeypatch):
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)

    def _fail(config, payload):
        return {'accepted': False, 'error_code': 'PLATFORM_BUSY',
                'error_message': '平台繁忙'}

    monkeypatch.setattr(TaobaoAdapter, 'notify_order_cancel',
                        lambda self, config, payload: _fail(config, payload))
    svc = ChannelOrderChangeService(ds)
    first = svc.cancel_order(100, actor='tester', moment=MOMENT)
    assert first['feedback']['synced'] is False
    assert first['feedback']['retryable'] is True
    task = conn.execute(
        'SELECT id, status FROM alert_events WHERE alert_key = ?',
        ['order_cancel_feedback_failed:100']).fetchone()
    assert task['status'] == 'open'

    monkeypatch.setattr(
        TaobaoAdapter, 'notify_order_cancel',
        lambda self, config, payload: {
            'accepted': True, 'external_ref': 'TB-CANCEL:RETRY'})
    retried = svc.cancel_order(100, actor='tester', moment=MOMENT)
    assert retried['idempotent'] is True
    assert retried['feedback']['synced'] is True
    assert retried['feedback']['external_ref'] == 'TB-CANCEL:RETRY'
    task = conn.execute(
        'SELECT status FROM alert_events WHERE alert_key = ?',
        ['order_cancel_feedback_failed:100']).fetchone()
    assert task['status'] == 'resolved'


def test_address_change_editable_applies_directly_and_idempotent():
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 201, order_id=100, status='draft')
    svc = ChannelOrderChangeService(ds)

    result = svc.request_address_change(
        100, changes={'to_address_text': '新地址 1 号'},
        reason_code='reroute', actor='tester', moment=MOMENT)
    assert result['stage'] == 'editable'
    assert result['applied'] is True
    assert result['rebuild_required'] is False
    assert result['applied_fields'] == ['to_address_text']
    assert result['idempotent'] is False

    delivery = conn.execute(
        'SELECT to_address_text, revision_no FROM deliveries WHERE id = 201'
    ).fetchone()
    assert delivery['to_address_text'] == '新地址 1 号'
    assert delivery['revision_no'] == 1
    cr = conn.execute(
        'SELECT * FROM change_requests WHERE id = ?',
        [result['change_request_id']]).fetchone()
    assert cr['status'] == 'applied'
    lines = conn.execute(
        'SELECT field_name, old_value, new_value '
        'FROM change_request_lines WHERE change_request_id = ?',
        [result['change_request_id']]).fetchall()
    assert len(lines) == 1
    assert lines[0]['field_name'] == 'to_address_text'
    assert lines[0]['new_value'] == '新地址 1 号'

    again = svc.request_address_change(
        100, changes={'to_address_text': '新地址 1 号'},
        reason_code='reroute', actor='tester', moment=MOMENT)
    assert again['idempotent'] is True
    assert again['change_request_id'] == result['change_request_id']
    count = conn.execute(
        'SELECT COUNT(*) AS c FROM change_requests').fetchone()
    assert count['c'] == 1


def test_address_change_void_and_rebuild_invalidates_label():
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 202, order_id=100, status='draft',
                  tracking_no='SF123')
    _add_hu(conn, 301, 202, tracking_no='SF123')
    svc = ChannelOrderChangeService(ds)

    result = svc.request_address_change(
        100, changes={'to_address_text': '重建地址'},
        reason_code='reroute', actor='tester', moment=MOMENT)
    assert result['stage'] == 'void_and_rebuild'
    assert result['rebuild_required'] is True
    assert result['voided_hu_ids'] == [301]
    assert result['old_tracking_nos'] == ['SF123']
    assert result.get('task_id')

    hu = conn.execute(
        'SELECT status, voided_at FROM handling_units WHERE id = 301'
    ).fetchone()
    assert hu['status'] == 'void'
    assert hu['voided_at']
    header = conn.execute(
        'SELECT tracking_no, to_address_text FROM deliveries WHERE id = 202'
    ).fetchone()
    assert header['tracking_no'] is None
    assert header['to_address_text'] == '重建地址'
    cr = conn.execute(
        'SELECT status, external_status, external_ref_no '
        'FROM change_requests WHERE id = ?',
        [result['change_request_id']]).fetchone()
    assert cr['status'] == 'applied'
    assert cr['external_status'] == 'label_voided'
    assert cr['external_ref_no'] == 'SF123'
    task = conn.execute(
        'SELECT status, task_kind FROM tasks WHERE code = ?',
        [result['task_id']]).fetchone()
    assert task['status'] == 'pending'
    assert task['task_kind'] == 'channel_waybill_manual'


def test_address_change_intercept_only_requires_capability():
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 203, order_id=100, status='shipped',
                  tracking_no='SF999', carrier_name='sf')
    svc = ChannelOrderChangeService(ds)

    with pytest.raises(OmniError) as missing:
        svc.request_address_change(
            100, changes={}, reason_code='reroute',
            actor='tester', moment=MOMENT)
    assert missing.value.code == 'CARRIER_CAPABILITY_MISSING'

    with pytest.raises(OmniError) as locked:
        svc.request_address_change(
            100, changes={'to_address_text': '改地址'}, reason_code='reroute',
            actor='tester', moment=MOMENT)
    assert locked.value.code == 'DELIVERY_SHIPPED_LOCKED'

    with pytest.raises(OmniError) as closed:
        svc.request_address_change(
            100, changes={}, reason_code='return_to_sender',
            actor='tester', moment=MOMENT)
    assert closed.value.code == 'CHANGE_WINDOW_CLOSED'

    _add_capability(conn, carrier_name='sf', capability='redirect')
    result = svc.request_address_change(
        100, changes={}, reason_code='reroute',
        external_ref_no='CR-REF-1', external_status='requested',
        actor='tester', moment=MOMENT)
    assert result['stage'] == 'intercept_only'
    assert result['applied'] is False
    assert result['external_status'] == 'requested'
    assert result['billed'] is False
    assert result['carrier_capability']['capability'] == 'redirect'
    cr = conn.execute(
        'SELECT status, external_status, external_ref_no '
        'FROM change_requests WHERE id = ?',
        [result['change_request_id']]).fetchone()
    assert cr['status'] == 'submitted'
    assert cr['external_status'] == 'requested'
    assert cr['external_ref_no'] == 'CR-REF-1'


def test_address_change_pending_request_conflict():
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 204, order_id=100, status='draft')
    conn.execute(
        "INSERT INTO change_requests (target_object_type, target_object_id, "
        "status, reason_code, created_at, updated_at) VALUES "
        "('delivery', '204', 'submitted', 'reroute', ?, ?)",
        [MOMENT, MOMENT])
    conn.commit()
    svc = ChannelOrderChangeService(ds)
    with pytest.raises(OmniError) as conflict:
        svc.request_address_change(
            100, changes={'to_address_text': '冲突地址'},
            reason_code='reroute', actor='tester', moment=MOMENT)
    assert conflict.value.code == 'TARGET_HAS_PENDING_REQUEST'
    assert conflict.value.http_status == 409


def test_carrier_result_failure_task_then_success_applies():
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 205, order_id=100, status='shipped',
                  tracking_no='SF205', carrier_name='sf')
    _add_capability(conn, carrier_name='sf', capability='intercept')
    svc = ChannelOrderChangeService(ds)
    created = svc.request_address_change(
        100, changes={}, reason_code='intercept',
        actor='tester', moment=MOMENT)
    cr_id = created['change_request_id']

    failed = svc.record_change_result(
        cr_id, external_ref_no='CR-205', external_status='rejected',
        actor='tester', moment=MOMENT)
    assert failed['applied'] is False
    assert failed['billed'] is False
    task_code = 'order_change_carrier_failed:100:%s' % cr_id
    task = conn.execute(
        'SELECT status FROM alert_events WHERE alert_key = ?',
        [task_code]).fetchone()
    assert task['status'] == 'open'
    cr = conn.execute(
        'SELECT status, external_status FROM change_requests WHERE id = ?',
        [cr_id]).fetchone()
    assert cr['status'] == 'submitted'
    assert cr['external_status'] == 'rejected'

    done = svc.record_change_result(
        cr_id, external_ref_no='CR-205-DONE', external_status='completed',
        fee_amount=12.5, currency='CNY', actor='tester', moment=MOMENT)
    assert done['applied'] is True
    assert done['billed'] is True
    assert done['fee_amount'] == 12.5
    task = conn.execute(
        'SELECT status FROM alert_events WHERE alert_key = ?',
        [task_code]).fetchone()
    assert task['status'] == 'resolved'
    cr = conn.execute(
        'SELECT status, external_status, external_ref_no '
        'FROM change_requests WHERE id = ?', [cr_id]).fetchone()
    assert cr['status'] == 'applied'
    assert cr['external_status'] == 'completed'
    assert cr['external_ref_no'] == 'CR-205-DONE'
    hold = conn.execute(
        "SELECT reason FROM holds WHERE object_type = 'order_change' "
        "AND record_id = 100 AND rule_key LIKE ? ORDER BY id DESC LIMIT 1",
        ['change:100:205:%']).fetchone()
    payload = loads_json(hold['reason'], {})
    assert payload['external_status'] == 'completed'
    assert payload['billed'] is True


def test_shortage_cancel_and_refund_via_promise_service_and_idempotent():
    conn, ds, shop_id = _env()
    line_id = _create_order(conn, 100, shop_id)
    conn.execute(
        'INSERT INTO fulfillment_orders (id, fulfillment_no, order_id, '
        "fulfillment_type, status, created_at, updated_at, tenant_id) "
        "VALUES (301, 'FO301', 100, 'delivery', 'processing', ?, ?, 1)",
        [MOMENT, MOMENT])
    conn.execute(
        'INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, '
        'fulfillment_line_no, order_line_id, item_id, uom_id, location_id, '
        'qty_requested, qty_allocated, qty_shipped, qty_fulfilled, '
        'qty_cancelled, status, created_at, updated_at, tenant_id) '
        "VALUES (401, 301, '1', ?, ?, 3, ?, 2, 2, 0, 0, 0, 'pending', ?, ?, 1)",
        [line_id, ITEM_ID, LOCATION_ID, MOMENT, MOMENT])
    conn.commit()
    svc = ChannelOrderChangeService(ds)

    result = svc.handle_shortage(
        100, fulfillment_line_id=401, short_qty=1, reason='damaged',
        strategy='cancel_and_refund', actor='tester', moment=MOMENT)
    assert result['handled'] is True
    assert result['action'] == 'cancel_and_refund'
    assert result['refund_request']
    assert result['refund_request']['qty'] == 1.0
    assert result['refund_request']['status'] == 'requested'
    line = conn.execute(
        'SELECT qty_cancelled, status FROM fulfillment_order_lines '
        'WHERE id = 401').fetchone()
    assert line['qty_cancelled'] == 1.0
    assert line['status'] == 'pending'

    again = svc.handle_shortage(
        100, fulfillment_line_id=401, short_qty=1, reason='damaged',
        strategy='cancel_and_refund', actor='tester', moment=MOMENT)
    assert again['idempotent'] is True
    assert again['action'] == 'cancel_and_refund'
    line = conn.execute(
        'SELECT qty_cancelled FROM fulfillment_order_lines WHERE id = 401'
    ).fetchone()
    assert line['qty_cancelled'] == 1.0


def test_shortage_without_fulfillment_line_creates_manual_task():
    conn, ds, shop_id = _env()
    _create_order(conn, 101, shop_id)
    svc = ChannelOrderChangeService(ds)
    result = svc.handle_shortage(101, actor='tester', moment=MOMENT)
    assert result['handled'] is False
    assert result['status'] == 'manual'
    assert result['task_id'] == 'order_shortage_manual:101'
    task = conn.execute(
        'SELECT status, alert_type FROM alert_events WHERE alert_key = ?',
        ['order_shortage_manual:101']).fetchone()
    assert task['status'] == 'open'
    assert task['alert_type'] == 'channel_order_exception'


def test_ingest_platform_cancel_event_cancels_order():
    conn, ds, shop_id = _env()
    line_id = _create_order(conn, 100, shop_id)
    _add_reservation(conn, line_id)
    ingest = ChannelIngestService(ds)
    received = ingest.receive_event(
        shop_id, 'order_cancel_push',
        {'tid': 'EXT-100', 'reason_code': 'BUYER_CANCEL',
         'reason': '买家发起退款'},
        external_event_id='EV-CANCEL-100', actor='tester')
    event_id = received.get('id') or received.get('event', {}).get('id')
    processed = ingest.process_event(event_id, actor='tester')
    assert processed['processed'] is True
    order = conn.execute(
        'SELECT status FROM sales_orders WHERE id = 100').fetchone()
    assert order['status'] == 'cancelled'
    rsv = conn.execute(
        'SELECT status FROM inventory_reservations WHERE id = 1').fetchone()
    assert rsv['status'] == 'cancelled'


def test_api_cancel_address_change_shortage_and_carrier_result(monkeypatch):
    conn, ds, shop_id = _env()
    _create_order(conn, 100, shop_id)
    _add_delivery(conn, 206, order_id=100, status='draft')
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
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'})

    changed = client.post('/api/ecommerce/orders/100/address-change', json={
        'changes': {'to_address_text': 'API 新地址'},
        'reason_code': 'reroute', 'now': MOMENT})
    assert changed.status_code == 200
    body = changed.get_json()['data']
    assert body['stage'] == 'editable'
    assert body['applied'] is True

    invalid = client.post('/api/ecommerce/orders/100/address-change', json={
        'changes': {'bad_field': 'x'}, 'now': MOMENT})
    assert invalid.status_code == 400

    shortage = client.post('/api/ecommerce/orders/100/shortage', json={
        'now': MOMENT})
    assert shortage.status_code == 200
    assert shortage.get_json()['data']['status'] == 'manual'

    cancelled = client.post('/api/ecommerce/orders/100/cancel', json={
        'reason_code': 'BUYER_CANCEL', 'now': MOMENT})
    assert cancelled.status_code == 200
    data = cancelled.get_json()['data']
    assert data['cancelled'] is True
    assert data['order_status'] == 'cancelled'

    missing = client.post(
        '/api/ecommerce/change-requests/9999/carrier-result',
        json={'external_status': 'completed', 'now': MOMENT})
    assert missing.status_code == 404
