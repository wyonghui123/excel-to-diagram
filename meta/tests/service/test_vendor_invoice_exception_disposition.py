# -*- coding: utf-8 -*-
"""发票例外处置 + 供应商级容差覆盖（M3）。

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §13.4
  - resolve_param 供应商覆盖层：price / qty 两类容差支持按供应商覆盖；
  - override_match 放行超差行（price_* / qty_*）必须给责任人 + 处置码；
  - 非超差（no_receipt）放行不要求处置码。

容差判定 owner 不变：本文件只验证「覆盖值前置命中」与「放行前置校验」，
不重复实现 _allowed_bounds 的阈值比较。
"""

import pytest

from meta.services.vendor_invoice_match_service import (
    VendorInvoiceError,
    VendorInvoiceMatchService,
)
from meta.tests.factories import _vendor_invoice_helpers as H


@pytest.fixture()
def ds(tmp_path):
    return H.make_env(tmp_path)


@pytest.fixture()
def service(ds):
    return VendorInvoiceMatchService(ds, ds)


def _ready_receipt_invoice(ds, *, qty=10.0, unit_price=10.0, net=100.0,
                           tax=13.0, gross=113.0, invoice_no='VI-M3-01'):
    """PO 承诺 10 / 收货 10，发票按收货行开票。"""
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no=invoice_no, net_amount=net, tax_amount=tax,
        gross_amount=gross)
    H.insert_line(ds, invoice_id, qty=qty, unit_price=unit_price,
                  net_amount=net, tax_amount=tax, gross_amount=gross,
                  receipt_line_id=H.RECEIPT_LINE_ID)
    return invoice_id


def _header(ds, invoice_id):
    return ds.query(
        'SELECT * FROM vendor_invoices WHERE id = ?', [invoice_id])[0]


# ------------------------------------------------------- 供应商容差覆盖层
def test_resolve_param_prefers_supplier_price_override(ds, service):
    H.seed_vendor_account(ds, price_tolerance_override=5.0)

    value = service.resolve_param(
        'vi_price_tolerance', org_id=H.ORG_ID,
        supplier_account_id=H.SUPPLIER_ACCOUNT_ID)

    assert value == pytest.approx(5.0)


def test_resolve_param_falls_back_when_supplier_override_empty(ds, service):
    H.seed_vendor_account(ds, price_tolerance_override=None)
    H.set_param(ds, 'vi_price_tolerance', 1.5)

    value = service.resolve_param(
        'vi_price_tolerance', org_id=H.ORG_ID,
        supplier_account_id=H.SUPPLIER_ACCOUNT_ID)

    assert value == pytest.approx(1.5)


def test_qty_override_applies_to_both_qty_tolerance_codes(ds, service):
    H.seed_vendor_account(ds, qty_tolerance_override=8.0, price_tolerance_override=None)

    for code in ('vi_qty_tolerance_receipt', 'vi_qty_tolerance_order'):
        value = service.resolve_param(
            code, org_id=H.ORG_ID,
            supplier_account_id=H.SUPPLIER_ACCOUNT_ID)
        assert value == pytest.approx(8.0)


def test_non_overridable_code_ignores_supplier_values(ds, service):
    H.seed_vendor_account(ds, price_tolerance_override=99.0,
                          qty_tolerance_override=99.0)
    H.set_param(ds, 'vi_amount_tolerance_abs', 0.5)

    value = service.resolve_param(
        'vi_amount_tolerance_abs', org_id=H.ORG_ID,
        supplier_account_id=H.SUPPLIER_ACCOUNT_ID)

    assert value == pytest.approx(0.5)


def test_supplier_price_override_clears_price_exception(ds, service):
    """组织容差 0：11 vs 10 单价超差；供应商覆盖 15% 后不再报价格例外。"""
    H.seed_vendor_account(ds, price_tolerance_override=15.0)
    invoice_id = _ready_receipt_invoice(
        ds, unit_price=11.0, net=110.0, tax=14.3, gross=124.3)

    result = service.match(invoice_id)

    assert result['match_status'] == 'matched'


# ------------------------------------------------------------ 例外处置前置校验
def test_tolerance_exception_override_requires_owner_and_disposition(ds, service):
    H.seed_vendor_account(ds)
    invoice_id = _ready_receipt_invoice(
        ds, unit_price=11.0, net=110.0, tax=14.3, gross=124.3)
    service.match(invoice_id)

    with pytest.raises(VendorInvoiceError) as err:
        service.override_match(invoice_id, reason='超收已确认')
    assert err.value.rule == 'VI_EXCEPTION_DISPOSITION_REQUIRED'
    # 拒绝时不得落任何部分更新
    assert H.get_lines(ds, invoice_id)[0]['match_status'] == 'exception'
    assert _header(ds, invoice_id)['match_status'] == 'exception'

    with pytest.raises(VendorInvoiceError) as err:
        service.override_match(invoice_id, reason='超收已确认',
                               exception_owner_id=7)
    assert err.value.rule == 'VI_EXCEPTION_DISPOSITION_REQUIRED'


def test_tolerance_exception_override_writes_owner_and_disposition(ds, service):
    H.seed_vendor_account(ds)
    invoice_id = _ready_receipt_invoice(
        ds, unit_price=11.0, net=110.0, tax=14.3, gross=124.3,
        invoice_no='VI-M3-02')
    service.match(invoice_id)

    out = service.override_match(
        invoice_id, reason='超收部分接受',
        exception_owner_id=7, exception_disposition='partial_accept')

    assert out['overridden_lines'] == 1
    header = _header(ds, invoice_id)
    assert header['match_status'] == 'overridden'
    assert header['exception_owner_id'] == 7
    assert header['exception_disposition'] == 'partial_accept'
    assert H.get_lines(ds, invoice_id)[0]['match_status'] == 'overridden'


def test_override_rejects_unknown_disposition(ds, service):
    H.seed_vendor_account(ds)
    invoice_id = _ready_receipt_invoice(
        ds, unit_price=11.0, net=110.0, tax=14.3, gross=124.3,
        invoice_no='VI-M3-03')
    service.match(invoice_id)

    with pytest.raises(VendorInvoiceError) as err:
        service.override_match(
            invoice_id, reason='超收', exception_owner_id=7,
            exception_disposition='not_a_disposition')

    assert err.value.rule == 'VI_EXCEPTION_DISPOSITION_INVALID'


def test_no_receipt_override_does_not_require_disposition(ds, service):
    H.seed_vendor_account(ds)
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-M3-NR', net_amount=100.0, tax_amount=0.0,
        gross_amount=100.0)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=10.0, net_amount=100.0,
                  tax_amount=0.0, gross_amount=100.0, po_unit_price=10.0)
    service.match(invoice_id)

    out = service.override_match(invoice_id, reason='先开票后收货')

    assert out['overridden_lines'] == 1
    assert H.get_lines(ds, invoice_id)[0]['match_status'] == 'overridden'