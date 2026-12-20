# -*- coding: utf-8 -*-
"""供应商待开票台账域契约测试（P2）。

合并自:
  · test_supplier_uninvoiced_service.py（取数服务 / 三桶 / 参数校验）
  · test_supplier_uninvoiced_metrics.py（账龄 / 基准日 / KPI / OLAP 对账）
  · test_supplier_uninvoiced_actions.py（锚点 → 草稿采购发票动作）

口径:
  · 余量算术只验证「读视图」，不重算；
  · 桶语义集中断言 classify_bucket；账龄只断言 classify_aging / aging_bucket；
  · 可开票量只读视图（经 `_open_qty_for`），草稿不占可开票量（OQ-8）；
  · `metrics()` 吃分页前全量，按 (supplier_account_id, currency_code) 分组。
"""

import os

import pytest

# 台账夹具需要给临时 SQLite 回填日期 / 模式（与 test_supplier_uninvoiced_view.py 同口径）
os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.analytical_engine import AnalyticalEngine
from meta.migrations.v417__supplier_uninvoiced_open_line_tenant_org import VIEW_DDL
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
from meta.services.supplier_uninvoiced_service import (
    AGING_UNASSIGNED,
    BUCKET_INVOICED_UNRECEIVED,
    BUCKET_ORDERED_UNRECEIVED,
    BUCKET_UNINVOICED_RECEIPT,
    ERR_AGING_EDGES_INVALID,
    ERR_AGING_INVALID,
    ERR_AS_OF_INVALID,
    ERR_BUCKET_INVALID,
    ERR_DATE_INVALID,
    ERR_DATE_REQUIRED,
    ERR_ORG_REQUIRED,
    ERR_SUPPLIER_REQUIRED,
    ERR_VIEW_MISSING,
    SupplierUninvoicedError,
    SupplierUninvoicedService,
    classify_aging,
    classify_bucket,
)
from meta.services.vendor_invoice_match_service import VendorInvoiceMatchService
from meta.tests.factories._vendor_invoice_helpers import (
    CURRENCY_ID,
    DOC_TYPE_ID,
    ORG_ID,
    PO_ID,
    PO_LINE_ID,
    RECEIPT_ID,
    RECEIPT_LINE_ID,
    SCHEDULE_ID,
    SHIPMENT_LINE_ID,
    SUPPLIER_ACCOUNT_ID,
    SUPPLIER_PARTY_ID,
    insert_edge,
    insert_invoice,
    insert_line,
    make_env,
    seed_currency,
    seed_purchase_order,
    seed_receipt_line,
    seed_shipment_line,
    seed_tax_rate,
    seed_type_definitions,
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


# ------------------------------------------------- 账龄 / 基准日 / KPI（metrics）

AS_OF = '2026-11-30'
#: 夹具单据的真实租户（v417 后分析视图的 tenant_id 不再等于 org_id）
TENANT_ID = 1


def _set_date(ds, schedule_id, promised_date):
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? '
               'WHERE id = ?', [promised_date, schedule_id])
    ds.commit()


def _seed_aging_po(ds, *, seq=1, promised_date='2026-11-10', promised_qty=10.0,
                   unit_price=10.0):
    schedule_id = 7200 + seq
    seed_purchase_order(
        ds, promised_qty=promised_qty, unit_price=unit_price,
        po_id=7000 + seq, po_line_id=7100 + seq, schedule_id=schedule_id,
        order_no='PO-%04d' % seq)
    _set_date(ds, schedule_id, promised_date)
    return schedule_id


def _seed_aging_receipt(ds, *, qty_received=6.0, receipt_date='2026-11-05',
                        schedule_id=7201, order_line_id=7101):
    seed_receipt_line(ds, qty_received=qty_received, schedule_id=schedule_id,
                      order_line_id=order_line_id)
    ds.execute('UPDATE receipts SET receipt_date = ? WHERE id = ?',
               [receipt_date, RECEIPT_ID])
    ds.commit()


# ------------------------------------------------------------------ 基准日
def test_as_of_defaults_to_date_to(tmp_path):
    ds = _make_env(tmp_path)
    _seed_aging_po(ds)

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
    _seed_aging_po(ds)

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
        expected[_seed_aging_po(ds, seq=index, promised_date=promised_date)] = bucket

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
    _seed_aging_po(ds, seq=1, promised_date='2026-11-30')
    _seed_aging_po(ds, seq=2, promised_date='2026-08-31')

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
    _seed_aging_po(ds, seq=1)
    _seed_aging_po(ds, seq=2)
    _seed_aging_po(ds, seq=3)
    _seed_aging_po(ds, seq=4)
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
    _seed_aging_po(ds, seq=1, unit_price=10.0)
    _seed_aging_po(ds, seq=2, promised_qty=5.0, unit_price=None)
    _seed_aging_receipt(ds, qty_received=6.0)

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
    _seed_aging_po(ds, seq=1)
    _seed_aging_receipt(ds, qty_received=6.0)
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
        expected[_seed_aging_po(ds, seq=index, promised_date=promised_date)] = bucket

    result = _list(ds, date_from='2026-08-01', aging_edges=[7, 30, 90])

    assert result['aging_edges'] == [7, 30, 90]
    for row in result['rows']:
        assert row['aging_bucket'] == expected[row['schedule_id']]

    with pytest.raises(SupplierUninvoicedError) as invalid:
        _list(ds, aging_edges=[90, 30])
    assert invalid.value.code == ERR_AGING_EDGES_INVALID


# ---------------------------------------------------------- M3-T3 OLAP 对账
# 口径：KPI/合计切到分析 BO（v_supplier_uninvoiced_open_line）后，必须与
# service.list() 的 metrics/totals 逐项一致（差值 = 0），默认与历史 as_of 均覆盖。
ANALYTICS_OBJECT = 'supplier_uninvoiced_open_line'
KPI_MEASURES = [
    'line_count', 'open_qty', 'open_amount', 'amount_missing_count',
    'accrual_open_amount', 'draft_row_count',
    'aged_90_plus_count', 'aged_90_plus_amount',
]
TOTAL_MEASURES = ['line_count', 'open_qty', 'open_amount', 'amount_missing_count']


def _make_analytics_env(tmp_path, **kwargs):
    """在原夹具基础上补建分析口径视图（v417：org_id / tenant_id 分离）。"""
    ds = _make_env(tmp_path, **kwargs)
    ds.execute(VIEW_DDL)
    ds.commit()
    return ds


def _olap_rows(ds, dimensions, measures, filters, tenant_id=TENANT_ID):
    # 分析视图在租户域内（tenant_tables_generated），API 侧会把登录用户的真实
    # 租户下推为 ``f.tenant_id = ?``；组织由 filters['org_id'] 单独过滤。
    return AnalyticalEngine(ds).execute_olap_query(
        ANALYTICS_OBJECT, dimensions, measures, filters=filters,
        limit=5000, tenant_id=tenant_id, use_cache=False)


def _olap_filters(result, *, bucket=None, aging=None, keyword=None,
                  include_inactive=True):
    """把 service 入参翻译成 OLAP 过滤（与前端 analyticsFilters 同口径）。"""
    filters = {
        'org_id': ORG_ID,
        'supplier_account_id': SUPPLIER_ACCOUNT_ID,
        'ledger_date': {'gte': DATE_FROM, 'lte': DATE_TO},
        'as_of': result['as_of'],
    }
    if bucket:
        filters['bucket'] = {'in': list(bucket)}
    if aging:
        filters['aging_bucket'] = {'in': list(aging)}
    if keyword:
        filters['search'] = keyword
    if not include_inactive:
        bases = {item['active_basis'] for item in result['mode_summary']}
        assert len(bases) == 1, bases
        filters['basis'] = bases.pop()
    return filters


def _assert_metrics_match(ds, result, filters):
    rows = _olap_rows(ds, ['supplier_account_id', 'currency_code'],
                      KPI_MEASURES, filters)
    actual = {(row['supplier_account_id'], row['currency_code']): row
              for row in rows}
    expected = {(item['supplier_account_id'], item['currency_code']): item
                for item in result['metrics']}
    assert set(actual) == set(expected)
    for key, item in expected.items():
        row = actual[key]
        assert int(row['line_count'] or 0) == item['open_line_count']
        assert row['open_qty'] == pytest.approx(item['open_qty'], abs=1e-6)
        assert row['open_amount'] == pytest.approx(item['open_amount'], abs=1e-6)
        assert int(row['amount_missing_count'] or 0) == item['amount_missing_count']
        assert row['accrual_open_amount'] == pytest.approx(
            item['accrual_open_amount'], abs=1e-6)
        assert int(row['draft_row_count'] or 0) == item['draft_row_count']
        assert int(row['aged_90_plus_count'] or 0) == item['aged_90_plus_count']
        assert row['aged_90_plus_amount'] == pytest.approx(
            item['aged_90_plus_amount'], abs=1e-6)


def _assert_totals_match(ds, result, filters):
    rows = _olap_rows(ds, ['basis', 'bucket', 'currency_code'],
                      TOTAL_MEASURES, filters)
    actual = {(row['basis'], row['bucket'], row['currency_code']): row
              for row in rows}
    expected = {(item['basis'], item['bucket'], item['currency_code']): item
                for item in result['totals']}
    assert set(actual) == set(expected)
    for key, item in expected.items():
        row = actual[key]
        assert int(row['line_count'] or 0) == item['row_count']
        assert row['open_qty'] == pytest.approx(item['open_qty'], abs=1e-6)
        assert row['open_amount'] == pytest.approx(item['open_amount'], abs=1e-6)
        assert int(row['amount_missing_count'] or 0) == item['amount_missing_count']


def test_olap_matches_service_default_as_of(tmp_path):
    """默认基准日：多币种 + 缺价 + 区间外行 + 收货行。"""
    ds = _make_analytics_env(tmp_path)
    seed_currency(ds, currency_id=2, code='USD', name='美元')
    _seed_aging_po(ds, seq=1)
    _seed_aging_po(ds, seq=2, promised_qty=5.0, unit_price=None)
    _seed_aging_po(ds, seq=3, promised_date='2026-11-20')
    ds.execute('UPDATE purchase_orders SET currency_id = 2 WHERE id = ?', [7003])
    _seed_aging_po(ds, seq=4, promised_date='2026-10-01')  # 区间外，两侧都应排除
    ds.commit()
    _seed_aging_receipt(ds, qty_received=6.0)

    result = _list(ds, include_inactive=True)
    filters = _olap_filters(result)
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_matches_service_historical_as_of(tmp_path):
    """历史基准日：账龄 / 90+ 度量随 as_of 漂移且数值一致。"""
    ds = _make_analytics_env(tmp_path)
    _seed_aging_po(ds, seq=1, promised_date='2026-11-10')
    _seed_aging_po(ds, seq=2, promised_date='2026-11-20')

    result = _list(ds, as_of='2027-03-31')
    assert {row['aging_bucket'] for row in result['rows']} == {'90+'}
    filters = _olap_filters(result)
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_matches_service_bucket_and_keyword(tmp_path):
    """桶过滤与关键字检索下推后仍与 service 一致。"""
    ds = _make_analytics_env(tmp_path)
    _seed_aging_po(ds, seq=1)
    _seed_aging_po(ds, seq=2, promised_date='2026-11-25')
    _seed_aging_receipt(ds, qty_received=6.0)

    receipt_only = _list(ds, include_inactive=True,
                         bucket=[BUCKET_UNINVOICED_RECEIPT])
    assert {row['basis'] for row in receipt_only['rows']} == {'receipt'}
    filters = _olap_filters(receipt_only, bucket=[BUCKET_UNINVOICED_RECEIPT])
    _assert_metrics_match(ds, receipt_only, filters)
    _assert_totals_match(ds, receipt_only, filters)

    keyword = _list(ds, include_inactive=True, keyword='PO-0001')
    assert {row['source_doc_no'] for row in keyword['rows']} == {'PO-0001'}
    filters = _olap_filters(keyword, keyword='PO-0001')
    _assert_metrics_match(ds, keyword, filters)
    _assert_totals_match(ds, keyword, filters)


def test_olap_matches_service_aging_filter(tmp_path):
    """账龄过滤（90+）下推后 KPI/合计一致。"""
    ds = _make_analytics_env(tmp_path)
    _seed_aging_po(ds, seq=1, promised_date='2026-11-01')  # as_of 2027-01-31 → 91 天
    _seed_aging_po(ds, seq=2, promised_date='2026-11-30')  # 62 天 → 61-90

    result = _list(ds, as_of='2027-01-31', aging=['90+'])
    assert result['total'] == 1
    filters = _olap_filters(result, aging=['90+'])
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_matches_service_active_basis_only(tmp_path):
    """include_inactive=False：basis=active_basis 下推后与 service 同口径。"""
    ds = _make_analytics_env(tmp_path)
    _seed_aging_po(ds, seq=1)
    _seed_aging_receipt(ds, qty_received=6.0)

    result = _list(ds)  # 默认只保留激活口径
    assert {row['basis'] for row in result['rows']} == {'po'}
    assert result['mode_summary'][0]['active_basis'] == 'po'

    filters = _olap_filters(result, include_inactive=False)
    assert filters['basis'] == 'po'
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_scopes_by_real_tenant_not_org(tmp_path):
    """M4-T0：租户隔离走真实 tenant_id，org_id 只是维度过滤。

    回归「租户 = 组织」错位：把第二行迁到租户 2 / 组织 20 后，
    tenant=1 + org_id=10 只能看到第一行；tenant=2 + org_id=20 只看到第二行。
    """
    ds = _make_analytics_env(tmp_path)
    _seed_aging_po(ds, seq=1)
    _seed_aging_po(ds, seq=2, promised_date='2026-11-20')

    ds.execute('UPDATE purchase_orders SET org_id = 20 WHERE id = 7002')
    ds.execute('UPDATE purchase_order_schedules SET tenant_id = 2 WHERE id = 7202')
    ds.commit()

    dimensions = ['supplier_account_id', 'currency_code']
    base_filters = {
        'supplier_account_id': SUPPLIER_ACCOUNT_ID,
        'ledger_date': {'gte': DATE_FROM, 'lte': DATE_TO},
    }

    own = _olap_rows(ds, dimensions, TOTAL_MEASURES,
                     dict(base_filters, org_id=ORG_ID))
    assert own[0]['line_count'] == 1

    other = _olap_rows(ds, dimensions, TOTAL_MEASURES,
                       dict(base_filters, org_id=20), tenant_id=2)
    assert other[0]['line_count'] == 1

    # 租户 1 用组织 20 过滤时二者矛盾，必须为空（而不是静默返回组织 20 的数据）
    crossed = _olap_rows(ds, dimensions, TOTAL_MEASURES,
                         dict(base_filters, org_id=20))
    assert crossed == []


# ------------------------------------------------- 锚点 → 草稿发票动作（actions）

TAX_CODE_ID = 7701
INVOICE_NO = 'VI-TEST-0001'


def _make_action_env(tmp_path):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    seed_currency(ds)
    seed_type_definitions(ds)
    seed_tax_rate(ds, tax_code_id=TAX_CODE_ID, rate_percent=13.0)
    return ds


def _seed_action_po(ds, **kwargs):
    kwargs.setdefault('tax_code_id', TAX_CODE_ID)
    kwargs.setdefault('description', '测试物料A')
    seed_purchase_order(ds, **kwargs)
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? WHERE id = ?',
               ['2026-11-10', SCHEDULE_ID])
    ds.execute('UPDATE receipts SET receipt_date = ? WHERE id = ?',
               ['2026-11-05', 7301])
    ds.commit()


def _seed_action_receipt(ds, *, qty_received=6.0, **kwargs):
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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)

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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)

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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds, promised_qty=10.0)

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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)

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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
            qty=7.0)
    assert exc.value.code == ERR_QTY_EXCEEDED
    assert ds.query('SELECT COUNT(*) AS c FROM vendor_invoices')[0]['c'] == 0


def test_qty_invalid_is_rejected(tmp_path):
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=RECEIPT_LINE_ID,
            qty=0)
    assert exc.value.code == ERR_QTY_INVALID


def test_manual_price_override_sets_price_source_manual(tmp_path):
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)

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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds, unit_price=None)
    _seed_action_receipt(ds)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(
            source_object='receipt_line', source_line_id=RECEIPT_LINE_ID)
    assert exc.value.code == ERR_PRICE_REQUIRED


def test_shipment_anchor_generates_shipment_based_draft(tmp_path):
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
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
    ds = _make_action_env(tmp_path)

    with pytest.raises(SupplierUninvoicedInvoiceError) as exc:
        _generator(ds).generate(source_object='unknown_object', source_line_id=1)
    assert exc.value.code == ERR_ANCHOR_UNSUPPORTED


def test_unknown_anchor_is_not_invoiceable(tmp_path):
    ds = _make_action_env(tmp_path)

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
    ds = _make_action_env(tmp_path)
    _seed_action_po(ds)
    _seed_action_receipt(ds)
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
