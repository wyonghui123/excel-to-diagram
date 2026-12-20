# -*- coding: utf-8 -*-
"""W10-1 三单匹配补强 + 发票例外处置 / 供应商级容差覆盖（M3）。

合并自 test_vendor_invoice_match_gaps.py + test_vendor_invoice_exception_disposition.py。

覆盖 R-VI-38 ~ R-VI-47：
  源单状态白名单 / 费用对账（多 PO、折扣负值、费用余量、无锚点）/
  UOM 一致性 / 多异常 JSON 数组 / no_receipt 放行 / PO 税额比对 / 容差方向。
M3（spec-supplier-uninvoiced-ledger §13.4）：
  resolve_param 供应商覆盖层（price / qty）/ override_match 超差放行必须给
  责任人 + 处置码 / 非超差（no_receipt）放行不要求处置码 / 非法处置码拒绝。

#14（默认参数回归 = 既有 25 例 match 测试）由 test_vendor_invoice_match.py 承担。
"""

import pytest

from meta.services.vendor_invoice_match_service import (
    ERR_CHARGE_MULTI_PO,
    ERR_SOURCE_STATUS,
    ERR_UOM,
    MODE_SHIPMENT_BASED,
    REASON_CHARGE_EXHAUSTED,
    REASON_CHARGE_UNANCHORED,
    REASON_FREIGHT,
    REASON_NO_RECEIPT,
    REASON_PO_TAX,
    REASON_PRICE,
    REASON_PRICE_UNDER,
    REASON_QTY_RECEIPT,
    VendorInvoiceError,
    VendorInvoiceMatchService,
    parse_reasons,
)
from meta.tests.factories import _vendor_invoice_helpers as H

PO2_ID = 7002
PO2_LINE_ID = 7102
PO2_SCHEDULE_ID = 7202
PO2_RECEIPT_ID = 7302
PO2_RECEIPT_LINE_ID = 7402


@pytest.fixture()
def ds(tmp_path):
    env = H.make_env(tmp_path)  # 内含 seed_params（零容差基线）
    H.seed_type_definitions(env)
    H.seed_charge_params(env)
    return env


@pytest.fixture()
def service(ds):
    return VendorInvoiceMatchService(ds, ds)


def _goods_charge_invoice(ds, *, invoice_no='VI-GAP-1', match_mode='gr_based',
                          goods_qty=10.0, goods_unit_price=10.0,
                          goods_net=100.0, charge_net=30.0,
                          charge_line_type_id=H.LINE_TYPE_FREIGHT_ID):
    """物料行 + 费用行（费用 qty=1，单价 = 净额），头金额 = 行合计。"""
    net = goods_net + charge_net
    invoice_id = H.insert_invoice(
        ds, invoice_no=invoice_no, match_mode=match_mode,
        net_amount=net, tax_amount=0.0, gross_amount=net)
    goods_line = H.insert_line(
        ds, invoice_id, line_no=1, qty=goods_qty, unit_price=goods_unit_price,
        net_amount=goods_net, tax_amount=0.0, gross_amount=goods_net,
        receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=goods_unit_price)
    charge_line = H.insert_line(
        ds, invoice_id, line_no=2, qty=1.0, unit_price=charge_net,
        net_amount=charge_net, tax_amount=0.0, gross_amount=charge_net,
        line_type_id=charge_line_type_id)
    return invoice_id, goods_line, charge_line


def _seed_second_po(ds, *, surcharge=0.0):
    H.seed_purchase_order(
        ds, po_id=PO2_ID, order_no='PO-0002', po_line_id=PO2_LINE_ID,
        schedule_id=PO2_SCHEDULE_ID, promised_qty=10.0, unit_price=10.0,
        header_surcharge_amount=surcharge)
    H.seed_receipt_line(
        ds, receipt_id=PO2_RECEIPT_ID, receipt_line_id=PO2_RECEIPT_LINE_ID,
        schedule_id=PO2_SCHEDULE_ID, order_line_id=PO2_LINE_ID, qty_received=10.0)


def _two_po_invoice(ds, *, invoice_no, charge_net):
    net = 200.0 + charge_net
    invoice_id = H.insert_invoice(
        ds, invoice_no=invoice_no, net_amount=net, tax_amount=0.0,
        gross_amount=net)
    H.insert_line(ds, invoice_id, line_no=1, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=10.0)
    H.insert_line(ds, invoice_id, line_no=2, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  receipt_line_id=PO2_RECEIPT_LINE_ID, po_unit_price=10.0)
    H.insert_line(ds, invoice_id, line_no=3, qty=1.0, unit_price=charge_net,
                  net_amount=charge_net, tax_amount=0.0,
                  gross_amount=charge_net,
                  line_type_id=H.LINE_TYPE_FREIGHT_ID)
    return invoice_id


# ---------------------------------------------------------------- 费用对账
# #1 折扣负值参与目标：50 + (-20) = 30
def test_charge_total_matches_surcharge_plus_discount(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0,
                          header_surcharge_amount=50.0,
                          header_discount_amount=-20.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id, _, _ = _goods_charge_invoice(ds, charge_net=30.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'matched'
    assert result['match_exception_reason'] is None


# #2 费用合计与目标偏差超容差 → 头级 VI_FREIGHT_OVER_TOLERANCE
def test_charge_total_over_target_is_header_exception(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0,
                          header_surcharge_amount=50.0,
                          header_discount_amount=-20.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id, _, _ = _goods_charge_invoice(ds, charge_net=50.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'exception'
    assert result['match_exception_reason'] == REASON_FREIGHT


# #3 多 PO 且任一 PO 头费用非 0 → 硬错（需拆票）
def test_multi_po_charge_line_rejected_when_any_header_fee(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0,
                          header_surcharge_amount=50.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    _seed_second_po(ds)
    invoice_id = _two_po_invoice(ds, invoice_no='VI-GAP-3', charge_net=30.0)

    with pytest.raises(VendorInvoiceError) as exc:
        service.match(invoice_id)

    assert exc.value.rule == ERR_CHARGE_MULTI_PO


# #4 多 PO 但各头费用全 0 且费用合计 0 → 放行
def test_multi_po_charge_line_ok_when_all_header_fees_zero(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    _seed_second_po(ds)
    invoice_id = _two_po_invoice(ds, invoice_no='VI-GAP-4', charge_net=0.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'matched'
    assert result['match_exception_reason'] is None


# #5 纯费用发票（无 PO 锚点）→ 行例外 VI_CHARGE_UNANCHORED
def test_pure_charge_invoice_without_po_is_exception(ds, service):
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-5', net_amount=100.0, tax_amount=0.0,
        gross_amount=100.0)
    H.insert_line(ds, invoice_id, qty=1.0, unit_price=100.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  line_type_id=H.LINE_TYPE_FREIGHT_ID)

    result = service.match(invoice_id)

    assert result['match_status'] == 'exception'
    assert result['match_exception_reason'] == REASON_CHARGE_UNANCHORED
    line = H.get_lines(ds, invoice_id)[0]
    assert line['match_status'] == 'exception'
    assert line['match_exception_reason'] == REASON_CHARGE_UNANCHORED


# #6 同一 PO 第二张发票重复报销同额附加费 → VI_CHARGE_EXHAUSTED
def test_second_invoice_repeating_charge_is_exhausted(ds, service):
    H.seed_purchase_order(ds, promised_qty=20.0, unit_price=10.0,
                          header_surcharge_amount=50.0)
    H.seed_receipt_line(ds, qty_received=20.0)
    first_id, _, _ = _goods_charge_invoice(
        ds, invoice_no='VI-GAP-6A', charge_net=50.0)
    service.submit(first_id)
    service.post(first_id)

    second_id, _, _ = _goods_charge_invoice(
        ds, invoice_no='VI-GAP-6B', charge_net=50.0)
    result = service.match(second_id)

    assert result['match_status'] == 'exception'
    assert REASON_CHARGE_EXHAUSTED in parse_reasons(
        result['match_exception_reason'])


# ---------------------------------------------------------------- 源单状态
# #7 PO closed 仍有余量 → VI_SOURCE_STATUS_INVALID
def test_closed_po_rejected(ds, service):
    H.seed_purchase_order(ds, status='closed')
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-7', match_mode='po_based', net_amount=100.0,
        tax_amount=0.0, gross_amount=100.0)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  schedule_id=H.SCHEDULE_ID, po_unit_price=10.0)

    with pytest.raises(VendorInvoiceError) as exc:
        service.match(invoice_id)

    assert exc.value.rule == ERR_SOURCE_STATUS


# #8 收货单 draft 作为 3-way 锚点 → VI_SOURCE_STATUS_INVALID
def test_draft_receipt_rejected(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    H.seed_receipt_line(ds, qty_received=10.0, receipt_status='draft')
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-8', net_amount=100.0, tax_amount=0.0,
        gross_amount=100.0)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=10.0)

    with pytest.raises(VendorInvoiceError) as exc:
        service.match(invoice_id)

    assert exc.value.rule == ERR_SOURCE_STATUS


# ---------------------------------------------------------------- UOM / 多异常
# #9 发票行 uom ≠ 源单 uom → VI_UOM_MISMATCH
def test_uom_mismatch_rejected(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0,
                          uom_id=H.UOM_ID)
    H.seed_receipt_line(ds, qty_received=10.0, uom_id=H.UOM_ID)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-9', net_amount=100.0, tax_amount=0.0,
        gross_amount=100.0)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=10.0,
                  uom_id=H.UOM_ID + 1)

    with pytest.raises(VendorInvoiceError) as exc:
        service.match(invoice_id)

    assert exc.value.rule == ERR_UOM


# #10 一行同时超量（容差内）+ 超价 → reason 为 2 元 JSON 数组
def test_line_with_price_and_qty_over_reports_both_reasons(ds, service):
    H.set_param(ds, 'vi_qty_tolerance_receipt', '10')
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-10', net_amount=115.5, tax_amount=0.0,
        gross_amount=115.5)
    H.insert_line(ds, invoice_id, qty=10.5, unit_price=11.0,
                  net_amount=115.5, tax_amount=0.0, gross_amount=115.5,
                  receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=10.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'exception'
    assert result['match_exception_reason'].startswith('[')
    assert parse_reasons(result['match_exception_reason']) == [
        REASON_QTY_RECEIPT, REASON_PRICE]


# ---------------------------------------------------------------- no_receipt
# #11 gr_based 行无收货锚点 → no_receipt，override 后可提交并过账
def test_gr_based_line_without_receipt_can_override_and_post(ds, service):
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-11', net_amount=100.0, tax_amount=0.0,
        gross_amount=100.0)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=0.0, gross_amount=100.0,
                  po_unit_price=10.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'unmatched'
    assert result['match_exception_reason'] == REASON_NO_RECEIPT
    line = H.get_lines(ds, invoice_id)[0]
    assert line['match_status'] == 'no_receipt'
    assert line['match_exception_reason'] == REASON_NO_RECEIPT

    service.override_match(invoice_id, reason='先开票后收货')
    service.submit(invoice_id)
    out = service.post(invoice_id)

    assert out['status'] == 'posted'


# ---------------------------------------------------------------- 税额 / 容差方向
# #12 vi_po_tax_compare=true 且行税额偏离 PO 税率重算值 → VI_PO_TAX_MISMATCH
def test_po_tax_compare_flags_mismatch(ds, service):
    H.set_param(ds, 'vi_po_tax_compare', 'true')
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0,
                          tax_rate_percent=13)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-12', net_amount=100.0, tax_amount=5.0,
        gross_amount=105.0)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=10.0,
                  net_amount=100.0, tax_amount=5.0, gross_amount=105.0,
                  receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=10.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'exception'
    assert result['match_exception_reason'] == REASON_PO_TAX


# #13 tolerance_direction='both' 时单价低于 PO 价超容差 → price_under_tolerance
def test_price_below_po_with_both_direction_is_exception(ds, service):
    H.set_param_direction(ds, 'vi_price_tolerance', 'both')
    H.seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    H.seed_receipt_line(ds, qty_received=10.0)
    invoice_id = H.insert_invoice(
        ds, invoice_no='VI-GAP-13', net_amount=90.0, tax_amount=11.7,
        gross_amount=101.7)
    H.insert_line(ds, invoice_id, qty=10.0, unit_price=9.0,
                  net_amount=90.0, tax_amount=11.7, gross_amount=101.7,
                  receipt_line_id=H.RECEIPT_LINE_ID, po_unit_price=10.0)

    result = service.match(invoice_id)

    assert result['match_status'] == 'exception'
    assert result['match_exception_reason'] == REASON_PRICE_UNDER


# ---------------------------------------------------------------- 直发 shipment_based
def _shipment_service(shipment, delivery, open_qty=0.0):
    svc = VendorInvoiceMatchService.__new__(VendorInvoiceMatchService)
    svc._shipment_line = lambda _id: dict(shipment)
    svc._delivery = lambda _id: dict(delivery)
    # 余量算术已下沉到视图 v_supplier_uninvoiced_line；此处只校验路由与守卫
    svc._open_qty_from_view = lambda _mode, _id: open_qty
    return svc


def test_open_qty_shipment_based_reads_ledger_view():
    svc = _shipment_service(
        {'id': 700, 'qty': 10.0, 'status': 'shipped', 'delivery_id': 88},
        {'id': 88, 'status': 'shipped'}, open_qty=6.0)

    assert svc._open_qty(None, MODE_SHIPMENT_BASED, shipment_line_id=700) == 6.0


def test_open_qty_shipment_based_rejects_draft_delivery():
    svc = _shipment_service(
        {'id': 700, 'qty': 10.0, 'status': 'shipped', 'delivery_id': 88},
        {'id': 88, 'status': 'draft'})

    with pytest.raises(VendorInvoiceError) as exc:
        svc._open_qty(None, MODE_SHIPMENT_BASED, shipment_line_id=700)
    assert exc.value.rule == 'AP_SHIPMENT_NOT_SHIPPED'


# ============================================================================
# M3 发票例外处置 + 供应商级容差覆盖
# 依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §13.4
#   - resolve_param 供应商覆盖层：price / qty 两类容差支持按供应商覆盖；
#   - override_match 放行超差行（price_* / qty_*）必须给责任人 + 处置码；
#   - 非超差（no_receipt）放行不要求处置码。
# 容差判定 owner 不变：本段只验证「覆盖值前置命中」与「放行前置校验」，
# 不重复实现 _allowed_bounds 的阈值比较。
# ============================================================================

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


# --- P2 PG 兼容（批 53）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
