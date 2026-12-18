# -*- coding: utf-8 -*-
"""P0 验收（research-mto-fulfillment-fusion §9）：成本终算快照 / 在途对账 / produce 闸口。

覆盖：
  1. 终算写入不可变快照，视图暴露 finalized_*，后续领料只改实时值不改冻结值；
  2. 重复终算幂等（同一工单只落一行快照）；
  3. 在途日结差异入 outbox + 建 wms_count 任务，同日重跑不重复建；
  4. cancelled 工单 produce gate=block 且发射 wo.not_ready_to_ship。
"""

import sqlite3

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.delivery.transit import TRANSIT_MISMATCH_EVENT, TRANSIT_OVERDUE_EVENT
from meta.services import fulfillment_action_registrations as reg
from meta.services import work_order_completion
from meta.services.delivery_transit_reconcile_service import (
    build_origin_key,
    run_reconcile,
)
from meta.services.work_order_closure_service import WorkOrderClosureService
from meta.tests.shared import work_order_cost_fixtures as fx
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

COST_TABLES = [
    'work_orders',
    'service_events',
    'work_order_components',
    'work_order_operations',
    'work_order_permits',
    'sales_order_schedules',
    'sla_milestones',
    'tasks',
    'inventory_reservations',
    'time_entries',
    'type_definitions',
    'purchase_order_lines',
    'vendor_invoice_lines',
    'work_order_cost_snapshot',
]

TRANSIT_TABLES = ['deliveries', 'delivery_lines', 'inventory_balances', 'tasks',
                  'type_definitions']

_seq = {'n': 0}


def _next() -> int:
    _seq['n'] += 1
    return _seq['n']


def _create_cost_view(conn) -> None:
    """按 yaml 声明生成 work_order_cost 视图（不手抄 SQL）。"""
    from meta.core.schema_generator import SchemaGenerator
    from meta.tools.sync_schema import get_all_meta_objects

    for obj in get_all_meta_objects():
        if getattr(obj, 'id', None) == 'work_order_cost':
            conn.execute(
                SchemaGenerator('sqlite').generate_create_table(obj))
            return
    raise AssertionError('缺 work_order_cost 声明')


@pytest.fixture()
def cost_ds():
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    create_tables(conn, COST_TABLES)
    fx.create_aux_tables(conn)
    _create_cost_view(conn)
    yield MemDataSource(conn)
    conn.close()


@pytest.fixture()
def transit_ds():
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    create_tables(conn, TRANSIT_TABLES)
    yield MemDataSource(conn)
    conn.close()


def _work_order(ds, status='Resolved', **extra) -> int:
    n = _next()
    row = {
        'work_order_no': 'WO-P0-%04d' % n,
        'order_type': 'production',
        'status': status,
    }
    row.update(extra)
    return ds.insert('work_orders', row)


def _component(ds, work_order_id, issued=10, returned=10, cost=0) -> int:
    return ds.insert('work_order_components', {
        'work_order_id': work_order_id,
        'component_item_id': 11,
        'qty_issued': issued,
        'qty_returned': returned,
        'issue_cost_amount': cost,
    })


def test_finalize_writes_snapshot_and_view_exposes_finalized(cost_ds):
    ds = cost_ds
    wo = _work_order(ds)
    _component(ds, wo, cost=120)

    result = WorkOrderClosureService(ds).close_work_order(wo, actor='alice')
    assert result['already_closed'] is False
    assert result['cost_snapshot_id']

    snapshot = ds.query(
        "SELECT * FROM work_order_cost_snapshot WHERE work_order_id = ?", [wo])[0]
    assert snapshot['material_actual_amount'] == pytest.approx(120)
    assert snapshot['labor_actual_amount'] == pytest.approx(0)
    assert snapshot['outsourced_actual_amount'] == pytest.approx(0)
    assert snapshot['total_actual_amount'] == pytest.approx(120)
    assert snapshot['finalized_at'] == result['cost_finalized_at']
    assert snapshot['finalized_by'] == 'alice'
    assert snapshot['source_hash']

    view = ds.query(
        "SELECT * FROM work_order_cost WHERE work_order_id = ?", [wo])[0]
    assert view['material_actual_amount'] == pytest.approx(120)
    assert view['finalized_total_amount'] == pytest.approx(120)
    assert view['finalized_at'] == result['cost_finalized_at']
    assert view['snapshot_id'] == result['cost_snapshot_id']

    # 终算后新增领料：视图实时值变化，冻结快照保持不变
    _component(ds, wo, issued=5, returned=5, cost=80)
    view_after = ds.query(
        "SELECT * FROM work_order_cost WHERE work_order_id = ?", [wo])[0]
    assert view_after['material_actual_amount'] == pytest.approx(200)
    assert view_after['finalized_total_amount'] == pytest.approx(120)
    frozen = ds.query(
        "SELECT total_actual_amount FROM work_order_cost_snapshot "
        "WHERE work_order_id = ?", [wo])[0]
    assert frozen['total_actual_amount'] == pytest.approx(120)


def test_repeated_close_keeps_single_snapshot(cost_ds):
    ds = cost_ds
    wo = _work_order(ds)
    _component(ds, wo, cost=90)
    service = WorkOrderClosureService(ds)

    first = service.close_work_order(wo, actor='alice')
    second = service.close_work_order(wo, actor='bob')

    assert second['already_closed'] is True
    assert second['cost_finalized_at'] == first['cost_finalized_at']
    rows = ds.query(
        "SELECT id FROM work_order_cost_snapshot WHERE work_order_id = ?", [wo])
    assert len(rows) == 1
    assert rows[0]['id'] == first['cost_snapshot_id']


def _seed_transit(ds) -> None:
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'DLV-P0-1',
        'doc_type': 'shipment',
        'direction': 'outbound',
        'org_id': 1,
        'transit_location_id': 5,
        'transit_mode': 'inventory',
        'shipped_at': '2026-12-10 08:00:00',
        'status': 'shipped',
    })
    ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': 1,
        'item_id': 11,
        'planned_qty': 10,
        'status': 'shipped',
    })


def _seed_overdue_type_config(ds, overdue_days=3) -> None:
    """发运类型配置超期阈值；缺配置时 threshold=0 ⇒ 不参与超期扫描。"""
    ds.insert('type_definitions', {
        'code': 'shipment',
        'name': '发运',
        'scope_bo': 'delivery',
        'level': 'header',
        'milestone_flow': 'shipped,arrived',
        'transit_overdue_days': overdue_days,
    })


def _seed_overdue(ds) -> int:
    """只用于超期扫描：没有行 ⇒ 不产生新的在途差异。"""
    return ds.insert('deliveries', {
        'delivery_no': 'DLV-P0-OVERDUE',
        'doc_type': 'shipment',
        'direction': 'outbound',
        'org_id': 1,
        'transit_location_id': 5,
        'transit_mode': 'inventory',
        'shipped_at': '2026-01-01 00:00:00',
        'status': 'shipped',
    })


def test_transit_reconcile_enqueues_once_and_reuses_task(transit_ds):
    ds = transit_ds
    _seed_transit(ds)
    _seed_overdue_type_config(ds)
    overdue_id = _seed_overdue(ds)

    first = run_reconcile(ds, actor='tester', reconcile_date='2026-12-11')
    data = first['data']
    assert data['mismatches'] == 1
    assert data['events_queued'] == 1
    assert len(data['tasks']) == 1
    # P2-f：超期扫描并入同一日结作业（不再单开作业）
    assert data['overdue'] >= 1
    assert data['overdue_events_queued'] == data['overdue']
    overdue_events = ds.query(
        "SELECT * FROM event_outbox WHERE event_name = ?",
        [TRANSIT_OVERDUE_EVENT])
    assert overdue_events
    assert str(overdue_id) in str(overdue_events[0]['payload'])

    item = {
        'org_id': 1,
        'transit_location_id': 5,
        'item_id': 11,
        'reconcile_date': '2026-12-11',
    }
    tasks = ds.query("SELECT * FROM tasks")
    assert len(tasks) == 1
    assert tasks[0]['task_kind'] == 'wms_count'
    assert tasks[0]['origin_key'] == build_origin_key(item)
    assert tasks[0]['status'] == 'pending'

    events = ds.query(
        "SELECT * FROM event_outbox WHERE event_name = ?",
        [TRANSIT_MISMATCH_EVENT])
    assert len(events) == 1

    # 同日重跑：outbox 幂等吸收（仍只有一行），任务复用
    again = run_reconcile(ds, actor='tester', reconcile_date='2026-12-11')
    assert again['data']['mismatches'] == 1
    assert again['data']['tasks'][0]['task_id'] == data['tasks'][0]['task_id']
    assert len(ds.query("SELECT * FROM tasks")) == 1
    assert len(ds.query(
        "SELECT * FROM event_outbox WHERE event_name = ?",
        [TRANSIT_MISMATCH_EVENT])) == 1

    # 次日仍不平：每日事件各记一条，但同一差异任务不重复派生
    run_reconcile(ds, actor='tester', reconcile_date='2026-12-12')
    assert len(ds.query(
        "SELECT * FROM event_outbox WHERE event_name = ?",
        [TRANSIT_MISMATCH_EVENT])) == 2
    assert len(ds.query("SELECT * FROM tasks")) == 1

    # 超期事件同日幂等：重跑不再入队，扫描结果仍在
    assert again['data']['overdue'] >= 1
    assert again['data']['overdue_events_queued'] == 0
    assert len(ds.query(
        "SELECT * FROM event_outbox WHERE event_name = ?",
        [TRANSIT_OVERDUE_EVENT])) == len(overdue_events)


class _Cursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeDS:
    """按调用顺序吐预置行（produce 闸口用）。"""

    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def execute(self, sql, params=()):  # noqa: ARG002
        if sql.lstrip().upper().startswith('PRAGMA'):
            return _Cursor(None)
        return _Cursor(self.rows.pop(0) if self.rows else None)


def test_produce_gate_blocks_cancelled_and_emits_event(cost_ds, monkeypatch):
    ds = cost_ds
    _component(ds, _work_order(ds, status='Cancelled'), cost=0)
    cancelled_wo = ds.query(
        "SELECT id FROM work_orders WHERE status = 'Cancelled'")[0]['id']

    gate = reg._produce_gate(ds, cancelled_wo, 'Cancelled')
    assert gate['gate'] == 'block'
    assert gate['reasons'] == ['wo_cancelled']
    assert gate['messages'] == [
        work_order_completion.GATE_REASONS['wo_cancelled'][1]]

    emitted = []
    monkeypatch.setattr(reg, '_emit_not_ready_to_ship',
                        lambda _ds, wo_id, gate='block': emitted.append(
                            (wo_id, gate)))
    fake = _FakeDS(rows=[(cancelled_wo, 'Cancelled', None)])
    monkeypatch.setattr(reg, '_get_ds', lambda: fake)

    result = reg.work_order_produce_handler(
        {'source_demand_type': 'sales_order_schedule',
         'source_demand_id': '1'}, {})

    assert result['success'] is False
    assert '生产未就绪' in result['message']
    assert emitted == [(cancelled_wo, 'block')]


def test_gate_policy_is_declared_once():
    """策略表驱动：等级 / 原因码 / 事件名只声明在 work_order_completion。"""
    reasons = work_order_completion.GATE_REASONS
    assert work_order_completion.NOT_READY_EVENT == 'wo.not_ready_to_ship'
    assert reasons['wo_cancelled'][0] == work_order_completion.GATE_BLOCK
    assert reasons['receipt_short'][0] == work_order_completion.GATE_BLOCK
    assert reasons['wo_not_resolved'][0] == work_order_completion.GATE_WARN
    assert reasons['material_open'][0] == work_order_completion.GATE_WARN
    assert work_order_completion.gate_level(['wo_not_resolved']) == \
        work_order_completion.GATE_WARN
    assert work_order_completion.gate_level(
        ['wo_not_resolved', 'receipt_short']) == work_order_completion.GATE_BLOCK
    assert work_order_completion.gate_level([]) == work_order_completion.GATE_PASS


def test_produce_gate_warn_emits_event_and_exposes_receipt(cost_ds,
                                                           monkeypatch):
    """warn 不阻断，但必须发同一事件并在回执中暴露原因。"""
    ds = cost_ds
    wo = _work_order(ds, status='Resolved')
    _component(ds, wo, issued=5, returned=0)

    gate = reg._produce_gate(ds, wo, 'Resolved')
    assert gate['gate'] == 'warn'
    assert gate['reasons'] == ['material_open']

    emitted = []
    monkeypatch.setattr(reg, '_emit_not_ready_to_ship',
                        lambda _ds, wo_id, gate='block': emitted.append(
                            (wo_id, gate)))
    monkeypatch.setattr(
        reg, '_produce_gate',
        lambda _ds, _wo, _status: gate)
    monkeypatch.setattr(reg, '_get_ds',
                        lambda: _FakeDS(rows=[(wo, 'Resolved', None)]))

    result = reg.work_order_produce_handler(
        {'source_demand_type': 'sales_order_schedule',
         'source_demand_id': '1'}, {})

    assert result['success'] is True
    assert result['data']['gate'] == 'warn'
    assert result['data']['gate_reasons'] == ['material_open']
    assert result['data']['gate_messages'] == [
        work_order_completion.GATE_REASONS['material_open'][1]]
    assert emitted == [(wo, 'warn')]