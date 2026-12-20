# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件使用自建临时 SQLite 事实表夹具（无对应 Factory）
"""客户信用实时敞口（Exposure）契约测试。"""
from __future__ import annotations

from decimal import Decimal

import pytest

from meta.services.customer_credit.common import CustomerCreditError
from meta.services.customer_credit.exposure_service import (
    CustomerCreditExposureService,
)
from meta.tests.shared.customer_credit_env import (
    CID,
    SID,
    add_invoice,
    add_order,
    add_profile,
    add_rate,
    build_env,
)

pytestmark = pytest.mark.unit
AS_OF = '2026-12-19'


def _svc(tmp_path, limit=100000, **profile_overrides):
    ds = build_env(tmp_path)
    add_profile(ds, credit_limit=limit, **profile_overrides)
    return ds, CustomerCreditExposureService(ds)


def test_order_exposure_status_and_category_predicates(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 1, gross_amount=1000, status='submitted')
    add_order(ds, 2, gross_amount=500, status='draft')
    add_order(ds, 3, gross_amount=300, status='closed')
    add_order(ds, 4, gross_amount=200, status='cancelled')
    add_order(ds, 5, gross_amount=150, status='submitted', document_category='return')
    add_order(ds, 6, gross_amount=400, status='submitted', approval_status='rejected')
    add_order(ds, 7, gross_amount=250, status='confirmed', approval_status='approved')

    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['order_exposure_base'] == Decimal('1250.0000')
    assert r['invoice_exposure_base'] == Decimal('0.0000')
    assert r['total_exposure_base'] == Decimal('1250.0000')
    assert {o['doc_id'] for o in r['orders']} == {1, 7}
    assert r['profile_scope'] == 'SALES_ORG'


def test_order_fully_billed_by_shipment_linked_invoice(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 10, gross_amount=1000, status='submitted',
              lines=[{'id': 1001, 'gross_amount': 1000}])
    ds.execute(
        'INSERT INTO shipment_lines (id, delivery_id, order_line_id) VALUES (500, 50, 1001)')
    add_invoice(
        ds, 100, gross_amount=400, status='posted',
        lines=[{'gross_amount': 400, 'source_doc_type': 'shipment',
                'shipment_line_id': 500, 'source_line_id': 500}],
        schedules=[{'amount': 400, 'due_date': '2026-12-31'}])

    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['order_exposure_base'] == Decimal('600.0000')
    assert r['invoice_exposure_base'] == Decimal('400.0000')
    assert r['total_exposure_base'] == Decimal('1000.0000')


def test_manual_invoice_does_not_offset_order_and_warns(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 10, gross_amount=1000, status='submitted',
              lines=[{'id': 1001, 'gross_amount': 1000}])
    add_invoice(ds, 101, gross_amount=200, status='posted',
                lines=[{'gross_amount': 200, 'source_doc_type': 'manual'}],
                schedules=[{'amount': 200, 'due_date': '2026-12-31'}])

    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['order_exposure_base'] == Decimal('1000.0000')
    assert r['invoice_exposure_base'] == Decimal('200.0000')
    assert r['total_exposure_base'] == Decimal('1200.0000')
    codes = [w['code'] for w in r['warnings']]
    assert 'unexpected_manual_source' in codes


def test_credit_memo_debit_memo_and_sign_preservation(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 10, gross_amount=1000, status='submitted',
              lines=[{'id': 1001, 'gross_amount': 1000}])
    add_invoice(ds, 100, gross_amount=400, status='posted',
                lines=[{'gross_amount': 400, 'source_doc_type': 'shipment',
                        'source_line_id': 999}],  # 来源缺失 → 不冲订单
                schedules=[{'amount': 400, 'due_date': '2026-12-31'}])
    add_invoice(ds, 102, gross_amount=-100, document_category='credit_memo',
                direction=-1, status='posted',
                lines=[{'gross_amount': -100, 'source_doc_type': 'sales_order',
                        'source_doc_id': 10, 'source_line_id': 1001}],
                schedules=[{'amount': -100, 'due_date': '2026-11-01'}])
    add_invoice(ds, 103, gross_amount=50, document_category='debit_memo',
                direction=1, status='posted',
                lines=[{'gross_amount': 50, 'source_doc_type': 'manual'}],
                schedules=[{'amount': 50, 'due_date': '2026-11-01'}])

    r = svc.compute_exposure(CID, SID, AS_OF)
    # 贷项凭证不冲订单未开票敞口
    assert r['order_exposure_base'] == Decimal('1000.0000')
    # 发票侧：400 - 100 + 50 = 350
    assert r['invoice_exposure_base'] == Decimal('350.0000')
    assert r['total_exposure_base'] == Decimal('1350.0000')
    # 逾期仅正应收期次：借项 50，逾期 48 天；贷项负向期次不产生逾期
    assert r['overdue']['max_overdue_days'] == 48
    assert r['overdue']['overdue_amount_base'] == Decimal('50.0000')


def test_partial_closed_and_zero_schedules(tmp_path):
    ds, svc = _svc(tmp_path)
    add_invoice(ds, 100, gross_amount=100, status='posted',
                schedules=[
                    {'id': 1001, 'amount': 60, 'amount_applied': 20,
                     'status': 'partial', 'due_date': '2026-12-19'},
                    {'id': 1002, 'amount': 40, 'amount_applied': 40,
                     'status': 'closed', 'due_date': '2026-01-01'},
                ])
    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['invoice_exposure_base'] == Decimal('40.0000')
    # due_date == as_of_date 视为 0 天
    assert r['overdue']['max_overdue_days'] == 0


def test_reversal_pair_and_return_document(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 10, gross_amount=1000, status='submitted',
              lines=[{'id': 1001, 'gross_amount': 1000}])
    # 已红冲原票：不纳入订单冲减也不纳入发票敞口
    add_invoice(ds, 104, gross_amount=300, status='reversed',
                lines=[{'gross_amount': 300, 'source_doc_type': 'sales_order',
                        'source_doc_id': 10, 'source_line_id': 1001}],
                schedules=[{'amount': 300, 'due_date': '2026-12-31'}])
    # 红字发票：不单独计入敞口
    add_invoice(ds, 105, gross_amount=-300, direction=-1, status='posted',
                reversal_of_invoice_id=104,
                schedules=[{'amount': -300, 'due_date': '2026-12-31'}])
    # 退货单不计入订单敞口
    add_order(ds, 11, gross_amount=-200, status='confirmed',
              document_category='return')

    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['order_exposure_base'] == Decimal('1000.0000')
    assert r['invoice_exposure_base'] == Decimal('0.0000')
    assert r['total_exposure_base'] == Decimal('1000.0000')


def test_fallback_invoice_without_schedule_warns(tmp_path):
    ds, svc = _svc(tmp_path)
    add_invoice(ds, 100, gross_amount=120, status='posted', schedules=[])
    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['invoice_exposure_base'] == Decimal('120.0000')
    assert any(w['code'] == 'fallback_invoice_without_schedule'
               for w in r['warnings'])


def test_currency_conversion_direct_and_reverse(tmp_path):
    ds, svc = _svc(tmp_path)
    add_rate(ds, 2, 1, 7.0)  # USD -> CNY
    add_order(ds, 30, currency_id=2, gross_amount=100, status='submitted')
    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['total_exposure_base'] == Decimal('700.0000')
    rates = {(x['pair'], x['mode']): x['rate'] for x in r['rate_snapshots']}
    assert rates[('2->1', 'direct')] == 7.0


def test_currency_reverse_rate(tmp_path):
    ds = build_env(tmp_path)
    add_profile(ds, credit_currency_id=2, credit_limit=100000)  # 信用币种 USD
    add_rate(ds, 2, 1, 7.0)  # 仅 USD->CNY
    add_order(ds, 30, currency_id=1, gross_amount=700, status='submitted')
    r = CustomerCreditExposureService(ds).compute_exposure(CID, SID, AS_OF)
    assert r['total_exposure_base'] == Decimal('100.0000')
    rates = {(x['pair'], x['mode']): x['rate'] for x in r['rate_snapshots']}
    assert rates[('1->2', 'reverse')] == 0.1429


def test_missing_rate_fail_closed(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 30, currency_id=2, gross_amount=100, status='submitted')
    with pytest.raises(CustomerCreditError) as exc:
        svc.compute_exposure(CID, SID, AS_OF)
    assert exc.value.code == 'CREDIT_CURRENCY_RATE_MISSING'
    assert exc.value.data['missing_rates'][0]['pair'] == '2->1'

    partial = svc.compute_exposure(CID, SID, AS_OF, raise_on_missing_rate=False)
    assert partial['rate_missing'] is True


def test_projection_order_submit_and_invoice_post(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 20, gross_amount=1000, status='draft',
              lines=[{'id': 2001, 'gross_amount': 1000}])
    r = svc.compute_exposure(CID, SID, AS_OF)
    assert r['current_total_exposure_base'] == Decimal('0.0000')
    assert r['total_exposure_base'] == Decimal('0.0000')

    proj = svc.compute_exposure(
        CID, SID, AS_OF,
        overrides={'kind': 'order', 'order_id': 20, 'action': 'submit',
                   'doc_info': {'doc_type': 'sales_order', 'id': 20,
                                'currency_id': 1, 'gross_amount': 1000}})
    assert proj['current_total_exposure_base'] == Decimal('0.0000')
    assert proj['order_exposure_base'] == Decimal('1000.0000')
    assert proj['doc_amount_base'] == Decimal('1000.0000')

    # 已提交订单 + 待过账关联发票：动作投影后订单减少、发票增加，总额不双算
    ds2, svc2 = _svc(tmp_path / 'second')
    add_order(ds2, 21, gross_amount=1000, status='submitted',
              lines=[{'id': 2101, 'gross_amount': 1000}])
    add_invoice(ds2, 200, gross_amount=400, status='submitted',
                lines=[{'gross_amount': 400, 'source_doc_type': 'sales_order',
                        'source_doc_id': 21, 'source_line_id': 2101}],
                schedules=[{'amount': 400, 'due_date': '2026-12-31'}])
    before = svc2.compute_exposure(CID, SID, AS_OF)
    assert before['total_exposure_base'] == Decimal('1000.0000')
    assert before['invoice_exposure_base'] == Decimal('0.0000')

    after = svc2.compute_exposure(
        CID, SID, AS_OF,
        overrides={'kind': 'invoice', 'invoice_id': 200, 'action': 'post',
                   'doc_info': {'doc_type': 'customer_invoice', 'id': 200,
                                'currency_id': 1, 'gross_amount': 400}})
    assert after['current_total_exposure_base'] == Decimal('1000.0000')
    assert after['order_exposure_base'] == Decimal('600.0000')
    assert after['invoice_exposure_base'] == Decimal('400.0000')
    assert after['total_exposure_base'] == Decimal('1000.0000')


def test_result_is_order_independent(tmp_path):
    """同一事实集合，插入顺序不同结果一致。"""
    ds_a, svc_a = _svc(tmp_path / 'a')
    add_order(ds_a, 1, gross_amount=500, status='submitted')
    add_invoice(ds_a, 100, gross_amount=200, status='posted')
    ra = svc_a.compute_exposure(CID, SID, AS_OF)

    ds_b, svc_b = _svc(tmp_path / 'b')
    add_invoice(ds_b, 100, gross_amount=200, status='posted')
    add_order(ds_b, 1, gross_amount=500, status='submitted')
    rb = svc_b.compute_exposure(CID, SID, AS_OF)

    assert ra['total_exposure_base'] == rb['total_exposure_base'] == Decimal('700.0000')
    assert ra['orders'] == rb['orders']
    assert ra['invoices'] == rb['invoices']


def test_global_profile_fallback_when_no_sales_org_profile(tmp_path):
    ds = build_env(tmp_path)
    add_profile(ds, sales_org_id=None, credit_limit=5000, credit_currency_id=1)
    add_order(ds, 1, gross_amount=800, status='submitted')
    r = CustomerCreditExposureService(ds).compute_exposure(CID, SID, AS_OF)
    assert r['profile_scope'] == 'GLOBAL'
    assert r['effective_limit_base'] == Decimal('5000.0000')
    assert r['total_exposure_base'] == Decimal('800.0000')


def test_explain_exposure_returns_itemized_details(tmp_path):
    ds, svc = _svc(tmp_path)
    add_order(ds, 1, gross_amount=1000, status='submitted')
    add_invoice(ds, 100, gross_amount=200, status='posted',
                schedules=[{'amount': 200, 'due_date': '2026-12-31'}])

    exp = svc.explain_exposure(CID, SID, AS_OF)
    assert exp['total_exposure_base'] == Decimal('1200.0000')
    assert exp['order_exposure_base'] == Decimal('1000.0000')
    assert exp['invoice_exposure_base'] == Decimal('200.0000')
    assert exp['orders'][0]['doc_id'] == 1
    assert exp['invoices'][0]['doc_id'] == 100
    assert exp['invoices'][0]['remaining_amount'] == '200.0000'
    assert set(exp) >= {
        'orders', 'invoices', 'overdue', 'available_credit_base',
        'warnings', 'rate_snapshots', 'projected',
    }


def test_diagnostics_reports_settings_and_profile_resolution(tmp_path):
    from meta.services.customer_credit.settings import build_diagnostics

    ds = build_env(tmp_path)
    add_profile(ds, sales_org_id=SID, credit_limit=1000)
    add_profile(ds, sales_org_id=None, credit_limit=2000)

    diag = build_diagnostics(ds, CID, SID)
    assert diag['mode'] == 'shadow'
    assert diag['enforcement_mode'] == 'shadow'
    assert diag['no_profile_policy'] == 'allow'
    assert diag['rate_type'] == 'spot'
    assert diag['business_timezone'] == 'Asia/Shanghai'
    res = diag['profile_resolution']
    assert res['source'] == 'SALES_ORG'
    assert res['scope'] == 'SALES_ORG'
    assert res['profile_id'] is not None
    assert res['customer_account_id'] == CID
    assert res['sales_org_id'] == SID

    global_diag = build_diagnostics(ds, CID, 999)
    assert global_diag['profile_resolution']['source'] == 'GLOBAL'
    assert global_diag['profile_resolution']['scope'] == 'GLOBAL'

    none_diag = build_diagnostics(ds, 9999, SID)
    assert none_diag['profile_resolution']['source'] == 'NONE'
    assert none_diag['profile_resolution']['profile_id'] is None


def test_coverage_report_distribution_filter_and_decision_stats(tmp_path):
    from meta.services.customer_credit.check_service import CustomerCreditCheckService

    ds, svc = _svc(tmp_path, limit=100)
    # 其他客户的红字发票不得因 OR 优先级漏进本客户报表
    add_invoice(ds, 200, customer_account_id=CID + 500, gross_amount=-50,
                reversal_of_invoice_id=199, schedules=[])
    add_invoice(ds, 100, gross_amount=100, status='posted',
                schedules=[{'amount': 100, 'due_date': '2026-12-31'}])
    other_cid = CID + 1
    add_profile(ds, customer_account_id=other_cid, credit_limit=1000)
    add_order(ds, 1, gross_amount=200, status='submitted')
    add_order(ds, 2, customer_account_id=other_cid, gross_amount=50,
              status='submitted')
    checker = CustomerCreditCheckService(ds)
    checker.simulate('sales_order', 1, 'submit', as_of_date=AS_OF)
    checker.simulate('sales_order', 2, 'submit', as_of_date=AS_OF)

    report = svc.coverage_report(CID, SID, AS_OF)
    assert report['warnings'] == []
    dist = {(x['document_category'], x['status']): x['count']
            for x in report['invoice_distribution']}
    assert dist == {('invoice', 'posted'): 1}
    stats = report['check_log_decisions']
    assert stats['total'] == 1
    assert stats['by_decision'] == {'block': 1}
    assert stats['by_reason'] == {'CREDIT_LIMIT_EXCEEDED': 1}

    all_report = svc.coverage_report(None, SID, AS_OF)
    all_stats = all_report['check_log_decisions']
    assert all_stats['total'] == 2
    assert all_stats['by_decision'] == {'block': 1, 'pass': 1}


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
