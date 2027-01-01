# -*- coding: utf-8 -*-
"""W12 采购发票过账策略守卫（R-VI-55 / R-VI-56 / R-VI-57）。

覆盖：
  · R-VI-55 供应商发票号必填（submit / post；参数 vi_require_supplier_invoice_no 可关）
  · R-VI-56 过账日期窗口（期间下界 / 未来上界；参数可调；红冲日期同受限）
  · R-VI-57 供应商启用状态（inactive 拒绝过账，active 放行）
"""

from datetime import date, timedelta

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


def _month_start_back(months):
    today = date.today()
    total = today.year * 12 + (today.month - 1) - months
    return date(total // 12, total % 12 + 1, 1)


def _ready_invoice(ds, service, *, invoice_no='VI-POLICY-1',
                   invoice_date='2026-11-01', supplier_invoice_no=None):
    """标准可过账场景：PO 10 / 收货 10 / 发票 10，返回已提交发票 ID。"""
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no=invoice_no, supplier_invoice_no=supplier_invoice_no,
        invoice_date=invoice_date)
    H.insert_line(
        ds, invoice_id, qty=10.0, unit_price=10.0,
        net_amount=100.0, tax_amount=13.0, gross_amount=113.0,
        receipt_line_id=H.RECEIPT_LINE_ID)
    service.submit(invoice_id)
    return invoice_id


# ---------------------------------------------------------------- R-VI-55

def test_submit_requires_supplier_invoice_no(ds, service):
    H.seed_purchase_order(ds)
    H.seed_receipt_line(ds)
    invoice_id = H.insert_invoice(ds, invoice_no='VI-NO-1')
    H.insert_line(ds, invoice_id, receipt_line_id=H.RECEIPT_LINE_ID)
    H.clear_supplier_invoice_no(ds, invoice_id)

    with pytest.raises(VendorInvoiceError) as exc:
        service.submit(invoice_id)

    assert exc.value.rule == 'VI_SUPPLIER_NO_REQUIRED'


def test_param_allows_missing_supplier_invoice_no(ds, service):
    H.set_param(ds, 'vi_require_supplier_invoice_no', 0)
    H.seed_purchase_order(ds)
    H.seed_receipt_line(ds)
    invoice_id = H.insert_invoice(ds, invoice_no='VI-NO-2')
    H.insert_line(ds, invoice_id, receipt_line_id=H.RECEIPT_LINE_ID)
    H.clear_supplier_invoice_no(ds, invoice_id)

    result = service.submit(invoice_id)

    assert result['status'] == 'submitted'


def test_post_requires_supplier_invoice_no(ds, service):
    invoice_id = _ready_invoice(ds, service, invoice_no='VI-NO-3')
    H.clear_supplier_invoice_no(ds, invoice_id)

    with pytest.raises(VendorInvoiceError) as exc:
        service.post(invoice_id)

    assert exc.value.rule == 'VI_SUPPLIER_NO_REQUIRED'


# ---------------------------------------------------------------- R-VI-56

def test_post_rejects_invoice_date_before_window(ds, service):
    lower = _month_start_back(2)
    invoice_id = _ready_invoice(
        ds, service, invoice_no='VI-DATE-OLD',
        invoice_date=(lower - timedelta(days=1)).isoformat())

    with pytest.raises(VendorInvoiceError) as exc:
        service.post(invoice_id)

    assert exc.value.rule == 'VI_PERIOD_CLOSED'


def test_post_accepts_invoice_date_on_lower_bound(ds, service):
    lower = _month_start_back(2)
    invoice_id = _ready_invoice(
        ds, service, invoice_no='VI-DATE-EDGE',
        invoice_date=lower.isoformat())

    assert service.post(invoice_id)['status'] == 'posted'


def test_post_rejects_future_posting_date(ds, service):
    future = date.today() + timedelta(days=1)
    invoice_id = _ready_invoice(
        ds, service, invoice_no='VI-DATE-FUTURE',
        invoice_date=future.isoformat())

    with pytest.raises(VendorInvoiceError) as exc:
        service.post(invoice_id)

    assert exc.value.rule == 'VI_POSTING_DATE_INVALID'


def test_param_widens_open_window(ds, service):
    H.set_param(ds, 'vi_period_open_months_back', 12)
    older = _month_start_back(12)
    invoice_id = _ready_invoice(
        ds, service, invoice_no='VI-DATE-WIDE',
        invoice_date=older.isoformat())

    assert service.post(invoice_id)['status'] == 'posted'


def test_reverse_red_date_outside_window_rejected(ds, service):
    H.seed_type_definitions(ds)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-RED-1', status='posted',
        invoice_date=date.today().isoformat())
    red_date = (date.today() + timedelta(days=10)).isoformat()

    with pytest.raises(VendorInvoiceError) as exc:
        service.reverse(invoice_id, reason='红字测试', invoice_date=red_date)

    assert exc.value.rule == 'VI_POSTING_DATE_INVALID'


# ---------------------------------------------------------------- R-VI-57

def test_post_rejects_inactive_supplier(ds, service):
    H.seed_vendor_account(ds, relation_status='inactive')
    invoice_id = _ready_invoice(ds, service, invoice_no='VI-SUP-OFF')

    with pytest.raises(VendorInvoiceError) as exc:
        service.post(invoice_id)

    assert exc.value.rule == 'VI_SUPPLIER_INACTIVE'


def test_post_allows_active_supplier(ds, service):
    H.seed_vendor_account(ds, relation_status='active')
    invoice_id = _ready_invoice(ds, service, invoice_no='VI-SUP-ON')

    assert service.post(invoice_id)['status'] == 'posted'


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    # 夹具表 DDL 不含 tenant_id（与生产 v252 迁移同口径），PG 模式放开严格租户守卫
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)