# -*- coding: utf-8 -*-
"""台账 M2.5（P0 细化）：账龄 / 基准日 / KPI 唯一 owner 测试（Spec §13.3）。

口径:
  · 账龄分桶只断言 `classify_aging()` 与 `list()['rows'][].aging_bucket`；
  · `as_of` 不参与 SQL 过滤，只影响账龄与 KPI 基准；
  · `metrics()` 吃分页前全量，按 (supplier_account_id, currency_code) 分组。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services.supplier_uninvoiced_service import (
    AGING_UNASSIGNED,
    BUCKET_ORDERED_UNRECEIVED,
    BUCKET_UNINVOICED_RECEIPT,
    ERR_AGING_EDGES_INVALID,
    ERR_AGING_INVALID,
    ERR_AS_OF_INVALID,
    SupplierUninvoicedError,
    SupplierUninvoicedService,
    classify_aging,
)
from meta.tests.factories._vendor_invoice_helpers import (
    ORG_ID,
    RECEIPT_ID,
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    insert_invoice,
    insert_line,
    make_env,
    seed_currency,
    seed_purchase_order,
    seed_receipt_line,
    seed_vendor_account,
)

DATE_FROM = '2026-11-01'
DATE_TO = '2026-11-30'
AS_OF = '2026-11-30'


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


def _set_date(ds, schedule_id, promised_date):
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? '
               'WHERE id = ?', [promised_date, schedule_id])
    ds.commit()


def _seed_po(ds, *, seq=1, promised_date='2026-11-10', promised_qty=10.0,
             unit_price=10.0):
    schedule_id = 7200 + seq
    seed_purchase_order(
        ds, promised_qty=promised_qty, unit_price=unit_price,
        po_id=7000 + seq, po_line_id=7100 + seq, schedule_id=schedule_id,
        order_no='PO-%04d' % seq)
    _set_date(ds, schedule_id, promised_date)
    return schedule_id


def _seed_receipt(ds, *, qty_received=6.0, receipt_date='2026-11-05',
                  schedule_id=7201, order_line_id=7101):
    seed_receipt_line(ds, qty_received=qty_received, schedule_id=schedule_id,
                      order_line_id=order_line_id)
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


# ------------------------------------------------------------------ 基准日
def test_as_of_defaults_to_date_to(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)

    default = _list(ds)
    assert default['as_of'] == DATE_TO
    assert isinstance(default['generated_at'], str)
    assert default['rows'][0]['aging_bucket'] == '0-30'

    later = _list(ds, as_of='2026-12-31')
    assert later['as_of'] == '2026-12-31'
    # 2026-12-31 − 2026-11-10 = 51 天
    assert later['rows'][0]['aging_bucket'] == '31-60'


def test_as_of_earlier_than_date_to_rejected(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds)

    with pytest.raises(SupplierUninvoicedError) as early:
        _list(ds, as_of='2026-11-15')
    assert early.value.code == ERR_AS_OF_INVALID

    with pytest.raises(SupplierUninvoicedError) as bad:
        _list(ds, as_of='2026/11/30')
    assert bad.value.code == ERR_AS_OF_INVALID


# ------------------------------------------------------------------ 分桶
def test_aging_bucket_boundaries_default_edges(tmp_path):
    ds = _make_env(tmp_path)
    cases = [
        ('2026-11-30', '0-30'),
        ('2026-10-31', '0-30'),
        ('2026-10-30', '31-60'),
        ('2026-10-01', '31-60'),
        ('2026-09-30', '61-90'),
        ('2026-09-01', '61-90'),
        ('2026-08-31', '90+'),
    ]
    expected = {}
    for index, (promised_date, bucket) in enumerate(cases, start=1):
        expected[_seed_po(ds, seq=index, promised_date=promised_date)] = bucket

    result = _list(ds, date_from='2026-08-01')

    assert result['total'] == len(cases)
    for row in result['rows']:
        assert row['aging_bucket'] == expected[row['schedule_id']]


def test_aging_bucket_unknown_when_no_dates(tmp_path):
    assert classify_aging({}, AS_OF) == AGING_UNASSIGNED
    assert classify_aging(
        {'posting_date': None, 'promised_date': None}, AS_OF) == AGING_UNASSIGNED
    # posting_date 优先于 promised_date（B2/B4 口径）
    assert classify_aging(
        {'posting_date': '2026-11-20', 'promised_date': '2020-01-01'},
        AS_OF) == '0-30'


def test_aging_filter_applied_after_classify(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, seq=1, promised_date='2026-11-30')
    _seed_po(ds, seq=2, promised_date='2026-08-31')

    result = _list(ds, date_from='2026-08-01', aging=['90+'])
    assert result['total'] == 1
    assert result['rows'][0]['aging_bucket'] == '90+'

    with pytest.raises(SupplierUninvoicedError) as invalid:
        _list(ds, aging=['bogus'])
    assert invalid.value.code == ERR_AGING_INVALID


# ------------------------------------------------------------------ KPI
def test_metrics_grouped_by_supplier_and_currency(tmp_path):
    ds = _make_env(tmp_path)
    seed_currency(ds, currency_id=2, code='USD', name='美元')
    _seed_po(ds, seq=1)
    _seed_po(ds, seq=2)
    _seed_po(ds, seq=3)
    _seed_po(ds, seq=4)
    # 7003 → 同一供应商主体的另一账户；7004 → USD
    ds.execute('UPDATE purchase_orders SET supplier_account_id = 8002 '
               'WHERE id = ?', [7003])
    ds.execute('UPDATE purchase_orders SET currency_id = 2 WHERE id = ?', [7004])
    ds.commit()

    result = _list(ds, supplier_account_id=None,
                   supplier_party_id=SUPPLIER_PARTY_ID, page_size=1)

    assert result['total'] == 4
    assert len(result['rows']) == 1  # 分页只截行，KPI 仍按全量算
    metrics = {(item['supplier_account_id'], item['currency_code']): item
               for item in result['metrics']}
    assert set(metrics) == {(8001, 'CNY'), (8002, 'CNY'), (8001, 'USD')}
    assert metrics[(8001, 'CNY')]['open_line_count'] == 2
    assert metrics[(8001, 'CNY')]['open_qty'] == pytest.approx(20.0)
    assert metrics[(8002, 'CNY')]['open_line_count'] == 1
    assert metrics[(8001, 'USD')]['open_line_count'] == 1


def test_metrics_accrual_amount_and_missing_price(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, seq=1, unit_price=10.0)
    _seed_po(ds, seq=2, promised_qty=5.0, unit_price=None)
    _seed_receipt(ds, qty_received=6.0)

    result = _list(ds, include_inactive=True)

    assert len(result['metrics']) == 1
    item = result['metrics'][0]
    assert item['open_line_count'] == 3
    # PO 100 + receipt 60；无价 PO 不计金额
    assert item['open_amount'] == pytest.approx(160.0)
    assert item['amount_missing_count'] == 1
    # 只有 receipt（accrual_eligible=1）进入可计提金额
    assert item['accrual_open_amount'] == pytest.approx(60.0)


def test_metrics_draft_rows_and_totals_groups_unchanged(tmp_path):
    ds = _make_env(tmp_path)
    _seed_po(ds, seq=1)
    _seed_receipt(ds, qty_received=6.0)
    invoice_id = insert_invoice(ds, invoice_no='VI-DRAFT', status='draft',
                                match_mode='po_based')
    insert_line(ds, invoice_id, qty=4.0, schedule_id=7201)

    result = _list(ds, include_inactive=True)

    assert result['metrics'][0]['draft_row_count'] == 1
    # totals 仍按 (basis, bucket, currency) 分组，组数不因 metrics 变化
    assert len(result['totals']) == 2
    assert {(item['basis'], item['bucket']) for item in result['totals']} == {
        ('po', BUCKET_ORDERED_UNRECEIVED),
        ('receipt', BUCKET_UNINVOICED_RECEIPT),
    }


# ------------------------------------------------------------------ 覆盖边界
def test_aging_edges_override(tmp_path):
    ds = _make_env(tmp_path)
    cases = [
        ('2026-11-30', '0-7'),
        ('2026-11-23', '0-7'),
        ('2026-11-22', '8-30'),
        ('2026-10-31', '8-30'),
        ('2026-10-30', '31-90'),
        ('2026-09-01', '31-90'),
        ('2026-08-31', '90+'),
    ]
    expected = {}
    for index, (promised_date, bucket) in enumerate(cases, start=1):
        expected[_seed_po(ds, seq=index, promised_date=promised_date)] = bucket

    result = _list(ds, date_from='2026-08-01', aging_edges=[7, 30, 90])

    assert result['aging_edges'] == [7, 30, 90]
    for row in result['rows']:
        assert row['aging_bucket'] == expected[row['schedule_id']]

    with pytest.raises(SupplierUninvoicedError) as invalid:
        _list(ds, aging_edges=[90, 30])
    assert invalid.value.code == ERR_AGING_EDGES_INVALID