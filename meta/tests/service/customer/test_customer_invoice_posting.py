# -*- coding: utf-8 -*-
"""销售发票服务测试（合并 test_customer_invoice_service.py + test_customer_invoice_service_confirmation.py）
—— 建单 / 提交 / 过账 / 红冲 / 派生回写 / 服务确认开票。

依据:
  docs/specs/s8-customer-invoice-wave-a/spec.md §8.1（服务 14 条）
  docs/specs/sales-invoice-pricing-spec-2026-11-10.md §11.3.3 缺口①（服务确认开票）
夹具: meta/tests/factories/_customer_invoice_helpers.py（内存库，raw SQL 在工厂内）
"""
from decimal import Decimal

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

from meta.core.feature_flags import set_flag
from meta.services.customer_invoice_service import (
    CREDIT_DOC_FLOW_RULE_ID,
    PLAN_DOC_FLOW_RULE_ID,
    RETURN_DOC_FLOW_RULE_ID,
    SERVICE_DOC_FLOW_RULE_ID,
    SOURCE_RETURN_SHIPMENT,
    CustomerInvoiceError,
    CustomerInvoiceService,
)
from meta.tests.factories._customer_invoice_helpers import (
    BILLING_SCHEDULE_ID,
    CURRENCY_ID,
    CUSTOMER_ID,
    INVOICE_DATE,
    ORDER_ID,
    ORDER_LINE_DELIVERY,
    ORDER_LINE_NONE,
    ORDER_LINE_PLAN,
    ORG_ID,
    RETURN_ORDER_LINE_ID,
    RETURN_SHIPMENT_ID,
    RETURN_SHIP_LINE_ID,
    SHIPMENT_ID,
    SHIP_LINE_ID,
    add_allocation,
    build_conn,
    enable_allocation_table,
    fetch_one,
    get_header,
    get_lines,
    get_schedules,
    delete_schedule,
    make_billing_plan,
    make_billing_schedule,
    make_ds,
    make_order,
    make_order_line,
    make_return_shipment,
    set_header_amounts,
    set_order_line_billed,
    set_order_line_item,
    set_order_status,
    set_schedule_billed,
    set_schedule_fields,
    set_shipment_line_billed,
    set_shipment_status,
    shipment_billed,
    type_id,
)

BASE_HEADER = {
    'invoice_date': INVOICE_DATE,
    'customer_account_id': CUSTOMER_ID,
    'currency_id': CURRENCY_ID,
    'org_id': ORG_ID,
}


def _service(conn):
    return CustomerInvoiceService(make_ds(conn))


def _from_shipment(conn, **overrides):
    payload = dict(BASE_HEADER, shipment_id=SHIPMENT_ID)
    payload.update(overrides)
    return _service(conn).create_from_shipment(payload)


def _expect(error, rule):
    assert isinstance(error.value, CustomerInvoiceError)
    assert error.value.rule == rule
    return error.value


def _from_schedule(conn, **overrides):
    payload = dict(BASE_HEADER, schedule_ids=[BILLING_SCHEDULE_ID])
    payload.update(overrides)
    return _service(conn).create_from_schedule(payload)


def _posted_plan_invoice(conn, **overrides):
    service = _service(conn)
    created = _from_schedule(conn, **overrides)
    service.submit(created['id'])
    service.post(created['id'], posting_date=INVOICE_DATE)
    return service, created

def test_submit_rejects_exhausted_source_after_other_invoice_posted():
    conn = build_conn()
    service = _service(conn)
    first = _from_shipment(
        conn, lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 40}])
    second = _from_shipment(
        conn, lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 10}])

    service.submit(first['id'])
    service.post(first['id'])
    with pytest.raises(CustomerInvoiceError) as error:
        service.submit(second['id'])
    _expect(error, 'INVOICE_QTY_EXCEEDED')


def test_post_writes_progress_schedules_and_order_billing():
    conn = build_conn()
    service = _service(conn)
    result = _from_shipment(conn)
    service.submit(result['id'])

    posted = service.post(result['id'], posting_date=INVOICE_DATE)

    assert posted['status'] == 'posted'
    header = get_header(conn, result['id'])
    assert header['status'] == 'posted'
    assert header['posting_date'] == INVOICE_DATE
    shipment_billed = conn.execute(
        'SELECT billed_qty FROM shipment_lines WHERE id = ?',
        [SHIP_LINE_ID]).fetchone()[0]
    assert Decimal(str(shipment_billed)) == Decimal('40')
    order_line = conn.execute(
        'SELECT billed_qty FROM sales_order_lines WHERE id = ?',
        [ORDER_LINE_DELIVERY]).fetchone()
    assert Decimal(str(order_line[0])) == Decimal('50')
    order = conn.execute(
        'SELECT billing_status FROM sales_orders WHERE id = ?',
        [ORDER_ID]).fetchone()
    assert order[0] == 'partial'
    schedules = get_schedules(conn, result['id'])
    assert len(schedules) == 2
    assert Decimal(str(schedules[0]['amount'])) == Decimal('169.5')
    assert Decimal(str(schedules[1]['amount'])) == Decimal('395.5')


def test_post_rejects_second_time():
    conn = build_conn()
    service = _service(conn)
    result = _from_shipment(conn)
    service.submit(result['id'])
    service.post(result['id'])

    with pytest.raises(CustomerInvoiceError) as error:
        service.post(result['id'])
    _expect(error, 'INVOICE_STATE_INVALID')


def test_post_rejects_posting_date_before_invoice_date():
    conn = build_conn()
    service = _service(conn)
    result = _from_shipment(conn)
    service.submit(result['id'])

    with pytest.raises(CustomerInvoiceError) as error:
        service.post(result['id'], posting_date='2026-11-01')
    _expect(error, 'INVOICE_POSTING_DATE_INVALID')


def test_post_defaults_posting_date_to_invoice_date():
    """D19：发票日期与过账日期分离，未传过账日期时取发票日期。"""
    conn = build_conn()
    service = _service(conn)
    result = _from_shipment(conn)
    service.submit(result['id'])

    posted = service.post(result['id'])

    assert posted['posting_date'] == INVOICE_DATE
    assert get_header(conn, result['id'])['posting_date'] == INVOICE_DATE


def test_over_order_amount_does_not_block_posting():
    """D28：不建冻结码，开票金额超过订单行金额也不阻断过账。"""
    conn = build_conn()
    service = _service(conn)
    result = service.create_manual(dict(
        BASE_HEADER,
        lines=[{'order_line_id': ORDER_LINE_DELIVERY, 'qty': 10,
                'unit_price': 200, 'price_change_reason': '溢价开票'}]))
    service.submit(result['id'])

    posted = service.post(result['id'])

    assert posted['status'] == 'posted'
    assert posted['amounts']['gross_amount'] == 2260.0
    assert get_header(conn, result['id'])['status'] == 'posted'


def test_post_rejects_tampered_header_totals():
    conn = build_conn()
    service = _service(conn)
    result = _from_shipment(conn)
    set_header_amounts(conn, result['id'], gross=999.0)
    service.submit(result['id'])

    with pytest.raises(CustomerInvoiceError) as error:
        service.post(result['id'])
    _expect(error, 'INVOICE_AMOUNT_MISMATCH')


def test_recompute_order_billing_full_when_all_lines_billed():
    conn = build_conn()
    for line_id, qty in ((11, 100), (12, 50), (13, 5)):
        set_order_line_billed(conn, line_id, qty)
    # Wave B：plan 行的完成度由其 billing 期次聚合决定
    set_schedule_billed(conn, 1000)

    result = _service(conn).recompute_order_billing(ORDER_ID)

    assert result['billing_status'] == 'full'
    order = conn.execute(
        'SELECT billing_status, billing_derived_at FROM sales_orders '
        'WHERE id = ?', [ORDER_ID]).fetchone()
    assert order[0] == 'full'
    assert order[1]


def test_cancel_draft_then_transitions_rejected():
    conn = build_conn()
    service = _service(conn)
    result = _from_shipment(conn)

    service.cancel(result['id'])
    assert get_header(conn, result['id'])['status'] == 'cancelled'
    with pytest.raises(CustomerInvoiceError) as error:
        service.submit(result['id'])
    _expect(error, 'INVOICE_STATE_INVALID')


# ---------------------------------------------------------------- 红冲

def _posted_invoice(conn):
    service = _service(conn)
    result = _from_shipment(
        conn, lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 40}])
    service.submit(result['id'])
    service.post(result['id'])
    return service, result


def test_reverse_creates_red_invoice_and_rolls_back_progress():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    reversed_result = service.reverse(original['id'], '客户退货',
                                     invoice_date=INVOICE_DATE)

    assert reversed_result['red_invoice_no'] == 'SRV-202611-00001'
    assert reversed_result['status'] == 'reversed'
    assert get_header(conn, original['id'])['status'] == 'reversed'
    red = get_header(conn, reversed_result['red_invoice_id'])
    assert red['status'] == 'posted'
    assert red['document_category'] == 'invoice'
    assert red['direction'] == -1
    assert get_header(conn, original['id'])['document_category'] == 'invoice'
    assert red['reversal_of_invoice_id'] == original['id']
    assert Decimal(str(red['gross_amount'])) == Decimal('-452')
    red_lines = get_lines(conn, red['id'])
    assert Decimal(str(red_lines[0]['qty'])) == Decimal('-40')
    assert red_lines[0]['original_invoice_line_id']
    assert Decimal(str(conn.execute(
        'SELECT billed_qty FROM shipment_lines WHERE id = ?',
        [SHIP_LINE_ID]).fetchone()[0])) == Decimal('0')
    assert Decimal(str(conn.execute(
        'SELECT billed_qty FROM sales_order_lines WHERE id = ?',
        [ORDER_LINE_DELIVERY]).fetchone()[0])) == Decimal('0')
    assert conn.execute(
        'SELECT billing_status FROM sales_orders WHERE id = ?',
        [ORDER_ID]).fetchone()[0] == 'none'
    cancelled = get_schedules(conn, original['id'])
    assert [row['status'] for row in cancelled] == ['cancelled', 'cancelled']
    assert get_schedules(conn, red['id']) == []


def test_reverse_rejects_second_red_invoice():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    service.reverse(original['id'], '第一次红冲')

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(original['id'], '重复红冲')
    _expect(error, 'INVOICE_REVERSE_EXISTS')


def test_reverse_requires_reason():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(original['id'], '  ')
    _expect(error, 'INVOICE_REVERSE_INVALID')


def test_reverse_blocked_by_active_allocation():
    """R-INV-23：存在 active 核销时禁止红冲。"""
    conn = build_conn()
    service, original = _posted_invoice(conn)
    enable_allocation_table(conn)
    add_allocation(conn, original['id'], 452)

    with pytest.raises(CustomerInvoiceError) as error:
        service.reverse(original['id'], '有核销不能红冲')
    _expect(error, 'INVOICE_ALLOCATION_EXISTS')


def test_reverse_allows_cancelled_allocation():
    """R-INV-23：核销已取消（status != active）不阻断红冲。"""
    conn = build_conn()
    service, original = _posted_invoice(conn)
    enable_allocation_table(conn)
    add_allocation(conn, original['id'], 452, status='cancelled')

    result = service.reverse(original['id'], '核销已取消')
    assert result['status'] == 'reversed'
    assert get_header(conn, original['id'])['status'] == 'reversed'


# ---------------------------------------------------------------- 独立贷项（B5）

def test_create_credit_from_invoice_copies_negative_lines():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    credit = service.create_credit_from_invoice(
        {'source_invoice_id': original['id'], 'reason': '价格调整',
         'invoice_date': INVOICE_DATE})

    assert credit['invoice_no'] == 'SCR-202611-00001'
    assert credit['status'] == 'draft'
    header = get_header(conn, credit['id'])
    assert header['document_category'] == 'credit_memo'
    assert header['reversal_of_invoice_id'] == original['id']
    assert header['reversal_reason'] == '价格调整'
    assert Decimal(str(header['gross_amount'])) == Decimal('-452')
    assert get_header(conn, original['id'])['status'] == 'posted'

    credit_line = get_lines(conn, credit['id'])[0]
    assert Decimal(str(credit_line['qty'])) == Decimal('-40')
    assert credit_line['original_invoice_line_id'] == get_lines(
        conn, original['id'])[0]['id']
    # 贷项草稿不回写原单进度
    assert Decimal(str(shipment_billed(conn))) == Decimal('40')


def test_create_credit_requires_posted_source():
    conn = build_conn()
    draft = _from_shipment(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        _service(conn).create_credit_from_invoice(
            {'source_invoice_id': draft['id']})
    _expect(error, 'INVOICE_STATE_INVALID')


def test_create_credit_rejects_second_credit():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    first = service.create_credit_from_invoice(
        {'source_invoice_id': original['id']})
    service.submit(first['id'])
    service.post(first['id'])

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_invoice(
            {'source_invoice_id': original['id']})
    _expect(error, 'INVOICE_CREDIT_EXCEEDED')


def test_create_credit_date_before_posting_rejected():
    conn = build_conn()
    service, original = _posted_invoice(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_invoice(
            {'source_invoice_id': original['id'],
             'invoice_date': '2026-11-08'})
    _expect(error, 'INVOICE_POSTING_DATE_INVALID')


def test_create_credit_selected_lines_only():
    conn = build_conn()
    service = _service(conn)
    created = _from_shipment(conn)
    service.submit(created['id'])
    service.post(created['id'])
    second_line_id = get_lines(conn, created['id'])[1]['id']

    credit = service.create_credit_from_invoice(
        {'source_invoice_id': created['id'], 'line_ids': [second_line_id]})

    credit_lines = get_lines(conn, credit['id'])
    assert len(credit_lines) == 1
    assert credit_lines[0]['original_invoice_line_id'] == second_line_id
    assert Decimal(str(credit_lines[0]['qty'])) == Decimal('-10')


def test_credit_post_rolls_back_billed_progress():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    credit = service.create_credit_from_invoice(
        {'source_invoice_id': original['id']})

    service.submit(credit['id'])
    service.post(credit['id'])

    assert get_header(conn, credit['id'])['status'] == 'posted'
    assert Decimal(str(shipment_billed(conn))) == Decimal('0')
    assert conn.execute(
        'SELECT billed_qty FROM sales_order_lines WHERE id = ?',
        [ORDER_LINE_DELIVERY]).fetchone()[0] == 0


# ---------------------------------------------------------------- C4 部分贷项 / on-account

def _credit(service, invoice_id, **overrides):
    payload = {'source_invoice_id': invoice_id}
    payload.update(overrides)
    return service.create_credit_from_invoice(payload)


def test_credit_partial_qty():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']

    credit = _credit(service, original['id'],
                     lines=[{'invoice_line_id': line_id, 'qty': 15}])

    line = get_lines(conn, credit['id'])[0]
    assert Decimal(str(line['qty'])) == Decimal('-15')
    assert Decimal(str(line['net_amount'])) == Decimal('-150')
    assert Decimal(str(line['tax_amount'])) == Decimal('-19.5')
    assert Decimal(str(line['gross_amount'])) == Decimal('-169.5')
    assert Decimal(str(get_header(conn, credit['id'])['gross_amount'])) \
        == Decimal('-169.5')


def test_credit_partial_amount():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']

    credit = _credit(service, original['id'],
                     lines=[{'invoice_line_id': line_id, 'amount': 120}])

    line = get_lines(conn, credit['id'])[0]
    assert Decimal(str(line['qty'])) == Decimal('-12')
    assert Decimal(str(line['net_amount'])) == Decimal('-120')
    assert Decimal(str(line['tax_amount'])) == Decimal('-15.6')
    assert Decimal(str(line['unit_price'])) == Decimal('10')


def test_credit_twice_within_limit():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']
    first = _credit(service, original['id'],
                    lines=[{'invoice_line_id': line_id, 'qty': 10}])
    service.submit(first['id'])
    service.post(first['id'])

    second = _credit(service, original['id'],
                     lines=[{'invoice_line_id': line_id, 'qty': 20}])

    line = get_lines(conn, second['id'])[0]
    assert Decimal(str(line['qty'])) == Decimal('-20')
    assert Decimal(str(line['net_amount'])) == Decimal('-200')
    # 已过账贷项累计 10，原行剩余 30
    assert Decimal(str(shipment_billed(conn))) == Decimal('30')


def test_credit_exceeds_limit_rejected():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']
    first = _credit(service, original['id'],
                    lines=[{'invoice_line_id': line_id, 'qty': 30}])
    service.submit(first['id'])
    service.post(first['id'])

    with pytest.raises(CustomerInvoiceError) as error:
        _credit(service, original['id'],
                lines=[{'invoice_line_id': line_id, 'qty': 11}])
    _expect(error, 'INVOICE_CREDIT_EXCEEDED')


def test_credit_qty_and_amount_both_rejected():
    conn = build_conn()
    service, original = _posted_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']

    with pytest.raises(CustomerInvoiceError) as error:
        _credit(service, original['id'],
                lines=[{'invoice_line_id': line_id, 'qty': 1,
                        'amount': 10}])
    _expect(error, 'INVOICE_CREDIT_AMOUNT_INVALID')


def test_credit_plan_line_percent_conversion():
    conn = build_conn()
    service, original = _posted_plan_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']

    credit = _credit(service, original['id'],
                     lines=[{'invoice_line_id': line_id, 'amount': 300}])

    line = get_lines(conn, credit['id'])[0]
    assert Decimal(str(line['qty'])) == Decimal('-0.3')
    assert Decimal(str(line['net_amount'])) == Decimal('-300')
    # R-INV-24：100% × 300 / 1000 = 30%
    assert Decimal(str(line['billing_percent'])) == Decimal('30')
    assert Decimal(str(line['billing_base_amount'])) == Decimal('300')


def test_credit_on_account_ok():
    conn = build_conn()
    service = _service(conn)

    credit = service.create_credit_on_account(dict(
        BASE_HEADER, reason='年度折让',
        lines=[{'description': '年度返利', 'uom_id': 21, 'tax_code_id': 31,
                'qty': 1, 'unit_price': -100, 'tax_rate_percent': 6}]))

    header = get_header(conn, credit['id'])
    assert header['document_category'] == 'credit_memo'
    assert header['reversal_of_invoice_id'] is None
    assert header['reversal_reason'] == '年度折让'
    assert Decimal(str(header['gross_amount'])) == Decimal('-106')

    line = get_lines(conn, credit['id'])[0]
    assert line['source_doc_type'] == 'manual'
    for key in ('shipment_line_id', 'schedule_id', 'order_line_id',
                'original_invoice_line_id', 'source_line_id',
                'source_doc_id'):
        assert line[key] is None
    assert Decimal(str(line['net_amount'])) == Decimal('-100')
    assert Decimal(str(line['tax_amount'])) == Decimal('-6')
    assert Decimal(str(line['gross_amount'])) == Decimal('-106')


def test_credit_on_account_positive_rejected():
    conn = build_conn()
    service = _service(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_on_account(dict(
            BASE_HEADER,
            lines=[{'description': '错误方向', 'uom_id': 21, 'tax_code_id': 31,
                    'qty': 1, 'unit_price': 100}]))
    _expect(error, 'INVOICE_ON_ACCOUNT_LINE_INVALID')


def test_credit_on_account_missing_customer_rejected():
    conn = build_conn()
    service = _service(conn)
    payload = dict(BASE_HEADER)
    payload.pop('customer_account_id')
    payload['lines'] = [{'description': '返利', 'uom_id': 21, 'tax_code_id': 31,
                         'qty': 1, 'unit_price': -10}]

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_on_account(payload)
    _expect(error, 'INVOICE_SOURCE_INVALID')


def test_is_red_uses_direction():
    service = _service(build_conn())

    assert service._is_red({'direction': -1}) is True
    assert service._is_red({'direction': 1}) is False
    assert service._is_red({'direction': None}) is False
    # 仅方向驱动：类别 / 反转指针不再影响判定（AC-3.2）
    assert service._is_red({'direction': 1,
                            'document_category': 'credit_memo'}) is False
    assert service._is_red({'direction': 1,
                            'reversal_of_invoice_id': 9}) is False


def test_credit_amount_epsilon_boundary():
    """C5：金额容差 EPSILON=0.0001 元；超出 0.0002 拒绝，恰好 0.0001 放行。"""
    conn = build_conn()
    service, original = _posted_invoice(conn)
    line_id = get_lines(conn, original['id'])[0]['id']

    with pytest.raises(CustomerInvoiceError) as error:
        _credit(service, original['id'],
                lines=[{'invoice_line_id': line_id, 'amount': '400.0002'}])
    _expect(error, 'INVOICE_CREDIT_EXCEEDED')

    credit = _credit(service, original['id'],
                     lines=[{'invoice_line_id': line_id, 'amount': '400.0001'}])
    # 净额按币种精度落库（CNY = 2 位）；容差判定仍以请求金额为界
    assert Decimal(str(get_lines(conn, credit['id'])[0]['net_amount'])) \
        == Decimal('-400.00')


def test_plan_percent_tail_tolerance_boundary():
    """C5：比例尾差 PERCENT_TAIL_TOLERANCE=0.01（%）；0.001 元尾差吸收为期金额。"""
    conn = build_conn()
    service = _service(conn)
    first = _from_schedule(
        conn, lines=[{'schedule_id': BILLING_SCHEDULE_ID,
                      'billing_percent': 30}])
    service.submit(first['id'])
    service.post(first['id'], posting_date=INVOICE_DATE)

    second = _from_schedule(
        conn, lines=[{'schedule_id': BILLING_SCHEDULE_ID,
                      'billing_percent': '69.9999'}])

    line = get_lines(conn, second['id'])[0]
    # 1000 × 69.9999% = 699.999，与剩余 700 差 0.001 ≤ 0.01 → 吸收为整期
    assert Decimal(str(line['net_amount'])) == Decimal('700')
    assert Decimal(str(line['billing_percent'])) == Decimal('70')


# ---------------------------------------------------------------- doc_flow 反向边（B7）

def _capture_attach_edges(monkeypatch):
    calls = []

    def _fake_attach_edge(*args, **kwargs):
        calls.append((args, kwargs))
        return True

    monkeypatch.setattr('meta.core.doc_flow_attach.attach_edge', _fake_attach_edge)
    return calls


def test_credit_post_writes_reverse_doc_flow_edge(monkeypatch):
    conn = build_conn()
    service, original = _posted_invoice(conn)
    credit = service.create_credit_from_invoice(
        {'source_invoice_id': original['id']})
    original_line_id = get_lines(conn, original['id'])[0]['id']
    credit_line_id = get_lines(conn, credit['id'])[0]['id']
    calls = _capture_attach_edges(monkeypatch)

    service.submit(credit['id'])
    service.post(credit['id'])

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[2] == CREDIT_DOC_FLOW_RULE_ID
    assert args[3] == original_line_id
    assert args[4] == credit_line_id
    assert args[5] == 40.0        # 负行取正
    assert kwargs['amount'] == 400.0
    assert kwargs['derived_by'] == 'customer_invoice_service'


def test_reverse_writes_credit_doc_flow_edge(monkeypatch):
    conn = build_conn()
    service, original = _posted_invoice(conn)
    original_line_id = get_lines(conn, original['id'])[0]['id']
    calls = _capture_attach_edges(monkeypatch)

    result = service.reverse(original['id'], '客户退货')

    assert len(calls) == 1
    args, kwargs = calls[0]
    red_line_id = get_lines(conn, result['red_invoice_id'])[0]['id']
    assert args[2] == CREDIT_DOC_FLOW_RULE_ID
    assert args[3] == original_line_id
    assert args[4] == red_line_id
    assert args[5] == 40.0
    assert kwargs['amount'] == 400.0

