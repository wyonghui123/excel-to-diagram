# -*- coding: utf-8 -*-
"""GAP-03：委外进度七态（work_order_operation.subcontract_progress）。

派生规则见 spec-outsourcing-operation §6.2：
  closed > settled > received > partially_received > material_sent
  > po_open > pending_po；工序已取消为 cancelled（spec 未列，避免误判）。
字段为虚拟字段（storage: virtual），由 computation_service 单次 IN(...) 聚合。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services.computation_service import ComputationService
from meta.tests.shared import subcontract_fixtures as F
from meta.tests.shared.subcontract_fixtures import (
    OPERATION_ID,
    ORG_ID,
    PO_ID,
    PO_LINE_ID,
    SERVICE_ITEM_ID,
    UOM_ID,
    build,
    seed_invoice_line,
)

_receipt_seq = [0]


def _progress(ds, status='running', qty_sent=0, outside=True):
    records = [{'id': OPERATION_ID, 'status': status, 'qty_sent': qty_sent,
                'is_outside_processing': 1 if outside else 0}]
    out = ComputationService().compute_by_semantics(
        'work_order_operation', records, data_source=ds)
    return out[0]['subcontract_progress']


def _receive(conn, ds, qty, rejected=0.0, status='posted'):
    """种入一张委外收货（deliveries + delivery_lines）。"""
    _receipt_seq[0] += 1
    delivery_id = ds.insert('deliveries', {
        'delivery_no': 'SUB-RCV-%s' % _receipt_seq[0],
        'doc_type': 'subcontract_receipt', 'direction': 'inbound',
        'status': status, 'inventory_org_id': ORG_ID})
    line_id = ds.insert('delivery_lines', {
        'delivery_id': delivery_id, 'line_no': 1,
        'item_id': SERVICE_ITEM_ID, 'order_id': PO_ID,
        'order_line_id': PO_LINE_ID, 'uom_id': UOM_ID,
        'planned_qty': qty, 'arrived_qty': qty, 'rejected_qty': rejected,
        'status': status})
    return line_id


def _settle(conn, ds, receipt_line_id, status='posted',
            reversal_of_invoice_id=None):
    invoice_id = seed_invoice_line(
        ds, receipt_line_id=receipt_line_id, status=status,
        reversal_of_invoice_id=reversal_of_invoice_id)
    conn.execute(
        'UPDATE vendor_invoice_lines SET order_line_id = ? '
        'WHERE invoice_id = ?', [PO_LINE_ID, invoice_id])
    return invoice_id


@pytest.fixture
def make_env():
    opened = []

    def _make(**kwargs):
        conn, ds = build(**kwargs)
        opened.append(conn)
        return conn, ds

    yield _make
    for conn in opened:
        conn.close()


def test_pending_po_when_no_operation_po_line(make_env):
    conn, ds = make_env(seed_po_line=False)
    assert _progress(ds) == 'pending_po'


def test_po_open_after_subcontract_po_created(make_env):
    conn, ds = make_env()
    assert _progress(ds) == 'po_open'


def test_material_sent_before_any_receipt(make_env):
    conn, ds = make_env()
    assert _progress(ds, qty_sent=4) == 'material_sent'


def test_partially_received(make_env):
    conn, ds = make_env()
    _receive(conn, ds, 4)
    assert _progress(ds, qty_sent=4) == 'partially_received'


def test_received_when_cumulative_reaches_po_qty(make_env):
    conn, ds = make_env()
    _receive(conn, ds, 6)
    _receive(conn, ds, 4)
    assert _progress(ds, qty_sent=10) == 'received'


def test_settled_by_valid_invoice(make_env):
    conn, ds = make_env()
    receipt_line_id = _receive(conn, ds, 10)
    _settle(conn, ds, receipt_line_id)
    assert _progress(ds, qty_sent=10) == 'settled'


def test_cancelled_invoice_does_not_settle(make_env):
    conn, ds = make_env()
    receipt_line_id = _receive(conn, ds, 10)
    _settle(conn, ds, receipt_line_id, status='cancelled')
    assert _progress(ds, qty_sent=10) == 'received'


def test_reversal_invoice_does_not_settle(make_env):
    conn, ds = make_env()
    receipt_line_id = _receive(conn, ds, 10)
    _settle(conn, ds, receipt_line_id, reversal_of_invoice_id=999)
    assert _progress(ds, qty_sent=10) == 'received'


def test_completed_operation_is_closed(make_env):
    conn, ds = make_env()
    assert _progress(ds, status='completed') == 'closed'


def test_cancelled_operation_is_cancelled(make_env):
    conn, ds = make_env()
    assert _progress(ds, status='cancelled') == 'cancelled'


def test_non_outside_operation_has_no_progress(make_env):
    conn, ds = make_env(seed_po_line=False)
    assert _progress(ds, outside=False) is None