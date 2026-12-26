# ALLOW_RAW_SQL: C2-T2 统一端到端回归直查履约/任务/规则留痕/售后落库结果
# -*- coding: utf-8 -*-
"""C2-T2 统一端到端回归：平台单 / B2B 单 / POS 售后全链路；幂等/并发/回传。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meta.services.omni_after_sale_service import OmniAfterSaleService
from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.tests.omni.test_omni_after_sale_service import (
    _StubRefundPort, _build as _build_after_sale,
)
from meta.tests.omni.test_omni_order_flow_service import (
    MOMENT, _confirm_via_guard, _create_order, _seed_v588_rules, _setup,
)
from meta.tests.inventory_test_doubles import ITEM_ID, LOCATION_ID

pytestmark = pytest.mark.unit

AS_MOMENT = '2026-12-16 10:00:00'
REPEAT_MOMENT = '2026-12-15 10:05:00'


def _fulfillment_snapshot(ds, order_id: int):
    fos = ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = ?', [order_id])
    assert len(fos) == 1
    lines = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE fulfillment_order_id = ?',
        [int(fos[0]['id'])])
    return fos[0], lines


# ------------------------------------------------------------------ 平台单
def test_platform_order_e2e_intake_ship_feedback_and_multi_package():
    conn, ds, shop_id = _setup()
    _seed_v588_rules(conn)
    _create_order(conn, 300, shop_id, qty=3)
    flow = OmniOrderFlowService(ds)

    first = flow.intake_order(300, actor='tester', moment=MOMENT)
    assert first['status'] == 'routed'
    assert first['routed'] is True
    order = ds.query('SELECT * FROM sales_orders WHERE id = 300')[0]
    assert order['status'] == 'confirmed'
    fo, lines = _fulfillment_snapshot(ds, 300)
    assert len(lines) == 1
    assert int(lines[0]['location_id']) == LOCATION_ID
    assert float(lines[0]['qty_requested']) == 3
    route_hits = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = 'so:300:route' "
        'AND rule_type = ?', ['route'])
    assert len(route_hits) == 1
    assert int(route_hits[0]['is_matched']) == 1
    tasks_before = sorted(
        row['code'] for row in ds.query('SELECT code FROM tasks'))

    # 并发/重复入口幂等：不同时刻、不同操作者重复接入不重复建履约/任务
    again = flow.intake_order(300, actor='other', moment=REPEAT_MOMENT)
    assert again['status'] == 'routed'
    assert again['fulfillment_order_id'] == first['fulfillment_order_id']
    fo_again, lines_again = _fulfillment_snapshot(ds, 300)
    assert int(fo_again['id']) == int(fo['id'])
    assert len(lines_again) == 1
    assert sorted(
        row['code'] for row in ds.query('SELECT code FROM tasks')) == tasks_before

    # 发货回传 + 重复回传幂等
    shipment = {'shipment_no': 'E2E-S1', 'waybill_no': 'W-E2E-1'}
    synced = flow.report_shipment(300, shipment, actor='tester',
                                  moment=MOMENT)
    assert synced['synced'] is True
    assert synced['channel'] == 'taobao'
    assert synced['external_ref'] == 'TB-SHIP:E2E-S1'
    assert synced['idempotent'] is False
    dup = flow.report_shipment(300, shipment, actor='tester',
                               moment=REPEAT_MOMENT)
    assert dup['synced'] is True
    assert dup['idempotent'] is True
    assert dup['external_ref'] == synced['external_ref']
    _, shipped_lines = _fulfillment_snapshot(ds, 300)
    assert shipped_lines[0]['status'] == 'shipped'
    assert len(ds.query('SELECT * FROM deliveries WHERE order_id = 300')) == 1

    # 一单多包：第二个包裹独立落库，不重复首包
    second = flow.report_shipment(
        300, {'shipment_no': 'E2E-S2', 'waybill_no': 'W-E2E-2'},
        actor='tester', moment=REPEAT_MOMENT)
    assert second['synced'] is True
    assert second['idempotent'] is False
    assert second['external_ref'] == 'TB-SHIP:E2E-S2'
    deliveries = ds.query(
        'SELECT * FROM deliveries WHERE order_id = 300 ORDER BY id')
    assert len(deliveries) == 2
    assert {row['delivery_no'] for row in deliveries} == {
        'E2E-S1', 'E2E-S2'}

    trace = flow.order_trace(300)
    assert len(trace['deliveries']) == 2
    assert len(trace['feedback']) == 2


# ------------------------------------------------------------------ B2B 单
def _b2b_auto_confirm_rule(ds):
    from meta.tests.omni.omni_fixtures import add_rule
    add_rule(
        ds, 'B2B_AUTO_CONFIRM', 'review',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'b2b'}]},
        {'type': 'auto_confirm', 'params': {}},
        channel='b2b', priority=100)


def test_b2b_order_e2e_confirm_route_feedback_and_b2c_parity(monkeypatch):
    conn, ds, shop_id = _setup()
    _seed_v588_rules(conn)
    _b2b_auto_confirm_rule(ds)
    _create_order(conn, 310, qty=3, channel='b2b', with_ext=False)
    _create_order(conn, 311, shop_id, qty=3)

    flow = OmniOrderFlowService(ds)
    ctx = _confirm_via_guard(monkeypatch, conn, ds, 310)
    b2b_intake = ctx.result.data['omni_intake']
    b2c_intake = flow.intake_order(311, actor='tester', moment=MOMENT)
    assert b2b_intake['status'] == b2c_intake['status'] == 'routed'
    assert b2b_intake['routed'] is b2c_intake['routed'] is True

    # 同一能力结果一致：履约单/行、数量、路由仓一致
    b2b_fo, b2b_lines = _fulfillment_snapshot(ds, 310)
    b2c_fo, b2c_lines = _fulfillment_snapshot(ds, 311)
    assert len(b2b_lines) == len(b2c_lines) == 1
    for key in ('item_id', 'location_id', 'qty_requested', 'status'):
        assert str(b2b_lines[0][key]) == str(b2c_lines[0][key]), key
    assert int(b2b_lines[0]['location_id']) == LOCATION_ID
    assert float(b2b_lines[0]['qty_requested']) == 3

    # 两条链路均命中默认路由规则并留痕
    b2b_route = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = 'so:310:route' "
        'AND rule_type = ?', ['route'])
    b2c_route = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = 'so:311:route' "
        'AND rule_type = ?', ['route'])
    assert b2b_route and int(b2b_route[0]['is_matched']) == 1
    assert b2c_route and int(b2c_route[0]['is_matched']) == 1
    assert int(ds.query(
        'SELECT id FROM sales_orders WHERE id = 310')[0]['id']) == 310
    assert ds.query('SELECT * FROM sales_orders WHERE id = 310')[0][
        'status'] == 'confirmed'

    # 重复接入对两端均幂等
    b2b_repeat = flow.intake_order(
        310, channel='b2b', actor='tester', moment=REPEAT_MOMENT)
    b2c_repeat = flow.intake_order(
        311, actor='tester', moment=REPEAT_MOMENT)
    assert b2b_repeat['routed'] is True
    assert b2c_repeat['routed'] is True
    assert len(ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id IN (310, 311)')) == 2

    # 回传能力一致：两端均只写一单发货、行置 shipped、重复回传幂等
    b2b_ship = flow.report_shipment(
        310, {'shipment_no': 'B2B-S1', 'waybill_no': 'W-B2B-1'},
        actor='tester', moment=MOMENT)
    b2c_ship = flow.report_shipment(
        311, {'shipment_no': 'B2C-S1', 'waybill_no': 'W-B2C-1'},
        actor='tester', moment=MOMENT)
    assert b2b_ship['synced'] is True and b2c_ship['synced'] is True
    assert b2b_ship['idempotent'] is False and b2c_ship['idempotent'] is False
    for order_id, shipment in (
            (310, {'shipment_no': 'B2B-S1', 'waybill_no': 'W-B2B-1'}),
            (311, {'shipment_no': 'B2C-S1', 'waybill_no': 'W-B2C-1'})):
        repeat = flow.report_shipment(
            order_id, shipment, actor='tester', moment=REPEAT_MOMENT)
        assert repeat['synced'] is True
        assert repeat['idempotent'] is True
        assert len(ds.query(
            'SELECT * FROM deliveries WHERE order_id = ?',
            [order_id])) == 1
        _, shipped = _fulfillment_snapshot(ds, order_id)
        assert shipped[0]['status'] == 'shipped'


def test_b2b_and_platform_hold_fail_closed_parity():
    conn, ds, _shop_id = _setup()
    _seed_v588_rules(conn)
    _create_order(conn, 320, qty=1, channel='b2b', with_ext=False)
    _create_order(conn, 321, _shop_id, qty=1)
    flow = OmniOrderFlowService(ds)

    b2b_held = flow.intake_order(
        320, channel='b2b', actor='tester', moment=MOMENT)
    platform_held = flow.intake_order(
        321, context={'payment_status': 'unpaid'}, actor='tester',
        moment=MOMENT)
    assert b2b_held['status'] == platform_held['status'] == 'held'
    assert b2b_held['routed'] is platform_held['routed'] is False
    assert b2b_held['reason_code'] == 'B2B_REVIEW_REQUIRED'
    assert platform_held['reason_code'] == 'PAYMENT_NOT_PAID'

    # 未命中审单均 fail-closed：异常 task + hold 留痕、不生成履约单
    for order_id, reason in ((320, 'B2B_REVIEW_REQUIRED'),
                             (321, 'PAYMENT_NOT_PAID')):
        tasks = ds.query(
            "SELECT * FROM alert_events WHERE alert_type = "
            "'channel_order_exception' "
            'AND alert_key = ?', ['channel_hold:%s:%s' % (order_id, reason)])
        assert len(tasks) == 1
        holds = ds.query(
            "SELECT * FROM holds WHERE object_type = 'sales_order' "
            'AND record_id = ? AND code = ?', [order_id, reason])
        assert len(holds) == 1
        assert ds.query(
            'SELECT * FROM fulfillment_orders WHERE order_id = ?',
            [order_id]) == []
    # 未通过审单前不推进订单状态（两端一致保持 draft）
    assert ds.query('SELECT * FROM sales_orders WHERE id = 320')[0][
        'status'] == 'draft'
    assert ds.query('SELECT * FROM sales_orders WHERE id = 321')[0][
        'status'] == 'draft'


# ------------------------------------------------------------------ POS 售后
def _after_sale_ds(monkeypatch):
    """复用售后回归夹具并补齐 BO/单据号最小替身（供跨模块回归）。"""
    import meta.services.equipment_case_executor  # noqa: F401
    import meta.services.inventory_case_executor  # noqa: F401
    from meta.core import bo_framework as _bf_mod
    from meta.services import sales_order_return_actions as _so_ra
    from meta.services.document_number_service import DocumentNumberService
    import meta.tests.omni.test_omni_after_sale_service as as_tests

    seq = {'n': 0}

    def _fake_allocate(self, object_type, payload, *, required=False):
        seq['n'] += 1
        return 'SO-E2E-%04d' % seq['n']

    monkeypatch.setattr(DocumentNumberService, 'allocate_for', _fake_allocate)
    monkeypatch.setattr(_so_ra, 'ensure_idempotency_table', lambda ds: None)
    table_map = {
        'sales_order': 'sales_orders',
        'sales_order_line': 'sales_order_lines',
        'sales_order_schedule': 'sales_order_schedules',
    }

    def _fake_execute(object_type, action, params=None):
        if action != 'crud_create':
            raise AssertionError('unexpected bo action: %s' % action)
        table = table_map[object_type]
        ds = as_tests._ACTIVE_DS
        cols = set(ds.get_table_columns(table))
        data = {k: v for k, v in (params or {}).items() if k in cols}
        new_id = ds.insert(table, data)
        return SimpleNamespace(success=True, data={'id': new_id}, message='')

    monkeypatch.setattr(_bf_mod.bo_framework, 'execute', _fake_execute)
    return _build_after_sale()


def test_pos_after_sale_e2e_return_inspect_refund_idempotent(monkeypatch):
    _conn, ds = _after_sale_ds(monkeypatch)
    port = _StubRefundPort()
    svc = OmniAfterSaleService(ds, refund_port=port)
    payload = {
        'retail_transaction_id': 101, 'line_id': 201,
        'after_sale_type': 'return', 'reason_code': 'wrong_size',
        'qty': 1, 'amount': 100, 'as_of': AS_MOMENT,
        'platform_after_sale_no': 'POS-E2E-1',
    }

    created = svc.create_after_sale(payload, actor='clerk')
    case_id = created['case']['id']
    assert created['idempotent'] is False
    assert created['prejudge']['can_return'] is True
    assert created['prejudge']['refund_channel'] == 'pos_original'
    assert created['prejudge']['return_location_id'] == 8
    # 并重复推送幂等：同平台售后单号只落一个 case
    dup_create = svc.create_after_sale(payload, actor='clerk')
    assert dup_create['idempotent'] is True
    assert dup_create['case']['id'] == case_id
    assert ds.query(
        "SELECT COUNT(*) AS n FROM cases WHERE external_ref = 'POS-E2E-1'"
    )[0]['n'] == 1

    approved = svc.approve_after_sale(
        case_id, {'as_of': AS_MOMENT}, actor='clerk')
    retail_return_id = approved['execution']['retail_return_id']
    assert retail_return_id
    dup_approve = svc.approve_after_sale(
        case_id, {'as_of': AS_MOMENT}, actor='clerk')
    assert dup_approve['idempotent'] is True
    assert ds.query(
        'SELECT COUNT(*) AS n FROM retail_returns WHERE local_seq = ?',
        [case_id])[0]['n'] == 1

    inspected = svc.inspect_after_sale(case_id, {
        'as_of': AS_MOMENT, 'inspect_qty': 1, 'disposition': 'restock'},
        actor='clerk')
    assert inspected['inspection']['sellable_qty'] == 1
    dup_inspect = svc.inspect_after_sale(case_id, {
        'as_of': AS_MOMENT, 'inspect_qty': 1, 'disposition': 'restock'},
        actor='clerk')
    assert dup_inspect['idempotent'] is True
    balance = ds.query(
        "SELECT qty_on_hand FROM inventory_balances WHERE location_id = 8 "
        "AND item_id = ? AND stock_status = 'unrestricted' "
        "AND stock_segment_type = 'owned'", [ITEM_ID])[0]
    assert balance['qty_on_hand'] == 1

    refund = svc.request_refund(
        case_id, {'as_of': AS_MOMENT, 'refund_seq': 1}, actor='clerk')
    assert refund['refund']['mode'] == 'original'
    assert refund['refund']['channel'] == 'pos_original'
    assert refund['refund']['status'] == 'pending_l1'
    assert refund['idempotent'] is False
    dup_refund = svc.request_refund(
        case_id, {'as_of': AS_MOMENT, 'refund_seq': 1}, actor='clerk')
    assert dup_refund['idempotent'] is True
    assert dup_refund['refund']['refund_seq'] == 1
    assert len(port.calls) == 1


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
