# ALLOW_RAW_SQL: 审单规则测试直建内存库订单/扩展行并直查 holds/履约行/rule_hit_log
# -*- coding: utf-8 -*-
"""B2C 电商 P1-T1 · 审单/挂起/拆合/赠品规则与自动审单率测试。"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

import pytest
from flask import Flask

from meta.api.ecommerce_api import ecommerce_bp, init_services
from meta.core.omni_rules_dsl import validate_action, validate_condition
from meta.migrations import v589__ecommerce_delivery_restriction as v589
from meta.migrations import v594__omni_validate_rule_type as v594
from meta.migrations.v586__omni_policy_metadata import (
    migrate_conn as migrate_v586,
)
from meta.services.auth_middleware import token_blacklist_service
from meta.services.channel_rule_service import ChannelRuleService
from meta.services.delivery_restriction_service import (
    DeliveryRestrictionService,
)
from meta.services.token_service import TokenService
from meta.tests.ecommerce.ecommerce_fixtures import (
    ITEM_ID, LOCATION_ID, add_listing, build_ecom_ds,
)

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'


def _setup():
    conn, ds, shop_id = build_ecom_ds(shop_active=True)
    with redirect_stdout(io.StringIO()):
        migrate_v586(conn)
        v589.migrate_conn(conn)
        v594.migrate_conn(conn)
    return conn, ds, shop_id


def _create_order(conn, shop_id: int, order_id: int = 100,
                  qty: float = 2, net_amount: float = 200,
                  ext: dict = None, lines: list = None) -> None:
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, document_type_id, order_date, "
        "customer_account_id, org_id, sales_org_id, currency_id, exchange_rate, "
        "net_amount, gross_amount, channel, order_source, source_order_no, "
        "status, created_at, updated_at, tenant_id) VALUES "
        "(?, ?, 1, '2026-12-15', 1, 1, 1, 1, 1, ?, ?, 'ecommerce', 'taobao', "
        "?, 'draft', ?, ?, 1)",
        [order_id, 'EC%s' % order_id, net_amount, net_amount,
         'EXT-%s' % order_id, MOMENT, MOMENT])
    line_specs = lines or [(ITEM_ID, qty)]
    for index, (item_id, line_qty) in enumerate(line_specs, start=1):
        conn.execute(
            "INSERT INTO sales_order_lines (order_id, line_no, line_type_id, "
            "item_id, qty, uom_id, unit_price, net_amount, gross_amount, status, "
            "created_at, updated_at) VALUES (?, ?, 1, ?, ?, 3, 100, ?, ?, "
            "'open', ?, ?)",
            [order_id, '%06d' % index, item_id, line_qty,
             line_qty * 100, line_qty * 100, MOMENT, MOMENT])
    ext_data = {
        'sales_order_id': order_id, 'shop_id': shop_id,
        'external_order_no': 'EXT-%s' % order_id,
        'external_status': 'WAIT_SELLER_SEND_GOODS',
        'is_pre_sale': 0, 'created_at': MOMENT, 'updated_at': MOMENT,
        'tenant_id': 1,
    }
    ext_data.update(ext or {})
    cols = [col for col in ext_data
            if col in {r[1] for r in conn.execute(
                'PRAGMA table_info("channel_order_exts")').fetchall()}]
    conn.execute(
        'INSERT INTO channel_order_exts (%s) VALUES (%s)'
        % (', '.join(cols), ', '.join('?' for _ in cols)),
        [ext_data[col] for col in cols])
    conn.commit()


def _add_rule(conn, rule_key: str, rule_type: str, priority: int,
              condition: dict, action: dict, enabled: int = 1) -> None:
    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, shop_id, priority, condition, action, is_stop_on_match, "
        "is_enabled, version, description, created_at, updated_at, tenant_id) "
        "VALUES (?, ?, ?, 'ecommerce', NULL, ?, ?, ?, 1, ?, 1, 'test', ?, ?, 1)",
        [rule_key, rule_key, rule_type, priority,
         json.dumps(condition, ensure_ascii=False),
         json.dumps(action, ensure_ascii=False), enabled, MOMENT, MOMENT])
    conn.commit()


def _ensure_routing_tables(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inventory_balances ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER NOT NULL, "
        "item_id INTEGER NOT NULL, qty_on_hand REAL NOT NULL DEFAULT 0, "
        "stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted', "
        "stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned', "
        "tenant_id INTEGER NOT NULL DEFAULT 1)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inventory_reservations ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER, "
        "item_id INTEGER, uom_id INTEGER, status VARCHAR(24) DEFAULT 'open', "
        "demand_object_type VARCHAR(32), peg_type VARCHAR(16), "
        "qty_reserved REAL DEFAULT 0, qty_fulfilled REAL DEFAULT 0, "
        "valid_to TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inventory_allocation_rules ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, channel VARCHAR(20), "
        "scope_level VARCHAR(20), scope_id INTEGER, location_group_id INTEGER, "
        "cap_qty REAL, used_qty REAL DEFAULT 0, priority INTEGER DEFAULT 100, "
        "valid_from TEXT, valid_to TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)")
    conn.commit()


def _enable_routing(conn, stock_by_location: dict) -> None:
    """建最小 ATP/路由表并给候选地点建共享档案与库存。"""
    _ensure_routing_tables(conn)
    for location_id, stocks in stock_by_location.items():
        exists = conn.execute(
            'SELECT 1 FROM locations WHERE id = ?', [location_id]).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO locations (id, org_id, status, name) "
                "VALUES (?, 1, 'active', ?)",
                [location_id, 'Location %s' % location_id])
        conn.execute(
            "INSERT INTO location_fulfillment_profiles "
            "(org_id, location_id, ownership_type, share_policy, status, "
            "is_ship_from_store_enabled, is_bopis_enabled, "
            "is_instant_delivery_enabled, handling_time_minutes, priority, "
            "effective_from, created_at, updated_at, tenant_id) "
            "VALUES (1, ?, 'direct', 'shared', 'active', 1, 1, 1, 30, 100, "
            "'2026-01-01 00:00:00', ?, ?, 1)",
            [location_id, MOMENT, MOMENT])
        for item_id, qty in stocks.items():
            conn.execute(
                "INSERT INTO inventory_balances (location_id, item_id, "
                "qty_on_hand, stock_status, stock_segment_type, tenant_id) "
                "VALUES (?, ?, ?, 'unrestricted', 'owned', 1)",
                [location_id, item_id, qty])
    conn.commit()


def test_b2c_rule_whitelist_and_seed_rules():
    conn, ds, _shop_id = _setup()
    assert validate_condition('review', {'all': [
        {'field': 'seller_flag', 'op': 'eq', 'value': 'flag'},
        {'field': 'promised_ship_hours', 'op': 'lte', 'value': 24}]}) == []
    assert validate_condition('review', {'all': [
        {'field': 'is_stop_ship_region', 'op': 'eq', 'value': True},
        {'field': 'payment_status', 'op': 'eq', 'value': 'paid'}]}) == []
    assert validate_condition('split_merge', {'all': [
        {'field': 'has_multiple_warehouse_stock', 'op': 'eq',
         'value': True}]}) == []
    assert validate_condition('route', {'all': [
        {'field': 'carrier_service_pref', 'op': 'eq', 'value': 'fast'}]}) == []
    assert validate_action('review', {'type': 'hold_order',
                                      'params': {}}) == []
    assert validate_action('split_merge', {'type': 'split_order',
                                           'params': {'mode': 'first_fit'}}) == []
    assert validate_action('gift', {'type': 'add_gift_line',
                                    'params': {}}) == []
    rules = ds.query(
        'SELECT * FROM order_processing_rules ORDER BY rule_key')
    keys = {row['rule_key'] for row in rules}
    assert {'B2C_HOLD_STOP_SHIP', 'B2C_HOLD_UNPAID', 'B2C_HOLD_PRE_SALE',
            'B2C_AUTO_CONFIRM', 'B2C_SPLIT_DEFAULT',
            'B2C_GIFT_DEFAULT'} <= keys
    gift = [row for row in rules if row['rule_key'] == 'B2C_GIFT_DEFAULT'][0]
    assert gift['is_enabled'] == 0


def test_review_auto_confirm_and_auto_confirm_rate():
    conn, ds, shop_id = _setup()
    _create_order(conn, shop_id, order_id=100)
    service = ChannelRuleService(ds)
    result = service.review_order(
        100, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['action'] == 'auto_confirm'
    assert result['status'] == 'confirmed'
    assert result['matched'] is True
    order = ds.query('SELECT * FROM sales_orders WHERE id = 100')[0]
    assert order['status'] == 'confirmed'
    logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'review' "
        "AND biz_object_id = 100")
    assert logs
    stats = service.review_stats()
    assert stats['total_orders'] == 1
    assert stats['auto_confirmed'] == 1
    assert stats['auto_confirm_rate'] == 1.0


def test_review_stop_ship_unpaid_hold_and_release():
    conn, ds, shop_id = _setup()
    DeliveryRestrictionService(ds).create_restriction({
        'name': '新疆停发', 'restriction_type': 'stop_ship',
        'region_code': '650000', 'region_level': 'province',
        'reason': '天气', 'valid_from': '2026-12-01 00:00:00',
        'valid_to': '2026-12-31 23:59:59'}, actor='tester')
    _create_order(conn, shop_id, order_id=101)
    _create_order(conn, shop_id, order_id=102)
    service = ChannelRuleService(ds)
    stop = service.review_order(
        101, context={'payment_status': 'paid',
                      'receiver_province_code': '650000'},
        actor='tester', moment=MOMENT)
    assert stop['action'] == 'hold_order'
    assert stop['status'] == 'held'
    assert stop['detail']['reason_code'] == 'STOP_SHIP_REGION'
    assert stop['detail']['hold_id']
    assert stop['detail']['task_id']
    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        'AND record_id = 101')
    assert len(holds) == 1 and holds[0]['code'] == 'STOP_SHIP_REGION'
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'channel_order_exception'")
    assert len(tasks) == 1 and tasks[0]['status'] == 'open'
    released = service.release_hold(101, actor='tester', moment=MOMENT)
    assert released['released'] == 1
    hold = ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        'AND record_id = 101')[0]
    assert hold['released_at'] and hold['released_by'] == 'tester'
    unpaid = service.review_order(
        102, context={'payment_status': 'unpaid',
                      'receiver_province_code': '110000'},
        actor='tester', moment=MOMENT)
    assert unpaid['action'] == 'hold_order'
    assert unpaid['detail']['reason_code'] == 'PAYMENT_NOT_PAID'
    stats = service.review_stats()
    assert stats['total_orders'] == 2
    assert stats['held'] == 2
    assert stats['auto_confirmed'] == 0


def test_review_fail_closed_when_no_rule_matches():
    conn, ds, shop_id = _setup()
    conn.execute("DELETE FROM order_processing_rules WHERE rule_type = 'review'")
    conn.commit()
    _create_order(conn, shop_id, order_id=103)
    service = ChannelRuleService(ds)
    result = service.review_order(
        103, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['matched'] is False
    assert result['action'] == 'hold_order'
    assert result['detail']['reason_code'] == 'REVIEW_NO_RULE'
    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        'AND record_id = 103')
    assert len(holds) == 1
    fallback_logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'review' "
        "AND biz_object_id = 103 AND rule_id = 0 AND outcome = 'fallback'")
    assert len(fallback_logs) == 1
    stats = service.review_stats()
    assert stats['total_orders'] == 1 and stats['held'] == 1


def test_review_pre_sale_holds_then_confirms_after_window():
    conn, ds, shop_id = _setup()
    _create_order(conn, shop_id, order_id=107, ext={
        'is_pre_sale': 1, 'pre_sale_ship_at': '2026-12-20 00:00:00'})
    service = ChannelRuleService(ds)
    held = service.review_order(
        107, context={'payment_status': 'paid'}, actor='tester',
        moment='2026-12-15 10:00:00')
    assert held['action'] == 'hold_order'
    assert held['detail']['reason_code'] == 'PRESALE_HOLD'
    confirmed = service.review_order(
        107, context={'payment_status': 'paid'}, actor='tester',
        moment='2026-12-21 00:00:00')
    assert confirmed['action'] == 'auto_confirm'
    order = ds.query('SELECT * FROM sales_orders WHERE id = 107')[0]
    assert order['status'] == 'confirmed'


def test_review_reject_cancels_order_and_creates_task():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'TEST_REJECT_HIGH_RISK', 'review', 5,
        {'all': [{'field': 'risk_level', 'op': 'gte', 'value': 80}]},
        {'type': 'reject_order', 'params': {'reason_code': 'RISK_REJECTED'}})
    _create_order(conn, shop_id, order_id=108)
    service = ChannelRuleService(ds)
    result = service.review_order(
        108, context={'payment_status': 'paid', 'risk_level': 90},
        actor='tester', moment=MOMENT)
    assert result['action'] == 'reject_order'
    assert result['status'] == 'rejected'
    order = ds.query('SELECT * FROM sales_orders WHERE id = 108')[0]
    assert order['status'] == 'cancelled'
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_key LIKE 'channel_reject:108:%'")
    assert len(tasks) == 1


def test_split_order_routes_each_line_via_routing_without_touching_order_lines():
    conn, ds, shop_id = _setup()
    second_item = ITEM_ID + 1
    _enable_routing(conn, {LOCATION_ID: {ITEM_ID: 5},
                           8: {second_item: 5}})
    _create_order(conn, shop_id, order_id=104, net_amount=300,
                  lines=[(ITEM_ID, 2), (second_item, 1)])
    service = ChannelRuleService(ds)
    result = service.plan_fulfillment(
        104, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'planned'
    assert result['route_status'] == 'split'
    assert result['candidates'] == result['route']['candidates']
    assert result['excluded_best'] == result['route']['excluded_best']
    assert result['decision_cost_gap'] == result['route'][
        'decision_cost_gap']
    assert result['policy_reason'] == result['route']['policy_reason']
    assert result['decision_cost_gap']['currency'] == 'CNY'
    assert result['policy_reason']
    assert result['fulfillment_order_id']
    assert len(result['lines']) == 2
    by_item = {line['item_id']: line for line in result['lines']}
    assert by_item[ITEM_ID]['qty_requested'] == 2
    assert by_item[ITEM_ID]['location_id'] == LOCATION_ID
    assert by_item[second_item]['qty_requested'] == 1
    assert by_item[second_item]['location_id'] == 8
    assert all(line['split_reason'] == 'split_by_location'
               for line in result['lines'])
    assert all(line['decision_key'] for line in result['lines'])
    # decision_key 可回溯到 rule_hit_log（路由规则命中日志）
    decision_key = result['lines'][0]['decision_key']
    _, rule_id, version_part, _location = decision_key.split(':')
    logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'route' "
        "AND rule_id = ? AND rule_version = ? AND biz_object_id = 104",
        [int(rule_id), int(version_part.lstrip('v'))])
    assert logs and logs[0]['trace_key'] == 'so:104:route'
    order_lines = ds.query(
        'SELECT * FROM sales_order_lines WHERE order_id = 104 ORDER BY id')
    assert [row['qty'] for row in order_lines] == [2, 1]
    assert ds.query('SELECT COUNT(*) AS c FROM sales_orders')[0]['c'] == 1
    assert ds.query('SELECT COUNT(*) AS c FROM sales_order_lines')[0]['c'] == 2
    headers = ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 104')
    assert len(headers) == 1
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines')[0]['c'] == 2


def test_plan_fulfillment_stop_ship_and_no_stock_create_no_lines():
    conn, ds, shop_id = _setup()
    _enable_routing(conn, {LOCATION_ID: {ITEM_ID: 1}})
    _create_order(conn, shop_id, order_id=130, qty=2, net_amount=200)
    service = ChannelRuleService(ds)
    # 停发区域：审单挂起，不生成履约单/履约行
    stop = service.plan_fulfillment(
        130, context={'payment_status': 'paid',
                      'is_stop_ship_region': True},
        actor='tester', moment=MOMENT)
    assert stop['status'] == 'held'
    assert stop['lines'] == []
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_orders')[0]['c'] == 0
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines')[0]['c'] == 0
    # 无库存：路由 hold_order，不生成履约单/履约行
    no_stock = service.plan_fulfillment(
        130, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert no_stock['status'] == 'route_hold_order'
    assert no_stock['route_status'] == 'hold_order'
    assert no_stock['lines'] == []
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_orders')[0]['c'] == 0
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines')[0]['c'] == 0
    route_logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'route' "
        "AND biz_object_id = 130")
    assert route_logs and route_logs[0]['outcome'] == 'blocked'


def test_merge_and_combine_only_plan_tasks_without_new_orders():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'TEST_MERGE_BUYER', 'split_merge', 5,
        {'all': [{'field': 'buyer_id_hash', 'op': 'eq',
                  'value': 'buyer-1'}]},
        {'type': 'merge_orders', 'params': {'window_minutes': 30,
                                            'require_same_receiver_mask': True}})
    _add_rule(
        conn, 'TEST_HOLD_COMBINE', 'split_merge', 4,
        {'all': [{'field': 'seller_flag', 'op': 'eq',
                  'value': 'combine'}]},
        {'type': 'hold_for_combine', 'params': {}})
    _create_order(conn, shop_id, order_id=105)
    service = ChannelRuleService(ds)
    merge = service.plan_fulfillment(
        105, context={'buyer_id_hash': 'buyer-1'}, actor='tester',
        moment=MOMENT)
    assert merge['status'] == 'merge_planned'
    assert merge['task_id']
    task = ds.query(
        "SELECT * FROM alert_events WHERE alert_key = "
        "'channel_merge_candidate:105'")[0]
    assert task['alert_type'] == 'channel_order_exception'
    assert task['status'] == 'open'
    combine = service.plan_fulfillment(
        105, context={'seller_flag': 'combine', 'buyer_id_hash': 'buyer-1'},
        actor='tester', moment=MOMENT)
    assert combine['status'] == 'hold_for_combine'
    assert ds.query('SELECT COUNT(*) AS c FROM sales_orders')[0]['c'] == 1
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_orders')[0]['c'] == 0


def test_gift_rule_adds_fulfillment_line_only():
    conn, ds, shop_id = _setup()
    gift_item = ITEM_ID + 9
    _add_rule(
        conn, 'TEST_GIFT_OVER_100', 'gift', 5,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
        {'type': 'add_gift_line', 'params': {
            'gift_item_id': gift_item, 'qty': 1,
            'condition_ref': 'TEST_GIFT_OVER_100'}})
    _enable_routing(conn, {LOCATION_ID: {ITEM_ID: 5}})
    _create_order(conn, shop_id, order_id=106, qty=2, net_amount=200)
    service = ChannelRuleService(ds)
    result = service.plan_fulfillment(
        106, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'planned'
    assert len(result['gift_lines']) == 1
    gift_line = result['gift_lines'][0]
    assert gift_item == gift_line['item_id']
    assert gift_line['qty_requested'] == 1.0
    rows = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE item_id = ?',
        [gift_item])
    assert len(rows) == 1
    assert rows[0]['split_reason'] == 'channel_rule'
    assert ds.query(
        'SELECT COUNT(*) AS c FROM sales_order_lines')[0]['c'] == 1
    assert ds.query(
        'SELECT COUNT(*) AS c FROM sales_orders')[0]['c'] == 1


def test_channel_rule_api_smoke(monkeypatch):
    conn, ds, shop_id = _setup()
    _enable_routing(conn, {LOCATION_ID: {ITEM_ID: 5}})
    _create_order(conn, shop_id, order_id=120)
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
    reviewed = client.post('/api/ecommerce/orders/120/review', json={
        'payment_status': 'paid', 'now': MOMENT})
    assert reviewed.status_code == 200
    assert reviewed.get_json()['data']['action'] == 'auto_confirm'
    metrics = client.get('/api/ecommerce/metrics/review')
    assert metrics.status_code == 200
    assert metrics.get_json()['data']['auto_confirm_rate'] == 1.0
    released = client.post('/api/ecommerce/orders/120/release-hold',
                           json={'now': MOMENT})
    assert released.status_code == 200
    assert released.get_json()['data']['released'] == 0
    plan = client.post('/api/ecommerce/orders/120/fulfillment-plan', json={
        'now': MOMENT, 'warehouse_id': LOCATION_ID})
    assert plan.status_code == 200
    assert plan.get_json()['data']['status'] == 'planned'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
