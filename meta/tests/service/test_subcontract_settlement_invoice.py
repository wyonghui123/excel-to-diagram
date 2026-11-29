# -*- coding: utf-8 -*-
"""委外结算验收测试（GAP-14 超耗扣款 / GAP-02 发票匹配）。

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §9 / R-OS-09 / R-OS-16
种子数据集中在 meta/tests/shared/subcontract_fixtures.py；本文件不写原始 DML。
"""

import pytest

from meta.services.subcontract_service import SubcontractError, SubcontractService
from meta.services.vendor_invoice_match_service import (
    VendorInvoiceError,
    VendorInvoiceMatchService,
)
from meta.tests.shared.subcontract_fixtures import (
    COMPONENT_ID,
    OPERATION_ID,
    PO_LINE_ID,
    UOM_ID,
    build,
    seed_invoice_line,
    seed_pricing,
)

#: 发票行类型种子（v264 生产种子同码；测试库需自备）
VI_LINE_DISCOUNT_ID = 7203


def _build(**overrides):
    overrides.setdefault('component_qty_required', 60)
    return build(**overrides)


def _issue(svc, qty=20):
    return svc.issue_materials(OPERATION_ID,
                               [{'component_id': COMPONENT_ID, 'qty': qty}])


def _receive(svc, qty=4, **extra):
    line = {'work_order_operation_id': OPERATION_ID, 'qty_received': qty}
    line.update(extra)
    return svc.receive_and_consume([line])


def _delivery_line_id(receipt):
    return receipt['lines'][0]['delivery_line_id']


def _seed_discount_type(ds):
    ds.insert('type_definitions', {
        'id': VI_LINE_DISCOUNT_ID, 'code': 'VI_LINE_DISCOUNT',
        'name': '采购发票扣款', 'scope_bo': 'vendor_invoice', 'level': 'line',
        'line_category': 'misc', 'status': 'active'})


def _invoice_line_id(ds, invoice_id):
    rows = ds.query('SELECT id FROM vendor_invoice_lines WHERE invoice_id = ? '
                    'ORDER BY id', [invoice_id])
    return rows[0]['id']


# ----------------------------------------------------------------------
# GAP-14 超耗扣款（R-OS-16 / §9）
# ----------------------------------------------------------------------
def test_over_issue_counts_issued_minus_consumed_scrapped_returned():
    conn, ds = _build(component_issue_unit_cost='2')
    try:
        svc = SubcontractService(ds)
        _issue(svc, 20)
        _receive(svc, 4)                      # 耗用 4 × qty_per 2 = 8
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 4}])

        result = svc.resolve_over_issue(OPERATION_ID)

        assert result['order_line_id'] == PO_LINE_ID
        assert len(result['lines']) == 1
        line = result['lines'][0]
        assert line['issued_qty'] == pytest.approx(20)
        assert line['consumed_qty'] == pytest.approx(8)
        assert line['returned_qty'] == pytest.approx(4)
        assert line['over_qty'] == pytest.approx(8)
        assert line['qty'] == pytest.approx(-8)
        assert line['unit_price'] == pytest.approx(2)
        assert line['net_amount'] == pytest.approx(-16)
        assert result['total_amount'] == pytest.approx(-16)
    finally:
        conn.close()


def test_over_issue_skips_supplement_component():
    """R-OS-16：补料（over_issue_task_id 非空）不参与超耗扣款。"""
    conn, ds = _build(component_issue_unit_cost='2')
    try:
        svc = SubcontractService(ds)
        ds.update('work_order_components', COMPONENT_ID,
                  {'over_issue_task_id': 8801})
        _issue(svc, 20)

        assert svc.resolve_over_issue(OPERATION_ID)['lines'] == []
    finally:
        conn.close()


def test_create_over_issue_deduction_writes_negative_invoice_line():
    conn, ds = _build(component_issue_unit_cost='2')
    try:
        _seed_discount_type(ds)
        svc = SubcontractService(ds)
        _issue(svc, 20)
        _receive(svc, 4)
        svc.return_materials(OPERATION_ID,
                             [{'component_id': COMPONENT_ID, 'qty': 4}])
        invoice_id = seed_invoice_line(ds, None)

        created = svc.create_over_issue_deduction_lines(invoice_id, OPERATION_ID)

        assert created['total_amount'] == pytest.approx(-16)
        assert len(created['line_ids']) == 1
        row = ds.find_by_id('vendor_invoice_lines', created['line_ids'][0])
        assert row['qty'] == pytest.approx(-8)
        assert row['net_amount'] == pytest.approx(-16)
        assert row['unit_price'] == pytest.approx(2)
        assert row['match_status'] == 'matched'
        header = ds.find_by_id('vendor_invoices', invoice_id)
        assert header['net_amount'] == pytest.approx(-16)
    finally:
        conn.close()


def test_create_over_issue_deduction_requires_draft_invoice():
    conn, ds = _build(component_issue_unit_cost='2')
    try:
        svc = SubcontractService(ds)
        invoice_id = seed_invoice_line(ds, None, status='submitted')
        with pytest.raises(SubcontractError) as exc:
            svc.create_over_issue_deduction_lines(invoice_id, OPERATION_ID)
        assert exc.value.rule == 'OS_INVOICE_NOT_DRAFT'
    finally:
        conn.close()


# ----------------------------------------------------------------------
# GAP-02 委外收货行 → 发票匹配（R-OS-09）
# ----------------------------------------------------------------------
def _setup_invoice(ds, qty, unit_price, receive_qty=None, **receive_extra):
    svc = SubcontractService(ds)
    _issue(svc, 20)
    receipt = _receive(svc, qty if receive_qty is None else receive_qty,
                       **receive_extra)
    delivery_line_id = _delivery_line_id(receipt)
    invoice_id = seed_invoice_line(ds, delivery_line_id)
    line_id = _invoice_line_id(ds, invoice_id)
    ds.update('vendor_invoice_lines', line_id,
              {'qty': qty, 'unit_price': unit_price, 'uom_id': UOM_ID})
    return invoice_id, line_id


def test_subcontract_invoice_matches_within_settle_qty():
    conn, ds = _build(subcontract_fee='5')
    try:
        seed_pricing(ds)
        invoice_id, line_id = _setup_invoice(ds, 4, 5)

        result = VendorInvoiceMatchService(ds).match(invoice_id)

        assert result['match_status'] == 'matched'
        line = result['lines'][0]
        assert line['qty'] == pytest.approx(4)
        assert line['open_qty'] == pytest.approx(4)
        assert line['order_line_id'] == PO_LINE_ID
        assert ds.find_by_id('vendor_invoice_lines', line_id)['match_status'] \
            == 'matched'
    finally:
        conn.close()


def test_subcontract_invoice_rejects_qty_over_settlement():
    conn, ds = _build(subcontract_fee='5')
    try:
        seed_pricing(ds)
        invoice_id, _ = _setup_invoice(ds, 5, 5, receive_qty=4)

        with pytest.raises(VendorInvoiceError) as exc:
            VendorInvoiceMatchService(ds).match(invoice_id)
        assert exc.value.rule == 'OS_SETTLE_QTY_EXCEEDED'
    finally:
        conn.close()


def test_subcontract_defect_tier_price_must_equal_tier_price():
    conn, ds = _build(subcontract_fee='5')
    try:
        seed_pricing(ds)
        invoice_id, line_id = _setup_invoice(
            ds, 4, 5, defect_type='process_defect', qty_rejected=4)

        with pytest.raises(VendorInvoiceError) as exc:
            VendorInvoiceMatchService(ds).match(invoice_id)
        assert exc.value.rule == 'OS_PRICE_MISMATCH'

        # 改为档位价（good 费率兜底 8.5）后应匹配成功
        ds.update('vendor_invoice_lines', line_id, {'unit_price': 8.5})
        result = VendorInvoiceMatchService(ds).match(invoice_id)
        assert result['match_status'] == 'matched'
    finally:
        conn.close()