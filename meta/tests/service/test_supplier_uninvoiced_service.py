# -*- coding: utf-8 -*-
"""供应商待开票台账取数服务测试（Spec §5）。

口径:
  · 余量算术只验证「读视图」，不重算；
  · 桶语义集中断言 classify_bucket；
  · 匹配模式激活标记走真实解析链（vendor_accounts → 参数 → po_based）。
"""

import os

import pytest

# 台账夹具需要给临时 SQLite 回填日期 / 模式（与 test_supplier_uninvoiced_view.py 同口径）
os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services.supplier_uninvoiced_service import (
    BUCKET_INVOICED_UNRECEIVED,
    BUCKET_ORDERED_UNRECEIVED,
    BUCKET_UNINVOICED_RECEIPT,
    ERR_BUCKET_INVALID,
    ERR_DATE_INVALID,
    ERR_DATE_REQUIRED,
    ERR_ORG_REQUIRED,
    ERR_SUPPLIER_REQUIRED,
    ERR_VIEW_MISSING,
    SupplierUninvoicedError,
    SupplierUninvoicedService,
    classify_bucket,
)
from meta.tests.factories._vendor_invoice_helpers import (
    ORG_ID,
    RECEIPT_ID,
    RECEIPT_LINE_ID,
    SCHEDULE_ID,
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    insert_edge,
    make_env,
    seed_purchase_order,
    seed_receipt_line,
    seed_vendor_account,
)

DATE_FROM = '2026-11-01'
DATE_TO = '2026-11-30'


def _make_env(tmp_path, *, mode=None):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    ds.execute(
        "UPDATE party_relations SET party1_id = ?, party2_id = ?, role = 'vendor' "
        'WHERE id = ?',
        [SUPPLIER_ACCOUNT_ID, SUPPLIER_PARTY_ID, SUPPLIER_ACCOUNT_ID + 1000])
    if mode:
        ds.execute(
            'UPDATE vendor_accounts SET invoice_match_mode = ? WHERE id = ?',
            [mode, SUPPLIER_ACCOUNT_ID])
    ds.commit()
    return ds


def _seed_po(ds, *, promised_qty=10.0, promised_date='2026-11-10',
             unit_price=10.0, **kwargs):
    seed_purchase_order(ds, promised_qty=promised_qty, unit_price=unit_price,
                        **kwargs)
    schedule_id = kwargs.get('schedule_id', SCHEDULE_ID)
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? '
               'WHERE id = ?', [promised_date, schedule_id])
    ds.commit()


def _seed_receipt(ds, *, qty_received=6.0, receipt_date='2026-11-05'):
    seed_receipt_line(ds, qty_received=qty_received)
    ds.execute('UPDATE receipts SET receipt_date = ? WHERE id = ?',
               [receipt_date, RECEIPT_ID])
    ds.commit()


def _list(ds, **overrides):
    params = {
        'org_id': ORG_ID,
        'supplier_account_id': SUPPLIER_ACCOUNT_ID,
        'date_from': DATE_FROM,
        'date_to': DATE_TO,
    }
    params.update(overrides)
    return SupplierUninvoicedService(ds).list(**params)


# ------------------------------------------------------------------ 三桶
def test_classify_bucket_owner():
    assert classify_bucket({'basis': 'po', 'open_qty': 3}) == \
        BUCKET_ORDERED_UNRECEIVED
    assert classify_bucket({'basis': 'receipt', 'open_qty': 3}) == \
        BUCKET_UNINVOICED_RECEIPT
    assert classify_bucket({'basis': 'po', 'open_qty': -1}) == \
        BUCKET_INVOICED_UNRECEIVED
    assert classify_bucket({'basis': 'po', 'open_qty': 0}) is None


# ------------------------------------------------------------------ B1
def test_po_schedule_row_default_mode(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, promised_qty=10.0, unit_price=10.0)

    result = _list(ds)

    assert result['total'] == 1
    row = result['rows'][0]
    assert row['source_object'] == 'purchase_order_schedule'
    assert row['basis'] == 'po'
    assert row['bucket'] == BUCKET_ORDERED_UNRECEIVED
    assert row['open_qty'] == pytest.approx(10.0)
    assert row['open_amount'] == pytest.approx(100.0)
    assert row['is_active_basis'] is True
    assert row['supplier_match_mode'] == 'po_based'
    assert row['accrual_eligible'] == 0
    assert result['totals'] == [{
        'basis': 'po',
        'bucket': BUCKET_ORDERED_UNRECEIVED,
        'currency_code': 'CNY',
        'row_count': 1,
        'open_qty': pytest.approx(10.0),
        'open_amount': pytest.approx(100.0),
        'amount_missing_count': 0,
    }]
    assert result['mode_summary'] == [{
        'supplier_account_id': SUPPLIER_ACCOUNT_ID,
        'match_mode': 'po_based',
        'active_basis': 'po',
    }]


def test_negative_open_qty_is_invoiced_unreceived(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, promised_qty=10.0, unit_price=10.0)
    insert_edge(ds, rule_id='po_schedule_to_vendor_invoice_line',
                source_bo='purchase_order_schedule', source_id=SCHEDULE_ID,
                target_line_id=9001, quantity=12.0, pool='billing')

    row = _list(ds)['rows'][0]

    assert row['open_qty'] == pytest.approx(-2.0)
    assert row['open_amount'] == pytest.approx(-20.0)
    assert row['bucket'] == BUCKET_INVOICED_UNRECEIVED


# ------------------------------------------------------------------ B2
def test_receipt_row_hidden_under_po_mode(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds, qty_received=6.0)

    active = _list(ds)
    assert active['total'] == 1
    assert active['rows'][0]['basis'] == 'po'

    diagnostic = _list(ds, include_inactive=True)
    assert diagnostic['total'] == 2
    by_basis = {row['basis']: row for row in diagnostic['rows']}
    assert by_basis['receipt']['is_active_basis'] is False
    assert by_basis['receipt']['bucket'] == BUCKET_UNINVOICED_RECEIPT
    assert by_basis['receipt']['accrual_eligible'] == 1
    assert by_basis['receipt']['open_qty'] == pytest.approx(6.0)


def test_vendor_gr_based_activates_receipt_row(tmp_path):
    ds = _make_env(tmp_path, mode='gr_based')
    _seed_po(ds)
    _seed_receipt(ds, qty_received=6.0)

    result = _list(ds)

    assert result['total'] == 1
    assert result['rows'][0]['basis'] == 'receipt'
    assert result['rows'][0]['supplier_match_mode'] == 'gr_based'
    assert result['rows'][0]['is_active_basis'] is True


def test_bucket_filter_and_date_range(tmp_path):
    ds = _make_env(tmp_path, mode='gr_based')
    _seed_po(ds)
    _seed_receipt(ds, qty_received=6.0, receipt_date='2026-10-05')

    # 收货日在 10 月，11 月区间内不应出现
    assert _list(ds)['total'] == 0
    assert _list(ds, date_from='2026-10-01', date_to='2026-10-31',
                 bucket=[BUCKET_UNINVOICED_RECEIPT])['total'] == 1
    assert _list(ds, date_from='2026-10-01', date_to='2026-10-31',
                 bucket=[BUCKET_ORDERED_UNRECEIVED])['total'] == 0


# ------------------------------------------------------------ 参数与分页
def test_required_parameter_errors(tmp_path):
    ds = _make_env(tmp_path)

    with pytest.raises(SupplierUninvoicedError) as exc:
        SupplierUninvoicedService(ds).list(org_id=None,
                                           supplier_account_id=SUPPLIER_ACCOUNT_ID,
                                           date_from=DATE_FROM, date_to=DATE_TO)
    assert exc.value.code == ERR_ORG_REQUIRED

    with pytest.raises(SupplierUninvoicedError) as exc:
        _list(ds, supplier_account_id=None)
    assert exc.value.code == ERR_SUPPLIER_REQUIRED

    with pytest.raises(SupplierUninvoicedError) as exc:
        _list(ds, date_from=None)
    assert exc.value.code == ERR_DATE_REQUIRED

    with pytest.raises(SupplierUninvoicedError) as exc:
        _list(ds, date_from='2026/11/01')
    assert exc.value.code == ERR_DATE_INVALID

    with pytest.raises(SupplierUninvoicedError) as exc:
        _list(ds, date_from='2026-12-01', date_to='2026-11-01')
    assert exc.value.code == ERR_DATE_INVALID

    with pytest.raises(SupplierUninvoicedError) as exc:
        _list(ds, bucket=['unknown_bucket'])
    assert exc.value.code == ERR_BUCKET_INVALID


def test_pagination_slices_after_bucket_filter(tmp_path):
    ds = _make_env(tmp_path)
    for seq in range(3):
        _seed_po(ds, po_id=7001 + seq, po_line_id=7101 + seq,
                 schedule_id=7201 + seq, order_no='PO-{0}'.format(seq))

    result = _list(ds, page=2, page_size=2)

    assert result['total'] == 3
    assert len(result['rows']) == 1
    assert len(result['totals']) == 1
    assert result['totals'][0]['row_count'] == 3


def test_view_missing_raises_explicit_error(tmp_path):
    ds = _make_env(tmp_path)
    ds.execute('DROP VIEW v_supplier_uninvoiced_line')
    ds.commit()

    with pytest.raises(SupplierUninvoicedError) as exc:
        _list(ds)
    assert exc.value.code == ERR_VIEW_MISSING


# ------------------------------------------------------------ 模式漂移
def test_detect_mode_drift(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)
    _seed_receipt(ds)
    insert_edge(ds, source_bo='receipt_line', source_id=RECEIPT_LINE_ID,
                target_line_id=9001, quantity=1.0, pool='ap_match')
    insert_edge(ds, rule_id='po_schedule_to_vendor_invoice_line',
                source_bo='receipt_line', source_id=RECEIPT_LINE_ID,
                target_line_id=9001, quantity=1.0, pool='billing')

    rows = SupplierUninvoicedService(ds).detect_mode_drift(
        org_id=ORG_ID, supplier_account_id=SUPPLIER_ACCOUNT_ID)['rows']

    assert len(rows) == 1
    assert rows[0]['source_object'] == 'receipt_line'
    assert rows[0]['billing_qty'] == pytest.approx(1.0)
    assert rows[0]['ap_match_qty'] == pytest.approx(1.0)
    assert rows[0]['supplier_account_id'] == SUPPLIER_ACCOUNT_ID