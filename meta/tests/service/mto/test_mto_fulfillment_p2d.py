# -*- coding: utf-8 -*-
"""P2-d 验收（research-mto-fulfillment-fusion §6:292 / §7 D1 / INV-3）。

覆盖：
  1. produce 闸口「完工入库量」口径：work_orders 无 qty 列，只能读 planned_qty；
     修前该查询恒抛异常被吞成 0，导致 receipt_short 永不告警（假通过）。
  2. 完工入库量与影子比对同源：只计已过账收货单的 posted_qty。
  3. 无计划数量（planned_qty 为空）的工单不误报。
"""

import json
import sqlite3

import pytest

from meta.services import fulfillment_action_registrations as reg
from meta.services import work_order_completion
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

TABLES = ['work_orders', 'work_order_components', 'deliveries',
          'delivery_lines', 'task_kind_profiles', 'tasks']

_seq = {'n': 0}


def _next() -> int:
    _seq['n'] += 1
    return _seq['n']


@pytest.fixture()
def ds():
    conn = _tds.new_compat_conn()
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


def _work_order(ds, *, status='Resolved', planned=10, order_type='production'):
    return ds.insert('work_orders', {
        'work_order_no': 'WO-P2D-%04d' % _next(),
        'order_type': order_type,
        'status': status,
        'planned_qty': planned,
        'item_id': 11,
    })


def _receipt(ds, work_order_id, qty, *, header_status='posted',
             posted_qty=None, line_status='posted'):
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'RCV-P2D-%04d' % _next(),
        'doc_type': 'purchase_delivery',
        'direction': 'internal',
        'status': header_status,
        'source_doc_type': 'work_order',
        'source_doc_id': work_order_id,
    })
    ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': _next(),
        'item_id': 11,
        'planned_qty': qty,
        'arrived_qty': qty,
        'posted_qty': qty if posted_qty is None else posted_qty,
        'status': line_status,
    })


def test_gate_reads_planned_qty_and_blocks_receipt_short(ds):
    """回归：修前读不存在的 qty 列 → 异常被吞 → receipt_short 永不触发。

    P2-g 起 `receipt_short` 由 warn 升为 block（完工入库不足禁止进入发运）。
    """
    work_order_id = _work_order(ds, planned=10)

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    assert gate['gate'] == 'block'
    assert gate['reasons'] == ['receipt_short']
    assert gate['messages'] == [
        work_order_completion.GATE_REASONS['receipt_short'][1]]


def test_gate_passes_when_posted_completion_covers_plan(ds):
    work_order_id = _work_order(ds, planned=10)
    _receipt(ds, work_order_id, 10)

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    # 闸口回执除 gate/reasons/messages 外还带 tolerance（容差快照），逐键断言
    assert gate['gate'] == 'pass'
    assert gate['reasons'] == []
    assert gate['messages'] == []


def test_gate_counts_only_posted_receipt_qty(ds):
    work_order_id = _work_order(ds, planned=10)
    # 已到货但未过账：不计入完工入库量；草稿收货单同样不计
    _receipt(ds, work_order_id, 10, posted_qty=0)
    _receipt(ds, work_order_id, 6, header_status='released')

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    assert gate['gate'] == 'block'
    assert gate['reasons'] == ['receipt_short']


def test_gate_ignores_work_order_without_planned_qty(ds):
    work_order_id = _work_order(ds, planned=None)

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    # 闸口回执除 gate/reasons/messages 外还带 tolerance（容差快照），逐键断言
    assert gate['gate'] == 'pass'
    assert gate['reasons'] == []
    assert gate['messages'] == []


# ======================================================================
# P2-d 三方对账（计划 / 完工入库 / 发运）：差异必须可归属
# ======================================================================

AS_OF = '2026-12-12'
IN_WINDOW = '2026-12-05 00:00:00'


def _mto_work_order(ds, *, status, planned, schedule_id=501):
    return ds.insert('work_orders', {
        'work_order_no': 'WO-P2D-MTO-%04d' % _next(),
        'order_type': 'production',
        'status': status,
        'planned_qty': planned,
        'item_id': 11,
        'source_demand_type': 'sales_order_schedule',
        'source_demand_id': schedule_id,
        'created_at': IN_WINDOW,
    })


def _shipment(ds, schedule_id, qty):
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'DLV-P2D-%04d' % _next(),
        'doc_type': 'sales_delivery',
        'direction': 'outbound',
        'status': 'posted',
    })
    return ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': _next(),
        'schedule_id': schedule_id,
        'item_id': 11,
        'planned_qty': qty,
        'shipped_qty': qty,
        'status': 'posted',
    })


def _reconcile(ds, **kwargs):
    from meta.services.fulfillment_completion_shadow_service import reconcile
    return reconcile(ds, as_of=AS_OF, **kwargs)['data']


def test_tri_reconcile_marks_balanced_when_completed_equals_shipped(ds):
    work_order_id = _mto_work_order(ds, status='Resolved', planned=10)
    _receipt(ds, work_order_id, 10)
    _shipment(ds, 501, 10)

    data = _reconcile(ds)

    item = data['items'][0]
    assert item['attribution'] == 'balanced'
    assert item['attributed'] is True
    assert item['completion_variance'] == pytest.approx(0.0)
    assert item['shipment_variance'] == pytest.approx(0.0)
    assert data['unattributed_count'] == 0


def test_tri_reconcile_attributes_in_process_and_awaiting_shipment(ds):
    in_process = _mto_work_order(ds, status='In Progress', planned=10,
                                schedule_id=501)
    _receipt(ds, in_process, 4)
    waiting = _mto_work_order(ds, status='Resolved', planned=10,
                              schedule_id=502)
    _receipt(ds, waiting, 10)

    data = _reconcile(ds)
    by_schedule = {i['schedule_id']: i for i in data['items']}

    assert by_schedule[501]['attribution'] == 'in_process'
    assert by_schedule[501]['attributed'] is True
    assert by_schedule[502]['attribution'] == 'awaiting_shipment'
    assert by_schedule[502]['attributed'] is True
    assert data['unattributed_count'] == 0
    assert data['by_attribution'] == {'in_process': 1, 'awaiting_shipment': 1}


def test_tri_reconcile_flags_over_shipped_as_unattributed(ds):
    work_order_id = _mto_work_order(ds, status='Resolved', planned=10)
    _receipt(ds, work_order_id, 10)
    _shipment(ds, 501, 12)

    data = _reconcile(ds)

    item = data['items'][0]
    assert item['attribution'] == 'over_shipped'
    assert item['attributed'] is False
    assert item['shipment_variance'] == pytest.approx(2.0)
    assert data['unattributed_count'] == 1
    assert data['unattributed'][0]['work_order_id'] == work_order_id


def test_tri_reconcile_flags_short_completion_on_final_status(ds):
    work_order_id = _mto_work_order(ds, status='Closed', planned=10)
    _receipt(ds, work_order_id, 6)

    data = _reconcile(ds)

    assert data['items'][0]['attribution'] == 'short_completion'
    assert data['items'][0]['attributed'] is False


def test_tri_reconcile_flags_shipment_before_completion(ds):
    _mto_work_order(ds, status='In Progress', planned=10)
    _shipment(ds, 501, 3)

    data = _reconcile(ds)

    assert data['items'][0]['attribution'] == 'shipped_before_completion'
    assert data['unattributed_count'] == 1


def test_tri_reconcile_tolerance_explains_small_over_shipment(ds):
    work_order_id = _mto_work_order(ds, status='Resolved', planned=10)
    _receipt(ds, work_order_id, 10)
    _shipment(ds, 501, 10.5)

    data = _reconcile(ds, tolerance=0.5)

    assert data['items'][0]['attribution'] == 'balanced'
    assert data['unattributed_count'] == 0


def test_tri_reconcile_handler_windows_and_reports(ds, monkeypatch):
    from meta.services import fulfillment_completion_shadow_service as shadow

    monkeypatch.setattr(shadow, '_get_ds', lambda: ds)
    work_order_id = _mto_work_order(ds, status='Resolved', planned=10)
    _receipt(ds, work_order_id, 10)
    _shipment(ds, 501, 10)

    result = shadow.mto_tri_reconcile_handler(
        {'as_of': AS_OF, 'window_days': 30}, {})

    assert result['success'] is True
    assert result['data']['action'] == 'fulfillment.mto_tri_reconcile'
    assert result['data']['window_start'] == '2026-11-12 00:00:00'
    assert result['data']['work_orders'] == 1


# ======================================================================
# P2-d 日结作业：未归属差异按工单派生处理任务（origin_key 幂等）
# ======================================================================

def _seed_wms_count(ds):
    """作业类型配置是建任务校验的真源（生产由 v371 种子提供）。"""
    ds.insert('task_kind_profiles', {
        'kind': 'wms_count',
        'label': '盘点',
        'category': 'verify',
        'is_warehouse_task_required': 0,
        'transaction_profile': 'adjust',
        'stock_mode': 'any',
        'allowed_doc_ref_types': 'inventory_count_line',
        'allowed_group_types': 'count_batch',
        'result_profile': 'count_variance',
        'phase': 'P1',
        'is_enabled': 1,
        'created_at': '2026-12-01 00:00:00',
    })


def test_tri_reconcile_handler_derives_unattributed_tasks_idempotently(
        ds, monkeypatch):
    from meta.services import fulfillment_completion_shadow_service as shadow

    monkeypatch.setattr(shadow, '_get_ds', lambda: ds)
    _seed_wms_count(ds)
    work_order_id = _mto_work_order(ds, status='Resolved', planned=10)
    _receipt(ds, work_order_id, 10)
    _shipment(ds, 501, 12)

    data = shadow.mto_tri_reconcile_handler({'as_of': AS_OF}, {})['data']

    assert data['unattributed_count'] == 1
    assert data['derived_task_count'] == 1
    tasks = ds.query('SELECT * FROM tasks')
    assert len(tasks) == 1
    assert tasks[0]['origin_key'] == shadow.build_unattributed_origin_key(
        work_order_id, AS_OF)
    assert tasks[0]['task_kind'] == 'wms_count'
    inputs = _tds.loads_json(tasks[0]['inputs'])
    assert inputs['work_order_id'] == work_order_id
    assert inputs['attribution'] == 'over_shipped'

    # 同日重跑：origin_key 幂等，不重复建任务
    again = shadow.mto_tri_reconcile_handler({'as_of': AS_OF}, {})['data']
    assert again['derived_task_count'] == 0
    assert again['derived_tasks'] == []
    assert len(ds.query('SELECT * FROM tasks')) == 1

    # 次日仍不平：新对账日一条新任务
    next_day = shadow.mto_tri_reconcile_handler(
        {'as_of': '2026-12-13'}, {})['data']
    assert next_day['derived_task_count'] == 1
    assert len(ds.query('SELECT * FROM tasks')) == 2


def test_tri_reconcile_handler_derives_no_task_when_balanced(ds, monkeypatch):
    from meta.services import fulfillment_completion_shadow_service as shadow

    monkeypatch.setattr(shadow, '_get_ds', lambda: ds)
    work_order_id = _mto_work_order(ds, status='Resolved', planned=10)
    _receipt(ds, work_order_id, 10)
    _shipment(ds, 501, 10)

    data = shadow.mto_tri_reconcile_handler({'as_of': AS_OF}, {})['data']

    assert data['unattributed_count'] == 0
    assert data['derived_task_count'] == 0
    assert ds.query('SELECT * FROM tasks') == []