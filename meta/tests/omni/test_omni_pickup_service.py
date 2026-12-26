# ALLOW_RAW_SQL: 自提/时段单测直建内存表并查询副作用
# -*- coding: utf-8 -*-
"""全渠道 O2-T3 · 自提门店/时段/核销部分提货/到期回收/路边签到/工作台测试。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api.omni_api import init_services, omni_bp, omni_compat_bp
from meta.services.auth_middleware import token_blacklist_service
from meta.services.omni_common import OmniError
from meta.services.omni_pickup_service import OmniPickupService
from meta.services.omni_profile_service import OmniProfileService
from meta.services.omni_store_fulfillment_service import (
    OmniStoreFulfillmentService,
)
from meta.services.token_service import TokenService
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, add_balance, build_omni_conn,
)

pytestmark = pytest.mark.unit

EXTRA_TABLES = """
CREATE TABLE IF NOT EXISTS delivery_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER NOT NULL,
    window_start DATETIME, window_end DATETIME,
    capacity INTEGER NOT NULL DEFAULT 0,
    reserved_qty INTEGER NOT NULL DEFAULT 0,
    cutoff_at DATETIME,
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS fulfillment_pickups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    pickup_code VARCHAR(40) NOT NULL,
    pickup_mode VARCHAR(20) NOT NULL DEFAULT 'in_store',
    pickup_location_id INTEGER,
    authorized_pickup_name VARCHAR(60),
    authorized_pickup_phone VARCHAR(30),
    ready_at DATETIME, pickup_expires_at DATETIME,
    picked_up_at DATETIME, pickup_operator_id VARCHAR(60),
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    created_by VARCHAR(200), updated_by VARCHAR(200),
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, pickup_code)
);
CREATE TABLE IF NOT EXISTS fulfillment_pickup_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_pickup_id INTEGER NOT NULL,
    fulfillment_line_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    qty_picked REAL NOT NULL,
    picked_at DATETIME NOT NULL,
    operator_id VARCHAR(60),
    idempotency_key VARCHAR(80) NOT NULL,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    location_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER DEFAULT 3,
    qty_requested REAL NOT NULL DEFAULT 0,
    qty_fulfilled REAL NOT NULL DEFAULT 0,
    qty_cancelled REAL NOT NULL DEFAULT 0,
    status VARCHAR(30) DEFAULT 'pending',
    picked_up_at DATETIME,
    created_at DATETIME, updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), title VARCHAR(200),
    description TEXT, type VARCHAR(200), status VARCHAR(200),
    priority VARCHAR(200), executor_type VARCHAR(200),
    task_kind VARCHAR(40), inputs TEXT, created_by VARCHAR(200),
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status VARCHAR(20) DEFAULT 'open',
    demand_object_type VARCHAR(40),
    demand_object_id INTEGER
);
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, object_type VARCHAR(200) NOT NULL,
    record_id INTEGER NOT NULL, rule_key VARCHAR(200) NOT NULL,
    code VARCHAR(200), reason VARCHAR(200), applied_by VARCHAR(200),
    applied_at DATETIME NOT NULL, released_by VARCHAR(200),
    released_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _setup(curbside: bool = False):
    conn, ds = build_omni_conn(profile_overrides={
        'is_instant_delivery_enabled': False,
        'is_curbside_enabled': curbside})
    conn.executescript(EXTRA_TABLES)
    conn.commit()
    add_balance(ds, 10)
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
        "location_id, item_id, qty_requested, status, created_at) "
        "VALUES (10, 700, 7, ?, 5, 'pending', '2026-12-15 10:00:00')",
        [ITEM_ID])
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
        "location_id, item_id, qty_requested, status, created_at) "
        "VALUES (11, 700, 7, ?, 3, 'pending', '2026-12-15 10:00:00')",
        [ITEM_ID])
    conn.commit()
    return conn, ds


class _FakeReservationService:
    def __init__(self):
        self.released = []

    def release_reservation(self, reservation_id, reason=''):
        self.released.append(reservation_id)
        return {'id': reservation_id, 'status': 'cancelled'}


def test_query_stores_capability_atp_and_curbside():
    _conn, ds = _setup(curbside=False)
    service = OmniPickupService(ds)
    items = [{'item_id': ITEM_ID, 'qty': 2}]
    found = service.query_stores(items, distances={LOCATION_ID: 1.5})
    assert len(found) == 1
    assert found[0]['location_id'] == LOCATION_ID
    assert found[0]['distance_km'] == 1.5
    assert found[0]['is_bopis_enabled'] is True
    assert found[0]['items'][0]['atp'] == 10
    assert service.query_stores([{'item_id': ITEM_ID, 'qty': 20}]) == []
    assert service.query_stores(items, mode='curbside') == []
    profile = OmniProfileService(ds).get_by_location(LOCATION_ID)
    OmniProfileService(ds).update_profile(
        profile['id'], {'is_curbside_enabled': True}, actor='tester')
    curbside = service.query_stores(items, mode='curbside')
    assert len(curbside) == 1 and curbside[0]['is_curbside_enabled'] is True


def test_slots_reserve_no_oversell_release_and_cutoff():
    _conn, ds = _setup()
    service = OmniPickupService(ds)
    ds.execute(
        'INSERT INTO delivery_slots (id, location_id, window_start, '
        'window_end, capacity, reserved_qty, cutoff_at, tenant_id) VALUES '
        "(1, 7, '2026-12-15 10:00:00', '2026-12-15 11:00:00', 2, 0, "
        "'2099-01-01 00:00:00', 1)")
    ds.execute(
        'INSERT INTO delivery_slots (id, location_id, window_start, '
        'window_end, capacity, reserved_qty, cutoff_at, tenant_id) VALUES '
        "(2, 7, '2026-12-15 11:00:00', '2026-12-15 12:00:00', 1, 0, "
        "'2000-01-01 00:00:00', 1)")
    slots = service.query_slots(LOCATION_ID, day='2026-12-15')
    by_id = {slot['slot_id']: slot for slot in slots}
    assert by_id[1]['selectable'] is True and by_id[1]['remaining'] == 2
    assert by_id[2]['selectable'] is False
    assert service.reserve_slot(1, 1)['remaining'] == 1
    assert service.reserve_slot(1, 1)['remaining'] == 0
    with pytest.raises(OmniError) as exc:
        service.reserve_slot(1, 1)
    assert exc.value.code == 'PICKUP_SLOT_FULL'
    assert exc.value.http_status == 409
    assert service.release_slot(1, 1)['remaining'] == 1
    # 幂等键占用/释放：重复请求不重复扣减
    key = 'order:500:slot:1'
    first = service.reserve_slot(1, 1, idempotency_key=key, actor='tester',
                                 moment='2026-12-15 10:00:00')
    assert first['idempotent'] is False and first['remaining'] == 0
    assert first['hold_id']
    replay = service.reserve_slot(1, 1, idempotency_key=key, actor='tester',
                                  moment='2026-12-15 10:00:01')
    assert replay['idempotent'] is True and replay['remaining'] == 0
    release_first = service.release_slot(
        1, 1, idempotency_key=key, actor='tester',
        moment='2026-12-15 10:05:00')
    assert release_first['idempotent'] is False
    assert release_first['remaining'] == 1
    release_replay = service.release_slot(
        1, 1, idempotency_key=key, actor='tester',
        moment='2026-12-15 10:05:01')
    assert release_replay['idempotent'] is True
    assert release_replay['remaining'] == 1
    with pytest.raises(OmniError) as exc:
        service.reserve_slot(1, 1, idempotency_key=key)
    assert exc.value.code == 'PICKUP_SLOT_KEY_RELEASED'
    with pytest.raises(OmniError) as exc:
        service.release_slot(1, 1, idempotency_key='order:999:slot:1')
    assert exc.value.code == 'PICKUP_SLOT_HOLD_NOT_FOUND'
    # 订单取消/支付超时按订单前缀批量释放 + pickup_slot_release task
    order_key = 'order:600:slot:1'
    service.reserve_slot(1, 1, idempotency_key=order_key, actor='tester',
                         moment='2026-12-15 10:10:00')
    released = service.release_order_slots(
        600, reason='payment_timeout', actor='tester',
        moment='2026-12-15 10:20:00')
    assert len(released['released']) == 1
    assert released['released'][0]['idempotency_key'] == order_key
    assert released['released'][0]['remaining'] == 1
    assert released['task_id']
    task = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'pickup_slot_release'")[0]
    assert task['alert_key'] == 'pickup_slot_release:order:600'
    replay = service.release_order_slots(600, moment='2026-12-15 10:20:01')
    assert replay['released'] == []
    with pytest.raises(OmniError) as exc:
        service.reserve_slot(2, 1)
    assert exc.value.code == 'PICKUP_SLOT_CUTOFF'


def test_pickup_lifecycle_partial_full_and_idempotent_confirm():
    _conn, ds = _setup()
    service = OmniPickupService(ds)
    created = service.create_pickup(
        700, LOCATION_ID, lines=[{'fulfillment_line_id': 10}],
        authorized_pickup_name='张三', authorized_pickup_phone='13800000000',
        actor='tester')
    assert created['created'] is True
    pickup = created['pickup']
    pickup_id = pickup['id']
    assert pickup['status'] == 'pending'
    assert pickup['authorized_pickup_name'] == '张*'
    assert pickup['authorized_pickup_phone'] == '138****00'
    assert pickup['pickup_code']
    replay_create = service.create_pickup(700, LOCATION_ID)
    assert replay_create['idempotent'] is True
    assert replay_create['pickup']['id'] == pickup_id

    ready = service.mark_ready(pickup_id, keep_hours=48, actor='tester')
    assert ready['status'] == 'ready' and ready['ready_at']
    assert ready['pickup_expires_at']

    with pytest.raises(OmniError) as exc:
        service.confirm_pickup(pickup_id, 'WRONG', [
            {'fulfillment_line_id': 10, 'qty_picked': 2}], 'IDEM-BAD')
    assert exc.value.code == 'PICKUP_CODE_INVALID'
    with pytest.raises(OmniError) as exc:
        service.confirm_pickup(
            pickup_id, ready['pickup_code'],
            [{'fulfillment_line_id': 10, 'qty_picked': 2}], 'IDEM-BAD2',
            authorized_pickup_phone='13900000000')
    assert exc.value.code == 'PICKUP_AUTHORIZED_MISMATCH'

    partial = service.confirm_pickup(
        pickup_id, ready['pickup_code'],
        [{'fulfillment_line_id': 10, 'qty_picked': 2}], 'IDEM-1',
        operator_id='op1')
    assert partial['confirmed'] is True
    assert partial['pickup']['status'] == 'ready'
    line10 = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE id = 10')[0]
    assert line10['status'] == 'partially_fulfilled'
    assert line10['qty_fulfilled'] == 2
    replay = service.confirm_pickup(
        pickup_id, ready['pickup_code'],
        [{'fulfillment_line_id': 10, 'qty_picked': 2}], 'IDEM-1',
        operator_id='op1')
    assert replay['idempotent'] is True
    assert ds.query('SELECT COUNT(*) AS c FROM fulfillment_pickup_lines '
                    'WHERE fulfillment_pickup_id = ?', [pickup_id])[0]['c'] == 1
    assert ds.query(
        'SELECT qty_fulfilled FROM fulfillment_order_lines WHERE id = 10'
    )[0]['qty_fulfilled'] == 2

    final = service.confirm_pickup(
        pickup_id, ready['pickup_code'],
        [{'fulfillment_line_id': 10, 'qty_picked': 3},
         {'fulfillment_line_id': 11, 'qty_picked': 3}], 'IDEM-2',
        operator_id='op1')
    assert final['pickup']['status'] == 'completed'
    assert final['pickup']['picked_up_at']
    statuses = {row['id']: row for row in ds.query(
        'SELECT id, status, qty_fulfilled FROM fulfillment_order_lines')}
    assert statuses[10]['status'] == 'picked_up'
    assert statuses[10]['qty_fulfilled'] == 5
    assert statuses[11]['status'] == 'picked_up'
    assert statuses[11]['qty_fulfilled'] == 3


def test_expire_pickup_releases_reservations_and_notifies():
    conn, ds = _setup()
    service = OmniPickupService(ds)
    pickup_id = service.create_pickup(700, LOCATION_ID)['pickup']['id']
    service.mark_ready(pickup_id, keep_hours=1, actor='tester')
    conn.execute(
        "INSERT INTO inventory_reservations (id, reservation_no, org_id, "
        "item_id, uom_id, demand_object_type, demand_object_id, "
        "qty_reserved, peg_type, status, reservation_key, location_id, "
        "created_at) VALUES (101, 'RES-101', 1, ?, 3, 'fulfillment_line', 10, "
        "1, 'hard', 'open', 'fol:10', 7, '2026-12-15 10:00:00')", [ITEM_ID])
    conn.commit()
    fake = _FakeReservationService()
    service._reservation_svc = fake
    result = service.expire_pickups('2099-01-01 00:00:00')
    assert pickup_id in result['expired_ids']
    assert fake.released == [101]
    assert service.get_pickup(pickup_id)['status'] == 'expired'
    task = ds.query(
        "SELECT * FROM tasks WHERE code = ?",
        ['pickup:%s:expired' % pickup_id])
    assert len(task) == 1
    assert task[0]['task_kind'] == 'pickup_verify'


def test_curbside_checkin_idempotent_and_workspace_masking():
    _conn, ds = _setup(curbside=True)
    service = OmniPickupService(ds)
    created = service.create_pickup(
        700, LOCATION_ID, pickup_mode='curbside',
        authorized_pickup_name='李四', authorized_pickup_phone='13912345678')
    pickup_id = created['pickup']['id']
    service.mark_ready(pickup_id, actor='tester')
    checkin = service.checkin_curbside(
        pickup_id, 'CI-1', arrival_at='2026-12-15 10:20:00',
        parking_space_ref='B2', vehicle_plate_mask='沪A***12',
        operator_id='op2')
    assert checkin['checked_in'] is True and checkin['task_id']
    replay = service.checkin_curbside(pickup_id, 'CI-1')
    assert replay['idempotent'] is True
    assert replay['task_id'] == checkin['task_id']
    assert ds.query(
        "SELECT COUNT(*) AS c FROM tasks WHERE task_kind="
        "'curbside_checkin'")[0]['c'] == 1

    workspace_service = OmniStoreFulfillmentService(ds)
    before = {table: ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c']
              for table in ('fulfillment_pickups', 'fulfillment_order_lines')}
    # S4：门店告警（alert_events）计入 open_tasks / open_alerts
    from meta.services.alert_event_service import report as report_alert
    report_alert(ds, 'store_short_pick', 'STORE-ALERT-1', title='门店短拣',
                 payload={'location_id': LOCATION_ID,
                          'fulfillment_line_id': 10})
    workspace = workspace_service.workspace(LOCATION_ID)
    assert workspace['readonly'] is True
    assert workspace['counts']['pickups_ready'] == 1
    assert workspace['counts']['open_alerts'] == 1
    assert workspace['counts']['open_tasks'] >= 2
    assert set(workspace['task_kinds']) == {
        'store_pick', 'store_pack', 'store_handover', 'pickup_verify',
        'curbside_checkin', 'return_inspect', 'replenish'}
    assert set(workspace['alert_types']) == {
        'atp_calibrate', 'offline_conflict', 'channel_off_shelf',
        'store_short_pick', 'promise_recalc', 'pickup_slot_release'}
    pickup = workspace['pickups'][0]
    assert pickup['authorized_pickup_name'] == '李*'
    assert pickup['authorized_pickup_phone'] == '139****78'
    assert '****' in pickup['pickup_code']
    assert '13912345678' not in str(workspace)
    after = {table: ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c']
             for table in ('fulfillment_pickups', 'fulfillment_order_lines')}
    assert before == after  # 工作台只读
    # 门店作业任务幂等
    first = workspace_service.ensure_store_tasks(10, LOCATION_ID)
    assert first == ['fol:10:pick', 'fol:10:pack', 'fol:10:handover']
    assert workspace_service.ensure_store_tasks(10, LOCATION_ID) == []


def test_pickup_api_smoke(monkeypatch):
    _conn, ds = _setup(curbside=True)
    state = {'user': {'user_id': 1, 'username': 'omni_admin',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(TokenService, 'verify_token',
                        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(omni_bp)
    app.register_blueprint(omni_compat_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer omni-test-token'})
    stores = client.post('/api/omni/pickup/stores/query', json={
        'items': [{'item_id': ITEM_ID, 'qty': 1}], 'distances': {7: 2.0}})
    assert stores.status_code == 200
    assert stores.get_json()['data']['total'] == 1
    created = client.post('/api/omni/pickup', json={
        'fulfillment_order_id': 700, 'pickup_location_id': 7,
        'lines': [{'fulfillment_line_id': 10}],
        'authorized_pickup_name': '王五'})
    assert created.status_code == 201
    pickup = created.get_json()['data']['pickup']
    assert client.post('/api/omni/pickup/%s/ready' % pickup['id'],
                       json={}).status_code == 200
    confirmed = client.post('/api/omni/pickup/confirm', json={
        'pickup_id': pickup['id'], 'pickup_code': pickup['pickup_code'],
        'items': [{'fulfillment_line_id': 10, 'qty_picked': 2}],
        'idempotency_key': 'API-IDEM-1'})
    assert confirmed.status_code == 200
    assert confirmed.get_json()['data']['pickup']['status'] == 'ready'
    workspace = client.get('/api/omni/store-workspace',
                           query_string={'location_id': 7})
    assert workspace.status_code == 200
    data = workspace.get_json()['data']
    assert data['readonly'] is True
    assert {'daily_capacity_qty', 'today_assigned_qty', 'open_order_qty',
            'max_open_orders', 'remaining_capacity',
            'load_ratio'} <= set(data['store_capacity_view'])
    # spec 别名 /api/omni/store/workspace
    alias = client.get('/api/omni/store/workspace',
                       query_string={'location_id': 7})
    assert alias.status_code == 200
    # 权限码缺失 → 403
    state['user'] = {'user_id': 2, 'username': 'viewer',
                     'permissions': ['sales_order:read']}
    assert client.get('/api/omni/store/workspace',
                      query_string={'location_id': 7}).status_code == 403
    # 本店数据范围校验：仅授权门店 8 时访问 7 被拒
    state['user'] = {'user_id': 3, 'username': 'store_manager',
                     'permissions': ['task:read'],
                     'data_scope_location_ids': [8]}
    denied = client.get('/api/omni/store/workspace',
                        query_string={'location_id': 7})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'OMNI_DATA_SCOPE_DENIED'
    state['user'] = {'user_id': 3, 'username': 'store_manager',
                     'permissions': ['task:read'],
                     'data_scope_location_ids': [7]}
    assert client.get('/api/omni/store/workspace',
                      query_string={'location_id': 7}).status_code == 200


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
