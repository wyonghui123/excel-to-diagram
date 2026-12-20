# -*- coding: utf-8 -*-
"""供应商待开票台账 API 测试（权限 / 参数 / 响应契约）。"""

import os

import pytest

from meta.api import supplier_uninvoiced_api as api_module
from meta.tests.factories._vendor_invoice_helpers import (
    ORG_ID,
    SCHEDULE_ID,
    SUPPLIER_ACCOUNT_ID,
    make_env,
    seed_purchase_order,
    seed_vendor_account,
)

# 夹具需回填计划日期（临时 SQLite，与 test_supplier_uninvoiced_view.py 同口径）
os.environ.setdefault('ALLOW_RAW_SQL', '1')

pytestmark = pytest.mark.integration

LIST_URL = '/api/supplier_uninvoiced/list'
EXPORT_URL = '/api/supplier_uninvoiced/export'
DRIFT_URL = '/api/supplier_uninvoiced/mode-drift'
COMMON_ARGS = ('?org_id={0}&supplier_account_id={1}'
               '&date_from=2026-11-01&date_to=2026-11-30').format(
                   ORG_ID, SUPPLIER_ACCOUNT_ID)


@pytest.fixture
def ledger_ds(tmp_path):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    seed_purchase_order(ds, promised_qty=10.0, unit_price=10.0)
    ds.execute('UPDATE purchase_order_schedules SET promised_date = ? '
               'WHERE id = ?', ['2026-11-10', SCHEDULE_ID])
    ds.commit()
    api_module.init_service(ds)
    yield ds
    api_module._service = None


def test_list_requires_permission(api_client, regular_user_headers, ledger_ds):
    resp = api_client.get(LIST_URL + COMMON_ARGS,
                          headers=regular_user_headers)
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'forbidden'


def test_list_returns_items_totals_and_mode_summary(api_client, admin_headers,
                                                   ledger_ds):
    resp = api_client.get(LIST_URL + COMMON_ARGS, headers=admin_headers)

    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    data = body['data']
    assert data['total'] == 1
    assert data['page'] == 1
    assert data['page_size'] == 50
    row = data['items'][0]
    assert row['basis'] == 'po'
    assert row['bucket'] == 'ordered_unreceived'
    assert row['open_qty'] == pytest.approx(10.0)
    assert row['is_active_basis'] is True
    assert data['totals'][0]['bucket'] == 'ordered_unreceived'
    assert data['mode_summary'][0]['match_mode'] == 'po_based'


def test_list_rejects_unknown_bucket(api_client, admin_headers, ledger_ds):
    resp = api_client.get(LIST_URL + COMMON_ARGS + '&bucket=not_a_bucket',
                          headers=admin_headers)

    assert resp.status_code == 400
    assert resp.get_json()['error_code'] == 'SUPPLIER_UNINVOICED_BUCKET_INVALID'


def test_list_requires_supplier(api_client, admin_headers, ledger_ds):
    resp = api_client.get(
        '/api/supplier_uninvoiced/list?org_id={0}'
        '&date_from=2026-11-01&date_to=2026-11-30'.format(ORG_ID),
        headers=admin_headers)

    assert resp.status_code == 400
    assert resp.get_json()['error_code'] == 'SUPPLIER_UNINVOICED_SUPPLIER_REQUIRED'


def test_mode_drift_returns_rows_key(api_client, admin_headers, ledger_ds):
    resp = api_client.get(DRIFT_URL + COMMON_ARGS, headers=admin_headers)

    assert resp.status_code == 200
    assert resp.get_json()['data'] == {'rows': []}


def test_export_requires_permission(api_client, regular_user_headers,
                                    ledger_ds):
    resp = api_client.get(EXPORT_URL + COMMON_ARGS,
                          headers=regular_user_headers)

    assert resp.status_code == 403


def test_export_returns_bom_csv_with_header_and_rows(api_client, admin_headers,
                                                     ledger_ds):
    resp = api_client.get(EXPORT_URL + COMMON_ARGS, headers=admin_headers)

    assert resp.status_code == 200
    assert resp.mimetype == 'text/csv'
    assert 'attachment; filename=' in resp.headers['Content-Disposition']
    text = resp.get_data(as_text=True)
    assert text.startswith('\ufeff')
    lines = [line for line in text.lstrip('\ufeff').splitlines() if line]
    assert lines[0].startswith('桶,来源类型,来源单据')
    # 夹具：10 件未收货订单 ⇒ 表头 + 1 行数据
    assert len(lines) == 2
    assert '采购订单行' in lines[1]
    assert '是' in lines[1]  # 可计提


def test_export_rejects_unknown_bucket(api_client, admin_headers, ledger_ds):
    resp = api_client.get(EXPORT_URL + COMMON_ARGS + '&bucket=not_a_bucket',
                          headers=admin_headers)

    assert resp.status_code == 400
    assert resp.get_json()['error_code'] == 'SUPPLIER_UNINVOICED_BUCKET_INVALID'


def test_list_returns_as_of_metrics_and_dicts(api_client, admin_headers,
                                              ledger_ds):
    resp = api_client.get(LIST_URL + COMMON_ARGS, headers=admin_headers)

    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['as_of'] == '2026-11-30'
    assert isinstance(data['generated_at'], str)
    assert data['items'][0]['aging_bucket'] == '0-30'
    assert data['metrics'] == [{
        'supplier_account_id': SUPPLIER_ACCOUNT_ID,
        'currency_code': 'CNY',
        'open_line_count': 1,
        'open_qty': pytest.approx(10.0),
        'open_amount': pytest.approx(100.0),
        'amount_missing_count': 0,
        'accrual_open_amount': 0.0,
        'draft_row_count': 0,
        'aged_90_plus_count': 0,
        'aged_90_plus_amount': 0.0,
    }]
    assert data['dicts']['bucket']['ordered_unreceived']
    assert set(data['dicts']['aging']) == {
        '0-30', '31-60', '61-90', '90+', 'UNASSIGNED'}


def test_list_rejects_invalid_as_of_and_aging_edges(api_client, admin_headers,
                                                    ledger_ds):
    early = api_client.get(LIST_URL + COMMON_ARGS + '&as_of=2026-11-15',
                           headers=admin_headers)
    assert early.status_code == 400
    assert early.get_json()['error_code'] == 'SUPPLIER_UNINVOICED_AS_OF_INVALID'

    edges = api_client.get(LIST_URL + COMMON_ARGS + '&aging_edges=90,30',
                           headers=admin_headers)
    assert edges.status_code == 400
    assert edges.get_json()['error_code'] == \
        'SUPPLIER_UNINVOICED_AGING_EDGES_INVALID'

    text = api_client.get(LIST_URL + COMMON_ARGS + '&aging_edges=abc',
                          headers=admin_headers)
    assert text.status_code == 400
    assert text.get_json()['error_code'] == \
        'SUPPLIER_UNINVOICED_AGING_EDGES_INVALID'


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
