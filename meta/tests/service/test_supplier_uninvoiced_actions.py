# -*- coding: utf-8 -*-
"""M2：台账锚点 → 草稿采购发票动作测试（Spec §6 / 验收 2）。

口径:
  · 可开票量只读视图（经 `_open_qty_for`），本动作不重算；
  · 建单委派 `VendorInvoiceMatchService._insert_header/_insert_lines`；
  · 草稿不占可开票量（OQ-8）：生成后 open_qty 不变，落消耗边后才下降；
  · 发货行锚点自 M4 起支持（`shipment_based`，基数仍为计划量 V-11）。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services import supplier_uninvoiced_actions as actions
from meta.services.supplier_uninvoiced_actions import (
    ACTION_ID,
    ERR_ANCHOR_NOT_INVOICEABLE,
    ERR_ANCHOR_UNSUPPORTED,
    ERR_PRICE_REQUIRED,
    ERR_QTY_EXCEEDED,
    ERR_QTY_INVALID,
    SupplierUninvoicedInvoiceError,
    SupplierUninvoicedInvoiceGenerator,
    register_supplier_uninvoiced_actions,
)
from meta.services.vendor_invoice_match_service import VendorInvoiceMatchService
from meta.tests.factories._vendor_invoice_helpers import (
    CURRENCY_ID,
    DOC_TYPE_ID,
    ORG_ID,
    PO_ID,
    PO_LINE_ID,
    RECEIPT_LINE_ID,
    SCHEDULE_ID,
    SHIPMENT_LINE_ID,
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    insert_edge,
    make_env,
    seed_currency,
    seed_purchase_order,
    seed_receipt_line,
    seed_shipment_line,
    seed_tax_rate,
    seed_type_definitions,
    seed_vendor_account,
)

TAX_CODE_ID = 7701
INVOICE_NO = 'VI-TEST-0001'


def _make_env(tmp_path):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    seed_currency(ds)
    seed_type_definitions(ds)
    seed_tax_rate(ds, tax_code_id=TAX_CODE_ID, rate_percent=13.0)
    return ds


def _seed_po(ds, **kwargs):
    kwargs.setdefault('tax_code_id', TAX_CODE_ID)
    kwargs.setdefault('description', '测试物料A')
    seed_purchase_order(ds, **kwargs)
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? WHERE id = ?',
               ['2026-11-10', SCHEDULE_ID])
    ds.execute('UPDATE receipts SET receipt_date = ? WHERE id = ?',
               ['2026-11-05', 7301])
    ds.commit()


def _seed_receipt(ds, *, qty_received=6.0, **kwargs):
    seed_receipt_line(ds, qty_received=qty_received, **kwargs)


def _generator(ds):
    return SupplierUninvoicedInvoiceGenerator(
        ds, number_allocator=lambda _date, _type_id: INVOICE_NO)


def _open_qty(ds, source_object='receipt_line', anchor_id=RECEIPT_LINE_ID):
    service = VendorInvoiceMatchService(ds)
    spec = actions.SOURCE_SPECS[source_object]
    return service._open_qty_for(spec, anchor_id)


# ------------------------------------------------------------------ dry_run
def test_dry_run_prefill_for_receipt_anchor(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)

    data = _generator(ds).generate(
        source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
        dry_run=True)

    assert data['dry_run'] is True
    assert data['open_qty'] == pytest.approx(6.0)
    assert data['qty'] == pytest.approx(6.0)
    assert data['unit_price'] == pytest.approx(10.0)
    assert data['price_source'] == 'po'
    assert data['currency_code'] == 'CNY'
    assert data['tax_code_id'] == TAX_CODE_ID
    assert data['description'] == '测试物料A'
    assert data['net_amount'] == pytest.approx(60.0)
    assert data['tax_amount'] == pytest.approx(7.8)
    assert data['gross_amount'] == pytest.approx(67.8)
    assert data['header']['status'] == 'draft'
    assert data['header']['match_mode'] == 'gr_based'
    assert data['line']['receipt_line_id'] == RECEIPT_LINE_ID
    assert '草稿不占可开票量' in data['note']
    assert ds.query('SELECT COUNT(*) AS c FROM vendor_invoices')[0]['c'] == 0


# ------------------------------------------------------------------ 建单
def test_generate_creates_draft_invoice_for_receipt_anchor(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)

    data = _generator(ds).generate(
        source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
        supplier_invoice_no='SUP-001')

    assert data['dry_run'] is False
    assert data['invoice_no'] == INVOICE_NO
    header = ds.query('SELECT * FROM vendor_invoices WHERE id = ?',
                      [data['invoice_id']])[0]
    assert header['status'] == 'draft'
    assert header['match_status'] == 'unmatched'
    assert header['match_pricing_mode'] == 'manual'
    assert header['match_mode'] == 'gr_based'
    assert header['document_type_id'] == DOC_TYPE_ID
    assert header['document_category'] == 'invoice'
    assert int(header['direction']) == 1
    assert header['supplier_account_id'] == SUPPLIER_ACCOUNT_ID
    assert header['supplier_party_id'] == SUPPLIER_PARTY_ID
    assert header['currency_id'] == CURRENCY_ID
    assert header['org_id'] == ORG_ID
    assert header['supplier_invoice_no'] == 'SUP-001'
    assert float(header['net_amount']) == pytest.approx(60.0)
    assert float(header['tax_amount']) == pytest.approx(7.8)
    assert float(header['gross_amount']) == pytest.approx(67.8)
    assert float(header['rounding_diff']) == pytest.approx(0.0)

    line = ds.query('SELECT * FROM vendor_invoice_lines WHERE invoice_id = ?',
                    [data['invoice_id']])[0]
    assert line['receipt_line_id'] == RECEIPT_LINE_ID
    assert line['order_line_id'] == PO_LINE_ID
    assert line['description'] == '测试物料A'
    assert line['tax_code_id'] == TAX_CODE_ID
    assert float(line['qty']) == pytest.approx(6.0)
    assert float(line['unit_price']) == pytest.approx(10.0)
    assert line['price_source'] == 'po'
    assert line['match_status'] == 'unmatched'
    assert float(line['net_amount']) == pytest.approx(60.0)
    assert float(line['tax_amount']) == pytest.approx(7.8)
    assert float(line['gross_amount']) == pytest.approx(67.8)


def test_generate_po_schedule_anchor(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, promised_qty=10.0)

    data = _generator(ds).generate(
        source_object='purchase_order_schedule', source_line_id=SCHEDULE_ID)

    assert data['open_qty'] == pytest.approx(10.0)
    assert data['net_amount'] == pytest.approx(100.0)
    header = ds.query('SELECT * FROM vendor_invoices WHERE id = ?',
                      [data['invoice_id']])[0]
    assert header['match_mode'] == 'po_based'
    line = ds.query('SELECT * FROM vendor_invoice_lines WHERE invoice_id = ?',
                    [data['invoice_id']])[0]
    assert line['schedule_id'] == SCHEDULE_ID


# ------------------------------------------------------------------ OQ-8
def test_draft_does_not_consume_open_qty_until_posted(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)

    data = _generator(ds).generate(
        source_object='receipt_line', source_line_id=RECEIPT_LINE_ID)
    # 草稿阶段不占可开票量
    assert _open_qty(ds) == pytest.approx(6.0)
    assert data['open_qty_unchanged'] is True

    # 模拟过账写消耗边（ap_match 池）→ open_qty 下降
    insert_edge(ds, source_bo='receipt_line', source_id=RECEIPT_LINE_ID,
                target_line_id=data['invoice_line_id'], quantity=6.0,
                pool='ap_match')
    assert _open_qty(ds) == pytest.approx(0.0)


# ------------------------------------------------------------------ 校验
def test_qty_exceeded_is_rejected(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
            qty=7.0)
    assert exc.value.code == ERR_QTY_EXCEEDED
    assert ds.query('SELECT COUNT(*) AS c FROM vendor_invoices')[0]['c'] == 0


def test_qty_invalid_is_rejected(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
            qty=0)
    assert exc.value.code == ERR_QTY_INVALID


def test_manual_price_override_sets_price_source_manual(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)

    data = _generator(ds).generate(
        source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
        qty=6.0, unit_price=12.0)

    assert data['net_amount'] == pytest.approx(72.0)
    assert data['tax_amount'] == pytest.approx(9.36)
    line = ds.query('SELECT * FROM vendor_invoice_lines WHERE invoice_id = ?',
                    [data['invoice_id']])[0]
    assert line['price_source'] == 'manual'
    assert float(line['unit_price']) == pytest.approx(12.0)


def test_price_required_when_anchor_has_no_valuation_price(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, unit_price=None)
    _seed_receipt(ds)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=RECEIPT_LINE_ID)
    assert exc.value.code == ERR_PRICE_REQUIRED


def test_shipment_anchor_generates_shipment_based_draft(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    seed_shipment_line(ds, planned_date='2026-11-20',
                       shipped_at='2026-11-22 10:00:00')

    data = _generator(ds).generate(
        source_object='shipment_line', source_line_id=SHIPMENT_LINE_ID,
        dry_run=True)
    assert data['open_qty'] == pytest.approx(6.0)
    assert data['qty'] == pytest.approx(6.0)
    assert data['unit_price'] == pytest.approx(10.0)
    assert data['price_source'] == 'po'
    assert data['header']['match_mode'] == 'shipment_based'
    assert data['line']['shipment_line_id'] == SHIPMENT_LINE_ID

    created = _generator(ds).generate(
        source_object='shipment_line', source_line_id=SHIPMENT_LINE_ID)
    header = ds.query('SELECT * FROM vendor_invoices WHERE id = ?',
                      [created['invoice_id']])[0]
    assert header['match_mode'] == 'shipment_based'
    line = ds.query('SELECT * FROM vendor_invoice_lines WHERE invoice_id = ?',
                    [created['invoice_id']])[0]
    assert line['shipment_line_id'] == SHIPMENT_LINE_ID
    assert line['receipt_line_id'] is None
    assert line['order_line_id'] == PO_LINE_ID
    assert float(line['qty']) == pytest.approx(6.0)
    # 草稿不占可开票量（OQ-8）
    assert _open_qty(ds, 'shipment_line', SHIPMENT_LINE_ID) == pytest.approx(6.0)


def test_unknown_object_anchor_unsupported(tmp_path):
    ds = _make_env(tmp_path)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(source_object='unknown_object', source_line_id=1)
    assert exc.value.code == ERR_ANCHOR_UNSUPPORTED


def test_unknown_anchor_is_not_invoiceable(tmp_path):
    ds = _make_env(tmp_path)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=999999)
    assert exc.value.code == ERR_ANCHOR_NOT_INVOICEABLE


# ------------------------------------------------------------------ 动作入口
class _FakeRegistry(object):
    def __init__(self):
        self.calls = {}

    def register(self, action_id, handler, **kwargs):
        self.calls[action_id] = {'handler': handler, 'kwargs': kwargs}


def test_register_action_metadata():
    registry = _FakeRegistry()
    register_supplier_uninvoiced_actions(registry)

    assert ACTION_ID in registry.calls
    kwargs = registry.calls[ACTION_ID]['kwargs']
    assert kwargs['object_type'] == 'supplier_uninvoiced'
    assert kwargs['permission_required'] == 'vendor_invoice:create'
    assert kwargs['requires_auth'] is True
    assert kwargs['idempotent'] is False


def test_handler_returns_envelope(tmp_path, monkeypatch):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)
    monkeypatch.setattr(actions, '_action_data_source', lambda: ds)

    ok = actions.supplier_uninvoiced_generate_invoice_handler({
        'source_object': 'receipt_line',
        'source_line_id': RECEIPT_LINE_ID,
        'dry_run': True,
    })
    assert ok['success'] is True
    assert ok['data']['dry_run'] is True

    bad = actions.supplier_uninvoiced_generate_invoice_handler({
        'source_object': 'unknown_object',
        'source_line_id': 1,
    })
    assert bad['success'] is False
    assert bad['data'] is None
    assert bad['error_code'] == ERR_ANCHOR_UNSUPPORTED