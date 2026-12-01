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

from meta.core.analytical_engine import AnalyticalEngine
from meta.migrations.v417__supplier_uninvoiced_open_line_tenant_org import VIEW_DDL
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
#: 夹具单据的真实租户（v417 后分析视图的 tenant_id 不再等于 org_id）
TENANT_ID = 1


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
    _seed_po(ds, seq=1)
    _seed_po(ds, seq=2, promised_qty=5.0, unit_price=None)
    _seed_po(ds, seq=3, promised_date='2026-11-20')
    ds.execute('UPDATE purchase_orders SET currency_id = 2 WHERE id = ?', [7003])
    _seed_po(ds, seq=4, promised_date='2026-10-01')  # 区间外，两侧都应排除
    ds.commit()
    _seed_receipt(ds, qty_received=6.0)

    result = _list(ds, include_inactive=True)
    filters = _olap_filters(result)
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_matches_service_historical_as_of(tmp_path):
    """历史基准日：账龄 / 90+ 度量随 as_of 漂移且数值一致。"""
    ds = _make_analytics_env(tmp_path)
    _seed_po(ds, seq=1, promised_date='2026-11-10')
    _seed_po(ds, seq=2, promised_date='2026-11-20')

    result = _list(ds, as_of='2027-03-31')
    assert {row['aging_bucket'] for row in result['rows']} == {'90+'}
    filters = _olap_filters(result)
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_matches_service_bucket_and_keyword(tmp_path):
    """桶过滤与关键字检索下推后仍与 service 一致。"""
    ds = _make_analytics_env(tmp_path)
    _seed_po(ds, seq=1)
    _seed_po(ds, seq=2, promised_date='2026-11-25')
    _seed_receipt(ds, qty_received=6.0)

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
    _seed_po(ds, seq=1, promised_date='2026-11-01')  # as_of 2027-01-31 → 91 天
    _seed_po(ds, seq=2, promised_date='2026-11-30')  # 62 天 → 61-90

    result = _list(ds, as_of='2027-01-31', aging=['90+'])
    assert result['total'] == 1
    filters = _olap_filters(result, aging=['90+'])
    _assert_metrics_match(ds, result, filters)
    _assert_totals_match(ds, result, filters)


def test_olap_matches_service_active_basis_only(tmp_path):
    """include_inactive=False：basis=active_basis 下推后与 service 同口径。"""
    ds = _make_analytics_env(tmp_path)
    _seed_po(ds, seq=1)
    _seed_receipt(ds, qty_received=6.0)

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
    _seed_po(ds, seq=1)
    _seed_po(ds, seq=2, promised_date='2026-11-20')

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