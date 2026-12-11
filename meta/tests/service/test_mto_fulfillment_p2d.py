# -*- coding: utf-8 -*-
"""P2-d 验收（research-mto-fulfillment-fusion §6:292 / §7 D1 / INV-3）。

覆盖：
  1. produce 闸口「完工入库量」口径：work_orders 无 qty 列，只能读 planned_qty；
     修前该查询恒抛异常被吞成 0，导致 receipt_short 永不告警（假通过）。
  2. 完工入库量与影子比对同源：只计已过账收货单的 posted_qty。
  3. 无计划数量（planned_qty 为空）的工单不误报。
"""

import sqlite3

import pytest

from meta.services import fulfillment_action_registrations as reg
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

TABLES = ['work_orders', 'work_order_components', 'deliveries',
          'delivery_lines']

_seq = {'n': 0}


def _next() -> int:
    _seq['n'] += 1
    return _seq['n']


@pytest.fixture()
def ds():
    conn = sqlite3.connect(':memory:', isolation_level=None)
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


def test_gate_reads_planned_qty_and_flags_receipt_short(ds):
    """回归：修前读不存在的 qty 列 → 异常被吞 → receipt_short 永不触发。"""
    work_order_id = _work_order(ds, planned=10)

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    assert gate == {'gate': 'warn', 'reasons': ['receipt_short']}


def test_gate_passes_when_posted_completion_covers_plan(ds):
    work_order_id = _work_order(ds, planned=10)
    _receipt(ds, work_order_id, 10)

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    assert gate == {'gate': 'pass', 'reasons': []}


def test_gate_counts_only_posted_receipt_qty(ds):
    work_order_id = _work_order(ds, planned=10)
    # 已到货但未过账：不计入完工入库量；草稿收货单同样不计
    _receipt(ds, work_order_id, 10, posted_qty=0)
    _receipt(ds, work_order_id, 6, header_status='released')

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    assert gate['reasons'] == ['receipt_short']


def test_gate_ignores_work_order_without_planned_qty(ds):
    work_order_id = _work_order(ds, planned=None)

    gate = reg._produce_gate(ds, work_order_id, 'Resolved')

    assert gate == {'gate': 'pass', 'reasons': []}