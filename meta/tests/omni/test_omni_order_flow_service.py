# ALLOW_RAW_SQL: O2-T5 订单自动路由/回传测试直建内存库表并直查履约/任务/回执
# -*- coding: utf-8 -*-
"""O2-T5 · 订单接入自动审单路由、自提联动与履约回传幂等测试。"""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from types import SimpleNamespace

import pytest

from meta.core.action_context import ActionResult
from meta.migrations import v589__ecommerce_delivery_restriction as v589
from meta.migrations import v588__omni_fulfillment_seed as v588
from meta.migrations.v587__ecommerce_channel_metadata import (
    migrate_conn as migrate_v587,
)
from meta.services.channel_common import OmniError
from meta.services.channel_shop_service import ChannelShopService
from meta.services.billing_plan_service import BillingPlanService
from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.services.omni_pickup_service import OmniPickupService
from meta.services.sales_order_guard_interceptor import (
    SalesOrderGuardInterceptor,
)
from meta.tests.ecommerce.ecommerce_fixtures import (
    CONNECTION_ID, ITEM_ID, LOCATION_ID,
)
from meta.tests.omni.omni_fixtures import (
    add_balance, add_rule, build_omni_conn,
)

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'
OTHER_LOCATION_ID = 8

EXTRA_TABLES = """
CREATE TABLE IF NOT EXISTS enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS enum_values (
    enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
    sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
    created_at TEXT, PRIMARY KEY (enum_type_id, code)
);
CREATE TABLE IF NOT EXISTS permissions (
    code TEXT PRIMARY KEY, name TEXT, resource_type TEXT, action TEXT
);
CREATE TABLE IF NOT EXISTS integration_connection (
    id INTEGER PRIMARY KEY, name VARCHAR(100), enabled INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS approvals (id INTEGER PRIMARY KEY, status VARCHAR(20));
CREATE TABLE IF NOT EXISTS sales_orders (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL, order_date DATETIME NOT NULL,
    customer_account_id INTEGER NOT NULL, org_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL, currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1, header_discount_amount REAL DEFAULT 0,
    header_surcharge_amount REAL DEFAULT 0, net_amount REAL DEFAULT 0,
    tax_amount REAL DEFAULT 0, gross_amount REAL DEFAULT 0,
    pricing_status VARCHAR(200) DEFAULT 'determined',
    status VARCHAR(200) DEFAULT 'draft', approval_status VARCHAR(20) DEFAULT 'not_required',
    fulfillment_status VARCHAR(20) DEFAULT 'not_started',
    billing_status VARCHAR(16) DEFAULT 'none', description TEXT,
    channel VARCHAR(20), order_source VARCHAR(40), source_order_no VARCHAR(64),
    created_at DATETIME, updated_at DATETIME, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sales_order_lines (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL, line_type_id INTEGER NOT NULL,
    item_id INTEGER, description VARCHAR(200), qty REAL NOT NULL,
    uom_id INTEGER NOT NULL, unit_price REAL, net_amount REAL,
    gross_amount REAL, status VARCHAR(200) DEFAULT 'open',
    created_at DATETIME, updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, object_type VARCHAR(200) NOT NULL,
    record_id INTEGER NOT NULL, rule_key VARCHAR(200) NOT NULL,
    code VARCHAR(200), reason TEXT, applied_by VARCHAR(200),
    applied_at DATETIME NOT NULL, released_by VARCHAR(200),
    released_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), title VARCHAR(200) NOT NULL,
    description TEXT, type VARCHAR(200) DEFAULT 'task',
    status VARCHAR(200) DEFAULT 'pending', priority VARCHAR(200) DEFAULT 'P2',
    executor_type VARCHAR(200) NOT NULL DEFAULT 'human',
    task_kind VARCHAR(40), inputs TEXT, created_by VARCHAR(200),
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS fulfillment_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, fulfillment_no VARCHAR(32) NOT NULL,
    order_id INTEGER NOT NULL, document_type_id INTEGER,
    customer_account_id INTEGER, source_object_type VARCHAR(200),
    source_object_id INTEGER, execution_channel VARCHAR(200),
    direction VARCHAR(200), source_profile_key VARCHAR(80),
    fulfillment_type VARCHAR(200) NOT NULL DEFAULT 'delivery',
    status VARCHAR(200) NOT NULL DEFAULT 'draft', planned_date DATETIME,
    notes VARCHAR(500), created_by VARCHAR(200), updated_by VARCHAR(200),
    created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    fulfillment_line_no VARCHAR(40) NOT NULL, order_line_id INTEGER NOT NULL,
    source_line_object_type VARCHAR(200), source_line_id INTEGER,
    parent_line_id INTEGER, split_seq INTEGER NOT NULL DEFAULT 1,
    change_version INTEGER NOT NULL DEFAULT 1, item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL, location_id INTEGER,
    qty_requested REAL NOT NULL, qty_allocated REAL NOT NULL DEFAULT 0,
    qty_shipped REAL NOT NULL DEFAULT 0, qty_fulfilled REAL NOT NULL DEFAULT 0,
    qty_cancelled REAL NOT NULL DEFAULT 0,
    qty_backordered REAL NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'pending',
    split_reason VARCHAR(32), promised_ship_date DATETIME,
    promised_delivery_date DATETIME, decision_key VARCHAR(120),
    decided_at DATETIME, picked_up_at DATETIME, created_by VARCHAR(200),
    updated_by VARCHAR(200),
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
CREATE TABLE IF NOT EXISTS delivery_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER, slot_date TEXT, start_time TEXT, end_time TEXT,
    capacity INTEGER DEFAULT 10, used INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_no TEXT,
    status TEXT DEFAULT 'active',
    demand_object_type TEXT,
    demand_object_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_no VARCHAR(64), doc_type VARCHAR(32), direction VARCHAR(32),
    status VARCHAR(32) DEFAULT 'draft',
    order_id INTEGER, waybill_no VARCHAR(64), tracking_no VARCHAR(64),
    carrier_id INTEGER, carrier_name VARCHAR(100),
    from_location_id INTEGER, external_ref VARCHAR(128),
    created_by VARCHAR(200), created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
"""


def _setup():
    conn, ds = build_omni_conn(
        profile_overrides={'is_instant_delivery_enabled': False})
    conn.executescript(EXTRA_TABLES)
    conn.execute(
        'INSERT OR IGNORE INTO integration_connection (id, name, enabled) '
        "VALUES (?, '淘宝连接', 1)", [CONNECTION_ID])
    conn.commit()
    with redirect_stdout(io.StringIO()):
        migrate_v587(conn)
        v589.migrate_conn(conn)
    conn.commit()
    add_balance(ds, 20)
    add_rule(
        ds, 'ROUTE_ECOM_DEFAULT', 'route', {},
        {'type': 'select_store',
         'params': {'weights': {'distance': 1}, 'allow_split': True}},
        channel='ecommerce', priority=1000)
    shop_service = ChannelShopService(ds)
    shop = shop_service.create_shop({
        'channel_code': 'taobao', 'shop_name': '淘宝旗舰店',
        'external_shop_id': 'TB-001', 'connection_id': CONNECTION_ID,
        'default_location_id': LOCATION_ID,
        'waybill_account_ref': 'WBACC-1',
    }, actor='tester')
    shop_id = int(shop['id'])
    shop_service.transition(shop_id, 'activate', actor='tester')
    return conn, ds, shop_id


def _create_order(conn, order_id: int = 100, shop_id: int = None,
                  qty: float = 2, channel: str = 'ecommerce',
                  with_ext: bool = True, external_order_no: str = None) -> int:
    net = qty * 100
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, document_type_id, order_date, "
        "customer_account_id, org_id, sales_org_id, currency_id, exchange_rate, "
        "net_amount, gross_amount, channel, order_source, source_order_no, "
        "status, created_at, updated_at, tenant_id) VALUES "
        "(?, ?, 1, '2026-12-15', 1, 1, 1, 1, 1, ?, ?, ?, 'taobao', "
        "?, 'draft', ?, ?, 1)",
        [order_id, 'EC%s' % order_id, net, net, channel,
         'EXT-%s' % order_id if with_ext else 'SELF-%s' % order_id,
         MOMENT, MOMENT])
    cursor = conn.execute(
        "INSERT INTO sales_order_lines (order_id, line_no, line_type_id, "
        "item_id, qty, uom_id, unit_price, net_amount, gross_amount, status, "
        "created_at, updated_at) VALUES (?, '000001', 1, ?, ?, 3, 100, ?, ?, "
        "'open', ?, ?)",
        [order_id, ITEM_ID, qty, net, net, MOMENT, MOMENT])
    line_id = int(cursor.lastrowid)
    if with_ext and shop_id:
        conn.execute(
            'INSERT INTO channel_order_exts (sales_order_id, shop_id, '
            'external_order_no, external_status, is_pre_sale, created_at, '
            'updated_at, tenant_id) VALUES (?, ?, ?, '
            "'WAIT_SELLER_SEND_GOODS', 0, ?, ?, 1)",
            [order_id, shop_id,
             external_order_no or 'EXT-%s' % order_id, MOMENT, MOMENT])
    conn.commit()
    return line_id


def test_platform_order_intake_auto_routes_and_idempotent():
    conn, ds, shop_id = _setup()
    _create_order(conn, 100, shop_id)
    flow = OmniOrderFlowService(ds)
    result = flow.intake_order(100, actor='tester', moment=MOMENT)
    assert result['status'] == 'routed'
    assert result['routed'] is True
    order = ds.query('SELECT * FROM sales_orders WHERE id = 100')[0]
    assert order['status'] == 'confirmed'
    fos = ds.query('SELECT * FROM fulfillment_orders WHERE order_id = 100')
    assert len(fos) == 1
    lines = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE fulfillment_order_id = ?',
        [int(fos[0]['id'])])
    assert len(lines) == 1
    assert int(lines[0]['location_id']) == LOCATION_ID
    assert float(lines[0]['qty_requested']) == 2
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind IN "
        "('store_pick', 'store_pack', 'store_handover') ORDER BY code")
    assert len(tasks) == 3
    again = flow.intake_order(100, actor='tester', moment=MOMENT)
    assert again['status'] == 'routed'
    assert len(ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 100')) == 1
    assert len(ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE fulfillment_order_id = ?',
        [int(fos[0]['id'])])) == 1
    assert len(ds.query(
        "SELECT * FROM tasks WHERE task_kind IN "
        "('store_pick', 'store_pack', 'store_handover')")) == 3


def test_intake_holds_when_review_unpaid():
    conn, ds, shop_id = _setup()
    _create_order(conn, 101, shop_id)
    flow = OmniOrderFlowService(ds)
    result = flow.intake_order(
        101, context={'payment_status': 'unpaid'}, actor='tester', moment=MOMENT)
    assert result['status'] == 'held'
    assert result['routed'] is False
    assert result['reason_code'] == 'PAYMENT_NOT_PAID'
    order = ds.query('SELECT * FROM sales_orders WHERE id = 101')[0]
    assert order['status'] == 'draft'
    assert not ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 101')


def test_self_order_shipment_feedback_and_idempotent():
    conn, ds, _shop_id = _setup()
    _create_order(conn, 102, with_ext=False, channel='ecommerce')
    flow = OmniOrderFlowService(ds)
    intake = flow.intake_order(102, actor='tester', moment=MOMENT)
    assert intake['status'] == 'routed'
    shipment = {'shipment_no': 'SELF-S1', 'waybill_no': 'W-SELF-1'}
    first = flow.report_shipment(
        102, shipment, actor='tester', moment=MOMENT)
    assert first['synced'] is True
    assert first['channel'] == 'self'
    assert first['external_ref'] == 'SELF:ship:SELF-S1'
    assert first['idempotent'] is False
    deliveries = ds.query('SELECT * FROM deliveries WHERE order_id = 102')
    assert len(deliveries) == 1
    assert deliveries[0]['waybill_no'] == 'W-SELF-1'
    lines = ds.query(
        'SELECT fol.* FROM fulfillment_order_lines fol JOIN fulfillment_orders fo '
        'ON fol.fulfillment_order_id = fo.id WHERE fo.order_id = 102')
    assert lines and lines[0]['status'] == 'shipped'
    repeat = flow.report_shipment(
        102, shipment, actor='tester', moment=MOMENT)
    assert repeat['synced'] is True
    assert repeat['idempotent'] is True
    assert len(ds.query('SELECT * FROM deliveries WHERE order_id = 102')) == 1
    trace = flow.order_trace(102)
    assert len(trace['deliveries']) == 1
    assert len(trace['feedback']) == 1


def test_platform_shipment_feedback_failure_task_and_retry():
    conn, ds, shop_id = _setup()
    _create_order(conn, 103, shop_id)
    flow = OmniOrderFlowService(ds)
    assert flow.intake_order(103, actor='tester', moment=MOMENT)['routed']
    failed = flow.report_shipment(
        103, {'shipment_no': 'S3'}, actor='tester', moment=MOMENT)
    assert failed['synced'] is False
    assert failed['status'] == 'failed'
    assert failed['task_id']
    assert 'WAYBILL_REQUIRED' in str(failed['error'])
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'channel_order_exception' "
        "AND alert_key = ?", [failed['task_id']])
    assert len(tasks) == 1 and tasks[0]['status'] == 'open'
    assert not ds.query('SELECT * FROM deliveries WHERE order_id = 103')
    lines = ds.query(
        'SELECT fol.* FROM fulfillment_order_lines fol '
        'JOIN fulfillment_orders fo ON fol.fulfillment_order_id = fo.id '
        'WHERE fo.order_id = 103')
    assert lines[0]['status'] != 'shipped'
    retried = flow.report_shipment(
        103, {'shipment_no': 'S3', 'waybill_no': 'W3'},
        actor='tester', moment=MOMENT)
    assert retried['synced'] is True
    assert retried['channel'] == 'taobao'
    assert retried['external_ref'] == 'TB-SHIP:S3'
    deliveries = ds.query('SELECT * FROM deliveries WHERE order_id = 103')
    assert len(deliveries) == 1
    assert deliveries[0]['external_ref'] == 'TB-SHIP:S3'
    resolved = ds.query(
        'SELECT status FROM alert_events WHERE alert_key = ?',
        [failed['task_id']])
    assert len(resolved) == 1 and resolved[0]['status'] == 'resolved'
    again = flow.report_shipment(
        103, {'shipment_no': 'S3', 'waybill_no': 'W3'},
        actor='tester', moment=MOMENT)
    assert again['idempotent'] is True
    assert len(ds.query('SELECT * FROM deliveries WHERE order_id = 103')) == 1


def test_pickup_order_intake_and_pickup_feedback():
    conn, ds, shop_id = _setup()
    _create_order(conn, 104, shop_id)
    flow = OmniOrderFlowService(ds)
    result = flow.intake_order(
        104, context={'delivery_mode': 'pickup'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'routed'
    assert result['delivery_mode'] == 'pickup'
    pickups = ds.query(
        'SELECT * FROM fulfillment_pickups ORDER BY id')
    assert len(pickups) == 1
    pickup_id = int(pickups[0]['id'])
    assert pickups[0]['status'] == 'pending'
    fo = ds.query('SELECT * FROM fulfillment_orders WHERE order_id = 104')[0]
    assert fo['fulfillment_type'] == 'pickup'
    codes = {row['code'] for row in ds.query('SELECT code FROM tasks')}
    assert 'pickup:%s:verify' % pickup_id in codes
    assert 'pickup:%s:store_pick' % pickup_id in codes
    with pytest.raises(OmniError) as excinfo:
        flow.report_pickup_completed(104, pickup_id=pickup_id, moment=MOMENT)
    assert excinfo.value.code == 'PICKUP_NOT_COMPLETED'
    pickup_service = OmniPickupService(ds)
    pickup_service.mark_ready(pickup_id, actor='tester')
    line = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE fulfillment_order_id = ?',
        [int(fo['id'])])[0]
    pickup_service.confirm_pickup(
        pickup_id, pickup_code=pickups[0]['pickup_code'],
        items=[{'fulfillment_line_id': int(line['id']), 'qty_picked': 2}],
        operator_id=1, idempotency_key='pickup-key-1')
    completed = flow.report_pickup_completed(
        104, pickup_id=pickup_id, actor='tester', moment=MOMENT)
    assert completed['synced'] is True
    assert completed['external_ref'] == 'TB-PICKUP:%s' % pickup_id
    repeat = flow.report_pickup_completed(
        104, pickup_id=pickup_id, actor='tester', moment=MOMENT)
    assert repeat['idempotent'] is True


def test_shipping_context_uses_profile_and_shop_fallback():
    conn, ds, shop_id = _setup()
    _create_order(conn, 105, shop_id)
    flow = OmniOrderFlowService(ds)
    assert flow.intake_order(105, actor='tester', moment=MOMENT)['routed']
    ds.execute(
        'UPDATE location_fulfillment_profiles SET return_to_location_id = ?, '
        'return_address_id = ? WHERE location_id = ?',
        [OTHER_LOCATION_ID, 55, LOCATION_ID])
    context = flow.shipping_context(105)
    assert context['location_id'] == LOCATION_ID
    assert context['return_to_location_id'] == OTHER_LOCATION_ID
    assert context['return_address_id'] == 55
    assert context['waybill_account_ref'] == 'WBACC-1'
    ds.execute(
        'UPDATE location_fulfillment_profiles SET return_to_location_id = NULL, '
        'return_address_id = NULL WHERE location_id = ?', [LOCATION_ID])
    ds.execute(
        'UPDATE channel_shops SET default_return_location_id = ?, '
        'return_address_id = ? WHERE id = ?',
        [OTHER_LOCATION_ID, 66, shop_id])
    fallback = flow.shipping_context(105)
    assert fallback['return_to_location_id'] == OTHER_LOCATION_ID
    assert fallback['return_address_id'] == 66


def test_order_flow_api_smoke(monkeypatch):
    from flask import Flask

    from meta.api.omni_api import init_services, omni_bp, omni_compat_bp
    from meta.services.auth_middleware import token_blacklist_service
    from meta.services.token_service import TokenService

    conn, ds, shop_id = _setup()
    _create_order(conn, 106, shop_id)
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: {
            'user_id': 1, 'username': 'omni_admin',
            'permissions': ['sales_order:read', 'sales_order:update'],
            'token_version': 0}))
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
    intake = client.post('/api/omni/orders/106/intake', json={})
    assert intake.status_code == 200
    assert intake.get_json()['data']['routed'] is True
    view = client.get('/api/omni/orders/106/view')
    assert view.status_code == 200
    assert view.get_json()['data']['sales_order']['id'] == 106
    context = client.get('/api/omni/orders/106/shipping-context')
    assert context.status_code == 200
    assert context.get_json()['data']['location_id'] == LOCATION_ID
    report = client.post('/api/omni/orders/106/shipments/report', json={
        'shipment': {'shipment_no': 'S106', 'waybill_no': 'W106'}})
    assert report.status_code == 200
    assert report.get_json()['data']['synced'] is True


# ---------------- C2-T1：B2B 确认挂接统一 intake ----------------

def _seed_v588_rules(conn):
    with redirect_stdout(io.StringIO()):
        v588.migrate_conn(conn)
    conn.commit()


def _confirm_ctx(ds, order_id):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='sales_order'),
        action='crud_update',
        object_id=order_id,
        params={'status': 'confirmed'},
        old_data={'status': 'draft'},
        extra={},
        data_source=ds,
        result=ActionResult(success=True, data={}),
    )


def _confirm_via_guard(monkeypatch, conn, ds, order_id):
    monkeypatch.setattr(
        BillingPlanService, 'generate_for_order',
        lambda self, oid, triggered_by='confirm': [])
    conn.execute(
        "UPDATE sales_orders SET status = 'confirmed' WHERE id = ?",
        [order_id])
    conn.commit()
    ctx = _confirm_ctx(ds, order_id)
    SalesOrderGuardInterceptor().after_action(ctx)
    return ctx


def test_b2b_confirm_uses_unified_intake_and_fallback_hold(monkeypatch):
    conn, ds, _shop_id = _setup()
    _seed_v588_rules(conn)
    _create_order(conn, 200, qty=2, channel='b2b', with_ext=False)

    ctx = _confirm_via_guard(monkeypatch, conn, ds, 200)

    intake = ctx.result.data['omni_intake']
    assert intake['status'] == 'held'
    assert intake['routed'] is False
    assert intake['reason_code'] == 'B2B_REVIEW_REQUIRED'
    # 既有确认行为兼容：已确认订单保持 confirmed
    order = ds.query('SELECT * FROM sales_orders WHERE id = 200')[0]
    assert order['status'] == 'confirmed'
    # 默认 B2B 审单规则命中并留痕
    rule = ds.query(
        "SELECT * FROM order_processing_rules WHERE rule_key = ?",
        ['B2B_REVIEW_FALLBACK'])[0]
    hits = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = ?",
        ['sales_order:200:review'])
    assert len(hits) == 1
    assert int(hits[0]['rule_id']) == int(rule['id'])
    assert int(hits[0]['is_matched']) == 1
    # 未通过审单 fail-closed：异常 task + hold，不生成履约单
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'channel_order_exception' "
        "AND alert_key = ?", ['channel_hold:200:B2B_REVIEW_REQUIRED'])
    assert len(tasks) == 1
    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        "AND record_id = 200 AND code = 'B2B_REVIEW_REQUIRED'")
    assert len(holds) == 1
    assert ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 200') == []


def test_b2b_confirm_auto_confirm_routes_via_b2b_route_rule(monkeypatch):
    conn, ds, _shop_id = _setup()
    _seed_v588_rules(conn)
    add_rule(
        ds, 'B2B_AUTO_CONFIRM', 'review',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'b2b'}]},
        {'type': 'auto_confirm', 'params': {}},
        channel='b2b', priority=100)
    _create_order(conn, 201, qty=2, channel='b2b', with_ext=False)

    ctx = _confirm_via_guard(monkeypatch, conn, ds, 201)

    intake = ctx.result.data['omni_intake']
    assert intake['status'] == 'routed'
    assert intake['routed'] is True
    # 复用 B2B 路由默认规则（select_warehouse）并留痕
    route_rule = ds.query(
        "SELECT * FROM order_processing_rules WHERE rule_key = ?",
        ['B2B_ROUTE_DEFAULT'])[0]
    route_hits = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = ? AND rule_type = 'route'",
        ['so:201:route'])
    assert len(route_hits) == 1
    assert int(route_hits[0]['rule_id']) == int(route_rule['id'])
    assert int(route_hits[0]['is_matched']) == 1
    fos = ds.query('SELECT * FROM fulfillment_orders WHERE order_id = 201')
    assert len(fos) == 1
    lines = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE fulfillment_order_id = ?',
        [int(fos[0]['id'])])
    assert len(lines) == 1
    assert int(lines[0]['location_id']) == LOCATION_ID


def test_b2b_confirm_fail_closed_when_review_rule_missing(monkeypatch):
    conn, ds, _shop_id = _setup()
    _create_order(conn, 202, qty=2, channel='b2b', with_ext=False)

    ctx = _confirm_via_guard(monkeypatch, conn, ds, 202)

    intake = ctx.result.data['omni_intake']
    assert intake['status'] == 'held'
    assert intake['reason_code'] == 'REVIEW_NO_RULE'
    hits = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = ?",
        ['sales_order:202:review'])
    assert any(str(hit['outcome']) == 'fallback' for hit in hits)
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_key = ?",
        ['channel_hold:202:REVIEW_NO_RULE'])
    assert len(tasks) == 1
    assert tasks[0]['alert_type'] == 'channel_order_exception'


def test_b2b_and_platform_share_review_route_redispatch_rules():
    conn, ds, _shop_id = _setup()
    _seed_v588_rules(conn)
    b2b_types = {
        row['rule_type'] for row in ds.query(
            "SELECT rule_type FROM order_processing_rules "
            "WHERE channel = 'b2b'")
    }
    all_types = {
        row['rule_type'] for row in ds.query(
            "SELECT rule_type FROM order_processing_rules "
            "WHERE channel = 'all'")
    }
    expected = {'review', 'route', 'redispatch'}
    assert expected <= b2b_types
    assert expected <= all_types
    # 渠道专属默认规则优先于全渠道兜底，确保 B2B 命中默认规则
    rows = ds.query(
        "SELECT rule_key, channel, priority FROM order_processing_rules "
        "WHERE rule_key IN ('B2B_REVIEW_FALLBACK', 'REVIEW_FALLBACK') "
        "ORDER BY rule_key")
    by_key = {row['rule_key']: row for row in rows}
    assert int(by_key['B2B_REVIEW_FALLBACK']['priority']) < int(
        by_key['REVIEW_FALLBACK']['priority'])


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
