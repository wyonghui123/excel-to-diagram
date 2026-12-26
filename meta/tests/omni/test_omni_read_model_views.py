# ALLOW_RAW_SQL: O4-T5 统一读模型测试需直建只读投影依赖表并校验不写事实表
# -*- coding: utf-8 -*-
"""O4-T5 统一订单/客户/门店表现/客服工作台读模型 + KPI 快照测试。"""
from __future__ import annotations

from meta.services.channel_ingest_service import ChannelIngestService
from meta.services.channel_order_map_service import ChannelOrderMapService
from meta.services.omni_common import dumps_json
from meta.services.omni_kpi_service import OmniKpiService
from meta.services.omni_read_model_service import (
    CUSTOMER_VIEW_FIELD_SOURCES, STORE_PERFORMANCE_FIELD_SOURCES,
    OmniReadModelService,
)
from meta.tests.ecommerce.ecommerce_fixtures import (
    LOCATION_ID, add_listing, build_ecom_ds,
)

MOMENT = '2026-12-16 10:00:00'

VIEW_EXT_DDL = """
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


def _build_views_ds():
    conn, ds, shop_id = build_ecom_ds()
    conn.executescript(VIEW_EXT_DDL)
    conn.execute('ALTER TABLE tasks ADD COLUMN finished_at DATETIME')
    conn.execute('ALTER TABLE tasks ADD COLUMN updated_at DATETIME')
    conn.commit()
    add_listing(ds, shop_id, external_sku_id='TB-SKU-1')
    return conn, ds, shop_id


def _seed_platform_order(ds, shop_id: int, order_no: str,
                         sku: str = 'TB-SKU-1') -> int:
    ingest = ChannelIngestService(ds)
    raw = ingest.append_raw(shop_id, 'order', order_no, {
        'tid': order_no, 'status': 'WAIT_SEND', 'payment': 10,
        'orders': [{'sku_id': sku, 'num': 1, 'price': 10}],
    })
    mapped = ChannelOrderMapService(ds).map_raw(
        int(raw['raw']['id']), actor='tester')
    assert mapped['mapped'] is True
    sales_order_id = int(mapped['sales_order_id'])
    ds.execute('UPDATE sales_orders SET order_date = ? WHERE id = ?',
               (MOMENT[:10], sales_order_id))
    return sales_order_id


def _seed_tx(conn, *, store_id=LOCATION_ID, receipt_no='POS-1',
             member_ref='M-0001', gross=100.0, discount=10.0,
             net=90.0, paid=90.0, status='posted',
             at='2026-12-16 09:00:00') -> int:
    cur = conn.execute(
        'INSERT INTO retail_transactions (store_id, business_date, receipt_no,'
        ' occurred_at, channel, external_order_ref, gross_amount,'
        ' discount_amount, net_amount, paid_amount, member_ref, status,'
        ' tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)',
        (store_id, at[:10], receipt_no, at, 'pos', 'EXT-POS-1', gross,
         discount, net, paid, member_ref, status))
    conn.commit()
    return int(cur.lastrowid)


def test_order_view_unifies_channel_pos_returns_and_sources():
    conn, ds, shop_id = _build_views_ds()
    order1 = _seed_platform_order(ds, shop_id, 'O-VIEW-1')
    ds.insert('sales_orders', {
        'order_no': 'SO-OWN-1', 'document_type_id': 1, 'order_date': MOMENT,
        'customer_account_id': 1, 'org_id': 1, 'sales_org_id': 1,
        'currency_id': 1, 'net_amount': 55.0, 'gross_amount': 55.0,
        'status': 'confirmed', 'channel': 'b2b', 'order_source': 'b2b',
        'source_order_no': 'B2B-1', 'created_at': MOMENT,
        'updated_at': MOMENT, 'tenant_id': 1,
    })
    # 平台单履约 + 自提 + 售后退款
    ds.insert('fulfillment_orders', {
        'fulfillment_no': 'FO-VIEW-1', 'order_id': order1,
        'status': 'shipped', 'created_at': MOMENT,
        'updated_at': '2026-12-16 11:00:00', 'tenant_id': 1,
    })
    ds.insert('fulfillment_order_lines', {
        'fulfillment_order_id': 1, 'fulfillment_line_no': '1',
        'order_line_id': 1, 'item_id': 900, 'uom_id': 3,
        'location_id': LOCATION_ID, 'qty_requested': 1,
        'status': 'shipped', 'created_at': MOMENT, 'updated_at': MOMENT,
        'tenant_id': 1,
    })
    ds.insert('fulfillment_pickups', {
        'fulfillment_order_id': 1, 'pickup_location_id': LOCATION_ID,
        'pickup_code': 'P-CODE-1', 'status': 'ready',
        'ready_at': MOMENT, 'pickup_expires_at': '2026-12-17 10:00:00',
        'tenant_id': 1,
    })
    case_id = ds.insert('cases', {
        'case_no': 'CASE-VIEW-1', 'case_type_code': 'refund',
        'source_object_type': 'sales_order',
        'source_object_id': str(order1), 'channel': 'ecommerce',
        'title': '少件退款', 'status': 'processing', 'severity': 'high',
        'due_at': '2026-12-18 10:00:00', 'created_at': MOMENT,
        'tenant_id': 1,
    })
    ds.insert('audit_logs', {
        'object_type': 'case', 'object_id': case_id,
        'action': 'after_sale_refund_requested',
        'new_value': dumps_json({
            'refund_seq': 1, 'amount': 10.0, 'mode': 'original',
            'status': 'requested'}),
        'created_at': MOMENT,
    })
    tx_id = _seed_tx(conn, receipt_no='POS-VIEW-1', net=90.0, paid=90.0)
    _seed_tx(conn, receipt_no='POS-VOID-1', status='voided', paid=50.0)
    ds.insert('retail_returns', {
        'store_id': LOCATION_ID, 'original_store_id': LOCATION_ID,
        'return_no': 'RET-1', 'original_transaction_id': tx_id,
        'return_type': 'refund', 'status': 'completed',
        'refund_total': 20.0, 'exchange_transaction_id': None,
        'tenant_id': 1,
    })

    rm = OmniReadModelService(ds)
    sources = rm.sources()
    assert sources['view_id'] == 'computed(sales_order:{id}|retail_tx:{id})'
    before = {
        table: ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c']
        for table in ('sales_orders', 'retail_transactions', 'cases', 'tasks')
    }
    items = rm.order_view(limit=50)
    after = {
        table: ds.query('SELECT COUNT(*) AS c FROM %s' % table)[0]['c']
        for table in ('sales_orders', 'retail_transactions', 'cases', 'tasks')
    }
    assert before == after
    by_view = {item['view_id']: item for item in items}
    own_id = int(ds.query(
        "SELECT id FROM sales_orders WHERE order_no = 'SO-OWN-1'"
    )[0]['id'])
    assert set(by_view) == {
        'sales_order:%s' % order1,
        'sales_order:%s' % own_id,
        'retail_tx:%s' % tx_id,
        'retail_tx:%s' % (tx_id + 1),
    }
    for item in items:
        assert set(item.keys()) <= set(sources.keys())

    o1 = by_view['sales_order:%s' % order1]
    assert o1['source_type'] == 'platform_order'
    assert o1['source_channel'] == 'ecommerce'
    assert o1['external_order_no'] == 'O-VIEW-1'
    assert o1['shop_id'] == shop_id
    assert o1['amounts']['payable'] == 10.0
    assert o1['amounts']['refunded'] == 10.0
    assert o1['after_sale_status'] == 'in_progress'
    assert o1['fulfillment_locations'] == [LOCATION_ID]
    assert o1['pickup']['pickup_id'] == 1
    assert o1['pickup']['code_ready'] is True
    assert o1['pickup']['status'] == 'ready'
    assert o1['fulfillment_status'] == 'shipped'
    assert o1['business_date'] == '2026-12-16'

    own = [item for item in items
           if item.get('internal_order_no') == 'SO-OWN-1'][0]
    assert own['source_type'] == 'own_order'
    assert own['amounts']['payable'] == 55.0
    assert own['pickup']['status'] == 'none'

    pos = by_view['retail_tx:%s' % tx_id]
    assert pos['source_type'] == 'pos'
    assert pos['store_id'] == LOCATION_ID
    assert pos['internal_order_no'] == 'POS-VIEW-1'
    assert pos['external_order_no'] == 'EXT-POS-1'
    assert pos['amounts'] == {
        'payable': 90.0, 'paid': 90.0, 'refunded': 20.0}
    assert pos['after_sale_status'] == 'resolved'
    assert pos['fulfillment_status'] == 'completed'
    assert pos['fulfillment_locations'] == [LOCATION_ID]
    assert pos['member_ref'] == 'M-0001'

    void = by_view['retail_tx:%s' % (tx_id + 1)]
    assert void['status'] == 'voided'
    assert void['fulfillment_status'] == 'cancelled'

    # 过滤：来源类型 / 门店 / 关键词 / 店铺范围（纯店铺范围剔除 POS）
    assert [item['view_id'] for item in rm.order_view(
        source_type='pos', limit=10)] == [
        'retail_tx:%s' % (tx_id + 1), 'retail_tx:%s' % tx_id]
    assert [item['view_id'] for item in rm.order_view(
        store_id=LOCATION_ID, source_type='pos', status='posted')] == [
        'retail_tx:%s' % tx_id]
    assert [item['view_id'] for item in rm.order_view(
        keyword='O-VIEW-1')] == ['sales_order:%s' % order1]
    assert [item['view_id'] for item in rm.order_view(
        shop_id=shop_id)] == ['sales_order:%s' % order1]
    assert rm.order_view(allowed_shop_ids=[]) == []
    assert rm.order_view(allowed_location_ids=[]) == []
    pos_only = rm.order_view(allowed_shop_ids=[shop_id, 2])
    assert all(item['source_type'] != 'pos' for item in pos_only)
    assert [item['view_id'] for item in rm.order_view(
        location_id=LOCATION_ID, source_type='pos', limit=1)] == [
        'retail_tx:%s' % (tx_id + 1)]


def test_customers_masks_pii_and_aggregates_without_second_truth():
    conn, ds, _shop_id = _build_views_ds()
    conn.execute("INSERT INTO member_tiers (id, code, name, rank, tenant_id) "
                 "VALUES (7, 'GOLD', '金卡', 2, 1)")
    conn.execute("INSERT INTO parties (id, code, name, tenant_id) "
                 "VALUES (11, 'P-11', '张三', 1)")
    conn.execute(
        "INSERT INTO member_accounts (id, member_no, party_id, status,"
        " tier_id, growth_total, points_balance, primary_phone,"
        " register_channel, register_at, created_at, updated_at, tenant_id)"
        " VALUES (21, 'M-0001', 11, 'active', 7, 500, 100,"
        " '+8613800138000', 'pos', ?, ?, ?, 1)", (MOMENT, MOMENT, MOMENT))
    conn.execute(
        "INSERT INTO member_accounts (id, member_no, party_id, status,"
        " tier_id, growth_total, points_balance, primary_phone,"
        " register_channel, register_at, created_at, updated_at, tenant_id)"
        " VALUES (22, 'M-0002', 11, 'active', NULL, 0, 0,"
        " '13900001111', 'web', ?, ?, ?, 1)", (MOMENT, MOMENT, MOMENT))
    conn.execute(
        "INSERT INTO member_identities (member_id, identity_type,"
        " identity_value_hash, tenant_id) VALUES (21, 'phone', 'h1', 1)")
    conn.execute(
        "INSERT INTO member_identities (member_id, identity_type,"
        " identity_value_hash, tenant_id) VALUES (21, 'wechat', 'h2', 1)")
    conn.commit()
    _seed_tx(conn, receipt_no='POS-C-1', member_ref='M-0001',
             net=90.0, paid=90.0, at='2026-12-16 09:00:00')
    _seed_tx(conn, receipt_no='POS-C-2', member_ref='M-0001',
             net=30.0, paid=30.0, at='2026-12-15 09:00:00')
    _seed_tx(conn, receipt_no='POS-C-3', member_ref='M-0001',
             net=999.0, paid=999.0, status='voided')

    rm = OmniReadModelService(ds)
    items = rm.customers()
    assert len(items) == 2
    for item in items:
        assert set(item.keys()) <= set(CUSTOMER_VIEW_FIELD_SOURCES.keys())
        assert '13800138000' not in str(item)
        assert '13900001111' not in str(item)
    first = items[0]
    assert first['member_id'] == 21
    assert first['name'] == '张三'
    assert first['phone_mask'] == '138****8000'
    assert first['tier_code'] == 'GOLD'
    assert first['tier_name'] == '金卡'
    assert first['tier_rank'] == 2
    assert first['identity_count'] == 2
    assert first['points_balance'] == 100.0
    assert first['growth_total'] == 500.0
    assert first['order_count'] == 2
    assert first['order_amount'] == 120.0
    assert first['last_order_at'] == '2026-12-16 09:00:00'
    second = items[1]
    assert second['phone_mask'] == '139****1111'
    assert second['order_count'] == 0
    # 阅读类查询不建第二事实：member 表行数不变
    assert rm.customers(tier_id=7) == [first]
    assert rm.customers(keyword='张三')[0]['member_id'] == 21
    assert rm.customers(status='frozen') == []


def test_store_performance_and_service_workspace_are_read_only():
    conn, ds, shop_id = _build_views_ds()
    order1 = _seed_platform_order(ds, shop_id, 'O-WS-1')
    ds.insert('fulfillment_orders', {
        'fulfillment_no': 'FO-WS-1', 'order_id': order1,
        'status': 'completed', 'created_at': MOMENT,
        'updated_at': MOMENT, 'tenant_id': 1,
    })
    ds.insert('fulfillment_order_lines', {
        'fulfillment_order_id': 1, 'fulfillment_line_no': '1',
        'order_line_id': 1, 'item_id': 900, 'uom_id': 3,
        'location_id': LOCATION_ID, 'qty_requested': 1,
        'status': 'done', 'created_at': MOMENT, 'updated_at': MOMENT,
        'tenant_id': 1,
    })
    ds.insert('fulfillment_orders', {
        'fulfillment_no': 'FO-WS-2', 'order_id': order1,
        'status': 'pending', 'created_at': MOMENT,
        'updated_at': MOMENT, 'tenant_id': 1,
    })
    ds.insert('fulfillment_order_lines', {
        'fulfillment_order_id': 2, 'fulfillment_line_no': '2',
        'order_line_id': 1, 'item_id': 900, 'uom_id': 3,
        'location_id': LOCATION_ID, 'qty_requested': 1,
        'status': 'pending', 'created_at': MOMENT, 'updated_at': MOMENT,
        'tenant_id': 1,
    })
    for status in ('completed', 'completed', 'expired'):
        ds.insert('fulfillment_pickups', {
            'fulfillment_order_id': 1, 'pickup_location_id': LOCATION_ID,
            'pickup_code': 'P1', 'status': status, 'tenant_id': 1,
        })
    _seed_tx(conn, receipt_no='POS-W-1', member_ref=None, paid=20.0)
    _seed_tx(conn, receipt_no='POS-W-2', member_ref=None, status='voided')
    case_id = ds.insert('cases', {
        'case_no': 'CASE-WS-1', 'case_type_code': 'return',
        'source_object_type': 'sales_order',
        'source_object_id': str(order1), 'channel': 'ecommerce',
        'title': '退货申请', 'status': 'open', 'severity': 'medium',
        'created_at': MOMENT, 'tenant_id': 1,
    })
    ds.insert('tasks', {
        'id': 'TASK-WS-1', 'code': 'TASK-WS-1', 'title': '退货入库检查',
        'type': 'task', 'status': 'pending', 'priority': 'P1',
        'executor_type': 'human', 'task_kind': 'return_inspect',
        'inputs': dumps_json({'case_id': case_id}), 'created_at': MOMENT,
    })

    rm = OmniReadModelService(ds)
    perf = rm.store_performance()
    assert len(perf) == 1
    row = perf[0]
    assert set(row.keys()) <= set(STORE_PERFORMANCE_FIELD_SOURCES.keys())
    for forbidden in ('settlement_amount', 'settlement_total',
                      'cost_amount', 'commission_amount', 'net_amount'):
        assert forbidden not in row
    assert row['location_id'] == LOCATION_ID
    assert row['orders_total'] == 2
    assert row['orders_fulfilled'] == 1
    assert row['orders_pending'] == 1
    assert row['fulfillment_rate'] == 0.5
    assert row['pickups_total'] == 3
    assert row['pickups_completed'] == 2
    assert row['pickups_expired'] == 1
    assert row['no_show_rate'] == 0.3333
    assert row['pos_transactions_total'] == 1
    assert rm.store_performance(allowed_location_ids=[]) == []
    assert rm.store_performance(location_id=LOCATION_ID,
                               allowed_location_ids=[999]) == []

    before_cases = ds.query('SELECT COUNT(*) AS c FROM cases')[0]['c']
    workspace = rm.service_workspace()
    assert ds.query('SELECT COUNT(*) AS c FROM cases')[0]['c'] == before_cases
    assert len(workspace) == 1
    item = workspace[0]
    assert item['case_id'] == case_id
    assert item['shop_id'] == shop_id
    assert item['tasks'][0]['task_id'] == 'TASK-WS-1'
    links = item['action_links']
    assert links['detail'] == '/api/omni/after-sales/%s' % case_id
    assert links['approve'].endswith('/approve')
    assert links['order_view'] == '/api/omni/orders/%s/view' % order1
    assert len(rm.service_workspace(allowed_shop_ids=[shop_id])) == 1
    assert rm.service_workspace(allowed_shop_ids=[999]) == []
    assert rm.service_workspace(allowed_shop_ids=[]) == []
    assert rm.service_workspace(status='closed') == []


def test_kpi_snapshot_metrics_alerts_and_idempotent_tasks():
    conn, ds, _shop_id = _build_views_ds()
    from meta.services.alert_event_service import report as report_alert
    # 盘点校准告警（S4 起读 alert_events）：1 已闭环 / 1 未闭环 → 0.5
    report_alert(ds, 'atp_calibrate', 'KPI-CAL-1', title='盘点校准')
    report_alert(ds, 'atp_calibrate', 'KPI-CAL-1', event_action='resolve')
    report_alert(ds, 'atp_calibrate', 'KPI-CAL-2', title='盘点校准')
    # 离线冲突告警：1 未闭环 / 1 已闭环 → oversell_negative_atp_alerts 仅计 1
    report_alert(ds, 'offline_conflict', 'KPI-OC-1', title='离线冲突')
    report_alert(ds, 'offline_conflict', 'KPI-OC-1', event_action='resolve')
    report_alert(ds, 'offline_conflict', 'KPI-OC-2', title='离线冲突')
    # 拣货任务时长 30 分钟
    ds.insert('tasks', {
        'id': 'TASK-KPI-PICK-1', 'code': 'PICK-1', 'title': '拣货',
        'type': 'task', 'status': 'done', 'priority': 'P1',
        'executor_type': 'human', 'task_kind': 'store_pick',
        'created_at': '2026-12-16 08:00:00',
        'finished_at': '2026-12-16 08:30:00',
    })
    ds.insert('fulfillment_pickups', {
        'fulfillment_order_id': 1, 'pickup_location_id': LOCATION_ID,
        'pickup_code': 'P1', 'status': 'completed',
        'ready_at': '2026-12-16 08:00:00',
        'picked_up_at': '2026-12-16 08:20:00', 'tenant_id': 1,
    })
    ds.insert('fulfillment_pickups', {
        'fulfillment_order_id': 1, 'pickup_location_id': LOCATION_ID,
        'pickup_code': 'P2', 'status': 'expired', 'tenant_id': 1,
    })
    _seed_tx(conn, receipt_no='POS-K-1', member_ref='M-0001', paid=10.0)
    _seed_tx(conn, receipt_no='POS-K-2', member_ref='M-0001', paid=10.0)
    _seed_tx(conn, receipt_no='POS-K-3', member_ref=None, paid=10.0)
    conn.execute(
        "INSERT INTO rule_hit_logs (rule_id, rule_type, biz_object_type,"
        " biz_object_id, trace_key, outcome, action_result, decided_at,"
        " tenant_id) VALUES ('R1', 'route', 'order', '1', 'T-1', 'applied',"
        " ?, ?, 1)", (dumps_json({
            'selected_location_id': 7,
            'decision_cost_gap': {'amount': 12.5},
            'excluded_best': {'location_id': 8},
        }), MOMENT))
    conn.execute(
        "INSERT INTO rule_hit_logs (rule_id, rule_type, biz_object_type,"
        " biz_object_id, trace_key, outcome, action_result, decided_at,"
        " tenant_id) VALUES ('R2', 'route', 'order', '2', 'T-2', 'applied',"
        " '{}', ?, 1)", (MOMENT,))
    conn.execute(
        "INSERT INTO configuration_values (attribute_code, value_number,"
        " tenant_id) VALUES ('omni_kpi_pickup_no_show_rate', 0.2, 1)")
    conn.commit()

    service = OmniKpiService(ds)
    snap = service.snapshot(generate_tasks=True, metric_date='2026-12-16')
    assert snap['read_only_metrics'] is True
    assert snap['metric_date'] == '2026-12-16'
    metrics = snap['metrics']
    assert metrics['inventory_accuracy']['value'] == 0.5
    assert metrics['inventory_accuracy']['numerator'] == 1
    assert metrics['inventory_accuracy']['denominator'] == 2
    assert metrics['oversell_negative_atp_alerts']['value'] == 1
    assert metrics['store_pick_duration_minutes']['value'] == 30.0
    assert metrics['store_pick_duration_minutes']['p50'] == 30.0
    assert metrics['pickup_no_show_rate']['value'] == 0.5
    assert abs(metrics['pickup_verify_duration_minutes']['value'] - 20.0) < 0.01
    assert metrics['member_penetration_rate']['value'] == 0.6667
    assert metrics['repeat_purchase_rate']['value'] == 1.0
    assert metrics['store_fulfillment_cost_per_order']['value'] is None
    assert metrics['store_fulfillment_cost_per_order']['status'] == \
        'pending_finance'
    gap = metrics['decision_cost_gap']
    assert gap['value'] == 12.5
    assert gap['coverage_rate'] == 0.5
    assert gap['total'] == 2 and gap['with_gap'] == 1
    assert gap['missing_gap'] == 1
    # 配置表阈值覆盖默认：pickup_no_show_rate 0.5 > 0.2 → 告警
    alert_metrics = {alert['metric']: alert for alert in snap['alerts']}
    assert 'inventory_accuracy' in alert_metrics
    assert 'pickup_no_show_rate' in alert_metrics
    assert alert_metrics['pickup_no_show_rate']['threshold']['limit'] == 0.2
    # 异常自动 task 幂等（同日重复快照不重复建）
    inv_alert = alert_metrics['inventory_accuracy']
    assert inv_alert['task_code'] == 'OMNI-KPI-INVENTORY_ACCURACY-20261216'
    assert inv_alert['task_existed'] is False
    assert inv_alert['task_id']
    second = service.snapshot(generate_tasks=True,
                              metric_date='2026-12-16')
    inv2 = [a for a in second['alerts']
            if a['metric'] == 'inventory_accuracy'][0]
    assert inv2['task_existed'] is True
    rows_found = ds.query(
        "SELECT COUNT(*) AS c FROM tasks WHERE code = ?",
        ['OMNI-KPI-INVENTORY_ACCURACY-20261216'])
    assert rows_found[0]['c'] == 1
    # 关闭自动建 task 时只读
    third = service.snapshot(generate_tasks=False, metric_date='2026-12-17')
    assert third['tasks'] == []


def test_kpi_metric_entries_have_definitions_and_sources():
    _conn, ds, _shop_id = _build_views_ds()
    snap = OmniKpiService(ds).snapshot(generate_tasks=False,
                                       metric_date='2026-12-16')
    metrics = snap['metrics']
    expected = {
        'inventory_accuracy', 'atp_commit_achievement_rate',
        'oversell_negative_atp_alerts', 'online_ship_on_time_rate',
        'store_pick_duration_minutes', 'store_pack_duration_minutes',
        'store_handover_duration_minutes', 'pickup_no_show_rate',
        'pickup_verify_duration_minutes', 'return_rate', 'boris_ratio',
        'cross_channel_return_rate', 'exchange_conversion_rate',
        'after_sale_timeliness_rate', 'platform_arbitration_overdue_count',
        'split_redispatch_rate', 'store_fulfillment_cost_per_order',
        'member_penetration_rate', 'repeat_purchase_rate',
        'decision_cost_gap',
    }
    assert expected <= set(metrics.keys())
    for key in expected:
        entry = metrics[key]
        assert 'definition' in entry and entry['definition']
        assert 'sources' in entry and isinstance(entry['sources'], list)
    assert snap['thresholds']['inventory_accuracy']['direction'] == 'below'
    assert snap['thresholds']['pickup_no_show_rate']['limit'] == 0.10


import pytest


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
