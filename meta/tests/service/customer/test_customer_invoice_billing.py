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


def _posted_invoice(conn):
    service = _service(conn)
    result = _from_shipment(
        conn, lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 40}])
    service.submit(result['id'])
    service.post(result['id'])
    return service, result


def _capture_attach_edges(monkeypatch):
    calls = []

    def _fake_attach_edge(*args, **kwargs):
        calls.append((args, kwargs))
        return True

    monkeypatch.setattr('meta.core.doc_flow_attach.attach_edge', _fake_attach_edge)
    return calls

# ---------------------------------------------------------------- Wave B 计划期次开票

def _from_schedule(conn, **overrides):
    payload = dict(BASE_HEADER, schedule_ids=[BILLING_SCHEDULE_ID])
    payload.update(overrides)
    return _service(conn).create_from_schedule(payload)


def _schedule_row(conn, schedule_id=BILLING_SCHEDULE_ID):
    return fetch_one(
        conn, 'SELECT * FROM sales_order_schedules WHERE id = ?',
        [schedule_id])


def _posted_plan_invoice(conn, **overrides):
    service = _service(conn)
    created = _from_schedule(conn, **overrides)
    service.submit(created['id'])
    service.post(created['id'], posting_date=INVOICE_DATE)
    return service, created


def test_create_from_schedule_defaults_to_full_period():
    conn = build_conn()
    result = _from_schedule(conn)

    assert result['status'] == 'draft'
    assert result['amounts'] == {'net_amount': 1000.0, 'tax_amount': 130.0,
                                 'gross_amount': 1130.0}
    line = get_lines(conn, result['id'])[0]
    assert line['source_doc_type'] == 'billing_schedule'
    assert line['schedule_id'] == BILLING_SCHEDULE_ID
    assert line['order_line_id'] is None
    assert line['billing_basis'] == 'percent'
    assert Decimal(str(line['billing_percent'])) == Decimal('100')
    assert Decimal(str(line['billing_base_amount'])) == Decimal('1000')
    assert Decimal(str(line['qty'])) == Decimal('1')
    assert Decimal(str(line['net_amount'])) == Decimal('1000')


def test_create_from_schedule_uses_fixed_amount_period():
    """TBD-11 C：里程碑固定金额期次按绝对值开票，不再按比例缩放。"""
    conn = build_conn()
    set_schedule_fields(conn, BILLING_SCHEDULE_ID,
                        billing_percent=None, billing_fixed_amount=600)

    result = _from_schedule(conn)

    assert result['amounts']['net_amount'] == 600.0
    line = get_lines(conn, result['id'])[0]
    assert Decimal(str(line['net_amount'])) == Decimal('600')
    assert Decimal(str(line['billing_base_amount'])) == Decimal('1000')
    # 行级比例仅作派生展示：600 / 1000 = 60%
    assert Decimal(str(line['billing_percent'])) == Decimal('60')


def test_plan_post_fixed_amount_marks_schedule_full():
    conn = build_conn()
    set_schedule_fields(conn, BILLING_SCHEDULE_ID,
                        billing_percent=None, billing_fixed_amount=600)

    _posted_plan_invoice(conn)

    schedule = _schedule_row(conn)
    assert Decimal(str(schedule['billed_amount'])) == Decimal('600')
    assert schedule['billing_status'] == 'full'


def test_list_due_schedules_uses_fixed_amount():
    conn = build_conn()
    set_schedule_fields(conn, BILLING_SCHEDULE_ID,
                        billing_percent=None, billing_fixed_amount=600)

    result = _service(conn).list_due_schedules(as_of='2026-11-20')

    assert [row['schedule_id'] for row in result['items']] == [
        BILLING_SCHEDULE_ID]
    assert result['items'][0]['period_amount'] == 600.0
    assert result['items'][0]['remaining_amount'] == 600.0


def test_create_from_schedule_keeps_price_diff_zero():
    conn = build_conn()
    result = _from_schedule(conn)

    line = get_lines(conn, result['id'])[0]
    # spec §5.3：plan 不做改价，参考价留空、差额恒 0
    assert line['order_unit_price'] is None
    assert Decimal(str(line['price_diff_amount'])) == Decimal('0')


def test_create_from_schedule_accepts_scalar_schedule_ids():
    conn = build_conn()
    result = _from_schedule(conn, schedule_ids=BILLING_SCHEDULE_ID)

    assert result['amounts']['net_amount'] == 1000.0


def test_create_from_schedule_rejects_duplicate_schedule_over_period():
    conn = build_conn()
    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn, lines=[
            {'schedule_id': BILLING_SCHEDULE_ID},
            {'schedule_id': BILLING_SCHEDULE_ID},
        ])
    _expect(error, 'INVOICE_PLAN_EXCEEDED')


def test_list_due_schedules_excludes_non_plan_line():
    conn = build_conn()
    make_billing_schedule(conn, 91, percent=50, promised_date='2026-11-15',
                          line_id=ORDER_LINE_DELIVERY)

    result = _service(conn).list_due_schedules(as_of='2026-11-20')

    assert [row['schedule_id'] for row in result['items']] == [
        BILLING_SCHEDULE_ID]


def test_create_from_schedule_merges_multiple_periods():
    conn = build_conn()
    set_schedule_fields(conn, BILLING_SCHEDULE_ID, billing_percent=60)
    make_billing_schedule(conn, 73, percent=40)

    result = _from_schedule(conn, schedule_ids=[BILLING_SCHEDULE_ID, 73])

    lines = get_lines(conn, result['id'])
    assert [line['schedule_id'] for line in lines] == [
        BILLING_SCHEDULE_ID, 73]
    assert result['amounts']['net_amount'] == 1000.0


def test_create_from_schedule_partial_then_remainder_absorbs_tail():
    conn = build_conn()
    service = _service(conn)
    first = _from_schedule(
        conn, lines=[{'schedule_id': BILLING_SCHEDULE_ID,
                      'billing_percent': 30}])
    assert first['amounts']['net_amount'] == 300.0
    service.submit(first['id'])
    service.post(first['id'], posting_date=INVOICE_DATE)

    second = _from_schedule(
        conn, lines=[{'schedule_id': BILLING_SCHEDULE_ID,
                      'billing_percent': 70}])
    assert second['amounts']['net_amount'] == 700.0
    service.submit(second['id'])
    service.post(second['id'], posting_date=INVOICE_DATE)

    schedule = _schedule_row(conn)
    assert Decimal(str(schedule['billed_amount'])) == Decimal('1000')
    assert schedule['billing_status'] == 'full'


def test_create_from_schedule_rejects_over_period_amount():
    conn = build_conn()
    _posted_plan_invoice(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn)
    _expect(error, 'INVOICE_PLAN_EXCEEDED')


def test_create_from_schedule_rejects_percent_over_remaining():
    conn = build_conn()
    service = _service(conn)
    first = _from_schedule(
        conn, lines=[{'schedule_id': BILLING_SCHEDULE_ID,
                      'billing_percent': 30}])
    service.submit(first['id'])
    service.post(first['id'], posting_date=INVOICE_DATE)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn, lines=[{'schedule_id': BILLING_SCHEDULE_ID,
                                     'billing_percent': 80}])
    _expect(error, 'INVOICE_PLAN_PERCENT_INVALID')


def test_create_from_schedule_rejects_non_plan_line():
    conn = build_conn()
    make_billing_schedule(conn, 74, line_id=ORDER_LINE_DELIVERY, percent=50)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn, schedule_ids=[74])
    _expect(error, 'INVOICE_RELEVANCE_NOT_PLAN')


def test_create_from_schedule_rejects_unbillable_period_state():
    conn = build_conn()
    set_schedule_fields(conn, BILLING_SCHEDULE_ID, status='cancelled')

    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn)
    _expect(error, 'INVOICE_PLAN_STATE_INVALID')


def test_create_from_schedule_rejects_non_billable_order():
    conn = build_conn()
    set_order_status(conn, 'draft')

    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn)
    _expect(error, 'INVOICE_ORDER_STATE_INVALID')


def test_create_from_schedule_rejects_mixed_orders():
    conn = build_conn()
    make_order(conn, 2)
    make_order_line(conn, 21, order_id=2, relevance='plan', net_amount=500)
    make_billing_schedule(conn, 75, order_id=2, line_id=21, percent=50)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_schedule(conn, schedule_ids=[BILLING_SCHEDULE_ID, 75])
    _expect(error, 'INVOICE_PLAN_ORDER_MISMATCH')


def test_plan_post_writes_schedule_billed_and_doc_flow(monkeypatch):
    conn = build_conn()
    calls = _capture_attach_edges(monkeypatch)
    service, created = _posted_plan_invoice(conn)

    schedule = _schedule_row(conn)
    assert Decimal(str(schedule['billed_amount'])) == Decimal('1000')
    assert schedule['billing_status'] == 'full'
    order = fetch_one(
        conn, 'SELECT billing_status FROM sales_orders WHERE id = ?',
        [ORDER_ID])
    assert order['billing_status'] == 'partial'

    line = get_lines(conn, created['id'])[0]
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[2] == PLAN_DOC_FLOW_RULE_ID
    assert args[3] == BILLING_SCHEDULE_ID
    assert args[4] == line['id']
    assert kwargs['amount'] == 1000.0
    assert kwargs['derived_by'] == 'customer_invoice_service'


def test_plan_post_derives_full_order_with_other_lines():
    conn = build_conn()
    service, _ = _posted_plan_invoice(conn)
    set_order_line_billed(conn, ORDER_LINE_DELIVERY, 100, 1000)
    set_order_line_billed(conn, ORDER_LINE_NONE, 5, 5)

    result = service.recompute_order_billing(ORDER_ID)

    assert result['billing_status'] == 'full'


# ------------------------------------------------ [OMS T13] 切读新表（flag on）

@pytest.fixture
def split_billing_on():
    set_flag('oms_split_billing', True)
    try:
        yield
    finally:
        set_flag('oms_split_billing', False)


def _plan_row(conn, plan_id=BILLING_SCHEDULE_ID):
    return fetch_one(
        conn, 'SELECT * FROM sales_order_billing_plans WHERE id = ?',
        [plan_id])


def _use_plan_table_only(conn):
    """删掉旧表 billing 行，改播同 id 的新表行（验证 schedule_id 原值穿透）。"""
    delete_schedule(conn, BILLING_SCHEDULE_ID)
    make_billing_plan(conn, BILLING_SCHEDULE_ID, line_id=ORDER_LINE_PLAN,
                      percent=100, due_date='2026-11-15')
    conn.commit()


def test_split_flag_create_from_schedule_reads_plan_table(split_billing_on):
    conn = build_conn()
    _use_plan_table_only(conn)

    result = _from_schedule(conn)

    line = get_lines(conn, result['id'])[0]
    assert line['schedule_id'] == BILLING_SCHEDULE_ID
    assert Decimal(str(line['billing_percent'])) == Decimal('100')
    assert Decimal(str(line['net_amount'])) == Decimal('1000')


def test_split_flag_post_and_reverse_write_back_plan_table(split_billing_on):
    conn = build_conn()
    _use_plan_table_only(conn)

    service, created = _posted_plan_invoice(conn)

    plan = _plan_row(conn)
    assert Decimal(str(plan['billed_amount'])) == Decimal('1000')
    assert plan['billing_status'] == 'billed'
    # 旧表行没有复活
    assert _schedule_row(conn) is None
    order = fetch_one(
        conn, 'SELECT billing_status FROM sales_orders WHERE id = ?',
        [ORDER_ID])
    assert order['billing_status'] == 'partial'

    service.reverse(created['id'], '客户取消')
    plan = _plan_row(conn)
    assert Decimal(str(plan['billed_amount'])) == Decimal('0')
    assert plan['billing_status'] == 'planned'


def test_plan_reverse_rolls_back_schedule_billed():
    conn = build_conn()
    service, created = _posted_plan_invoice(conn)

    result = service.reverse(created['id'], '客户取消')

    schedule = _schedule_row(conn)
    assert Decimal(str(schedule['billed_amount'])) == Decimal('0')
    assert schedule['billing_status'] == 'none'
    assert schedule['status'] == 'planned'
    assert get_header(conn, created['id'])['status'] == 'reversed'
    assert result['red_invoice_no']


def test_plan_red_invoice_keeps_percent_basis_and_negative_amount():
    conn = build_conn()
    service, created = _posted_plan_invoice(conn)

    result = service.reverse(created['id'], '客户取消')

    red_line = get_lines(conn, result['red_invoice_id'])[0]
    assert red_line['billing_basis'] == 'percent'
    assert red_line['schedule_id'] == BILLING_SCHEDULE_ID
    assert Decimal(str(red_line['net_amount'])) == Decimal('-1000')


def test_plan_post_rejects_stale_schedule_after_concurrent_billing():
    conn = build_conn()
    service = _service(conn)
    created = _from_schedule(conn)
    service.submit(created['id'])
    # 模拟提交后另一会话把期次开满：过账时的条件 UPDATE 必须拦下
    set_schedule_billed(conn, 1000)
    conn.commit()

    with pytest.raises(CustomerInvoiceError) as error:
        service.post(created['id'], posting_date=INVOICE_DATE)
    _expect(error, 'INVOICE_PLAN_EXCEEDED')
    assert get_header(conn, created['id'])['status'] == 'submitted'
    assert Decimal(str(_schedule_row(conn)['billed_amount'])) == Decimal('1000')


# ---------------------------------------------------------------- Wave C C3 退货 → 贷项

def _posted_partial_invoice(conn, qty):
    service = _service(conn)
    created = _from_shipment(
        conn, lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': qty}])
    service.submit(created['id'])
    service.post(created['id'])
    return service, created


def test_return_shipment_forward_billing_rejected():
    """R-INV-19：退货发货单禁止正向开票。"""
    conn = build_conn()
    make_return_shipment(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_shipment(conn, shipment_id=RETURN_SHIPMENT_ID)
    _expect(error, 'INVOICE_RETURN_SHIPMENT_NOT_BILLABLE')


def test_return_credit_single_invoice():
    """退货行 → 原订单行 → 已过账发票行，生成负数贷项。"""
    conn = build_conn()
    service, original = _posted_invoice(conn)
    make_return_shipment(conn)

    result = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID, 'invoice_date': INVOICE_DATE})

    assert result['return_shipment_id'] == RETURN_SHIPMENT_ID
    assert result['source_invoice_id'] == original['id']
    assert result['amounts'] == {'net_amount': -50.0, 'tax_amount': -6.5,
                                 'gross_amount': -56.5}
    header = get_header(conn, result['id'])
    assert header['document_category'] == 'credit_memo'
    assert header['reversal_of_invoice_id'] == original['id']
    assert header['reversal_reason'] == '客户退货'
    lines = get_lines(conn, result['id'])
    assert len(lines) == 1
    assert Decimal(str(lines[0]['qty'])) == Decimal('-5')
    assert Decimal(str(lines[0]['net_amount'])) == Decimal('-50')
    assert lines[0]['original_invoice_line_id'] == get_lines(
        conn, original['id'])[0]['id']


def test_return_credit_fifo_across_two_invoices():
    """D42：多候选默认拒绝歧义，显式 fifo 才按最早发票拆分。"""
    conn = build_conn()
    _posted_partial_invoice(conn, 15)
    service = _service(conn)
    second = _service(conn).create_from_shipment(dict(
        BASE_HEADER, shipment_id=SHIPMENT_ID,
        lines=[{'shipment_line_id': SHIP_LINE_ID, 'qty': 20}]))
    service.submit(second['id'])
    service.post(second['id'])
    make_return_shipment(conn, lines=[(RETURN_SHIP_LINE_ID,
                                       RETURN_ORDER_LINE_ID, 25.0)])

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_return_shipment(
            {'return_shipment_id': RETURN_SHIPMENT_ID,
             'invoice_date': INVOICE_DATE})
    _expect(error, 'INVOICE_RETURN_ORIGIN_AMBIGUOUS')

    result = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID,
         'invoice_date': INVOICE_DATE, 'auto_allocate': 'fifo'})

    lines = get_lines(conn, result['id'])
    assert [Decimal(str(line['qty'])) for line in lines] == [
        Decimal('-15'), Decimal('-10')]
    assert len({line['original_invoice_line_id'] for line in lines}) == 2


def test_return_credit_partial_qty():
    """只选部分退货行时，按选中行生成贷项。"""
    conn = build_conn()
    service, _ = _posted_invoice(conn)
    make_return_shipment(conn, lines=[
        (RETURN_SHIP_LINE_ID, RETURN_ORDER_LINE_ID, 5.0),
        (92, 22, 4.0),
    ])

    result = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID,
         'invoice_date': INVOICE_DATE,
         'return_line_ids': [RETURN_SHIP_LINE_ID]})

    lines = get_lines(conn, result['id'])
    assert len(lines) == 1
    assert lines[0]['source_line_id'] == RETURN_SHIP_LINE_ID
    assert Decimal(str(lines[0]['qty'])) == Decimal('-5')
    assert Decimal(str(shipment_billed(conn))) == Decimal('40')


def test_return_credit_missing_origin_rejected():
    """R-INV-22：找不到已过账原票行时拒绝。"""
    conn = build_conn()
    make_return_shipment(conn)
    service = _service(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_return_shipment(
            {'return_shipment_id': RETURN_SHIPMENT_ID})
    _expect(error, 'INVOICE_RETURN_ORIGIN_MISSING')


def test_return_credit_exceeds_billed_qty_rejected():
    """R-RET-10：退货数量不得大于原行已开票数量。"""
    conn = build_conn()
    _posted_partial_invoice(conn, 15)
    make_return_shipment(conn, lines=[(RETURN_SHIP_LINE_ID,
                                       RETURN_ORDER_LINE_ID, 20.0)])
    service = _service(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_return_shipment(
            {'return_shipment_id': RETURN_SHIPMENT_ID})
    _expect(error, 'INVOICE_CREDIT_EXCEEDED')


def test_return_credit_accumulated_exceeds_rejected():
    """R-RET-10：跨退货单累计退货量不得超过已开票量。"""
    conn = build_conn()
    service, _ = _posted_invoice(conn)
    make_return_shipment(conn, lines=[(RETURN_SHIP_LINE_ID,
                                       RETURN_ORDER_LINE_ID, 30.0)])
    first = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID, 'invoice_date': INVOICE_DATE})
    service.submit(first['id'])
    service.post(first['id'])

    make_return_shipment(conn, shipment_id=3, return_order_id=3,
                         lines=[(93, 23, 15.0)])
    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_return_shipment(
            {'return_shipment_id': 3})
    _expect(error, 'INVOICE_CREDIT_EXCEEDED')


def test_return_credit_line_keeps_source_keys():
    """红字行来源键：退货发货单 + 退货行 + 原发票行 + 原订单行。"""
    conn = build_conn()
    service, original = _posted_invoice(conn)
    make_return_shipment(conn)

    result = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID, 'invoice_date': INVOICE_DATE})

    line = get_lines(conn, result['id'])[0]
    assert line['source_doc_type'] == SOURCE_RETURN_SHIPMENT
    assert line['source_doc_id'] == RETURN_SHIPMENT_ID
    assert line['source_line_id'] == RETURN_SHIP_LINE_ID
    assert line['order_line_id'] == ORDER_LINE_DELIVERY
    assert line['original_invoice_line_id'] == get_lines(
        conn, original['id'])[0]['id']
    assert line['billing_basis'] == 'quantity'
    assert line['price_source'] == 'order'


def test_return_credit_writes_two_doc_flow_edges(monkeypatch):
    """过账同时写「原票行 → 贷项行」与「退货发货行 → 贷项行」两条边。"""
    conn = build_conn()
    service, _ = _posted_invoice(conn)
    make_return_shipment(conn)
    created = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID, 'invoice_date': INVOICE_DATE})
    credit_line_id = get_lines(conn, created['id'])[0]['id']
    calls = _capture_attach_edges(monkeypatch)

    service.submit(created['id'])
    service.post(created['id'])

    assert len(calls) == 2
    credit_args = calls[0][0]
    assert credit_args[2] == CREDIT_DOC_FLOW_RULE_ID
    assert credit_args[4] == credit_line_id
    return_args, return_kwargs = calls[1]
    assert return_args[2] == RETURN_DOC_FLOW_RULE_ID
    assert return_args[3] == RETURN_SHIP_LINE_ID
    assert return_args[4] == credit_line_id
    assert return_args[5] == 5.0
    assert return_kwargs['amount'] == 50.0
    assert return_kwargs['derived_by'] == 'customer_invoice_service'


def test_return_credit_duplicate_return_line_rejected():
    """同一退货行已生成贷项后不得重复提交。"""
    conn = build_conn()
    service, _ = _posted_invoice(conn)
    make_return_shipment(conn)
    created = service.create_credit_from_return_shipment(
        {'return_shipment_id': RETURN_SHIPMENT_ID, 'invoice_date': INVOICE_DATE})
    service.submit(created['id'])
    service.post(created['id'])

    with pytest.raises(CustomerInvoiceError) as error:
        service.create_credit_from_return_shipment(
            {'return_shipment_id': RETURN_SHIPMENT_ID,
             'invoice_date': INVOICE_DATE})
    _expect(error, 'INVOICE_CREDIT_EXCEEDED')


# ---------------------------------------------- 服务确认开票（TBD-11 A）
# 依据: docs/specs/sales-invoice-pricing-spec-2026-11-10.md §11.3.3 缺口①
# 事实源: sales_order_schedules(schedule_kind='service', status='completed')
# 口径: 确认量 × 订单行单价；上限 = 期次金额 − 已开票金额

SERVICE_SCHEDULE_ID = 81
#: 订单行 12：数量 50、单价 20、净额 1000 → 服务期次 5 × 20 = 100
SERVICE_QTY = 5
SERVICE_UNIT_PRICE = Decimal('20')


def _make_service_schedule(conn, schedule_id=SERVICE_SCHEDULE_ID, **overrides):
    params = {
        'kind': 'service',
        'status': 'completed',
        'promised_qty': SERVICE_QTY,
    }
    params.update(overrides)
    make_billing_schedule(conn, schedule_id, **params)


def _from_service(conn, **overrides):
    payload = dict(BASE_HEADER, schedule_ids=[SERVICE_SCHEDULE_ID])
    payload.update(overrides)
    return _service(conn).create_from_service_confirmation(payload)


def _service_schedule_row(conn, schedule_id=SERVICE_SCHEDULE_ID):
    return fetch_one(
        conn, 'SELECT * FROM sales_order_schedules WHERE id = ?',
        [schedule_id])


def test_create_from_service_confirmation_builds_quantity_line():
    conn = build_conn()
    _make_service_schedule(conn)

    result = _from_service(conn)

    assert result['status'] == 'draft'
    assert result['amounts']['net_amount'] == 100.0
    line = get_lines(conn, result['id'])[0]
    assert line['source_doc_type'] == 'service_confirmation'
    assert line['schedule_id'] == SERVICE_SCHEDULE_ID
    assert line['order_line_id'] is None
    assert line['billing_basis'] == 'quantity'
    assert Decimal(str(line['qty'])) == Decimal('5')
    assert Decimal(str(line['unit_price'])) == SERVICE_UNIT_PRICE
    assert Decimal(str(line['net_amount'])) == Decimal('100')
    assert Decimal(str(line['billing_base_amount'])) == Decimal('100')
    assert line['billing_percent'] is None
    assert line['price_source'] == 'order'


def test_create_from_service_confirmation_accepts_partial_qty():
    conn = build_conn()
    _make_service_schedule(conn)

    result = _from_service(conn, lines=[{
        'schedule_id': SERVICE_SCHEDULE_ID, 'qty': 2}])

    line = get_lines(conn, result['id'])[0]
    assert Decimal(str(line['qty'])) == Decimal('2')
    assert Decimal(str(line['net_amount'])) == Decimal('40')


def test_create_from_service_confirmation_rejects_unconfirmed_period():
    conn = build_conn()
    _make_service_schedule(conn, status='planned')

    with pytest.raises(CustomerInvoiceError) as error:
        _from_service(conn)
    _expect(error, 'INVOICE_SERVICE_STATE_INVALID')


def test_create_from_service_confirmation_rejects_non_service_kind():
    conn = build_conn()
    make_billing_schedule(conn, 82, percent=100)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_service(conn, schedule_ids=[82])
    _expect(error, 'INVOICE_SERVICE_STATE_INVALID')


def test_create_from_service_confirmation_rejects_non_plan_line():
    conn = build_conn()
    _make_service_schedule(conn, line_id=ORDER_LINE_DELIVERY)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_service(conn)
    _expect(error, 'INVOICE_RELEVANCE_NOT_PLAN')


def test_create_from_service_confirmation_rejects_mixed_orders():
    conn = build_conn()
    _make_service_schedule(conn)
    make_order(conn, 2)
    make_order_line(conn, 21, order_id=2, relevance='plan', net_amount=500)
    make_billing_schedule(conn, 83, order_id=2, line_id=21, kind='service',
                          status='completed', promised_qty=1)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_service(conn, schedule_ids=[SERVICE_SCHEDULE_ID, 83])
    _expect(error, 'INVOICE_SERVICE_ORDER_MISMATCH')


def test_create_from_service_confirmation_rejects_over_remaining():
    conn = build_conn()
    _make_service_schedule(conn, billed_amount=80)

    # 剩余 20，显式确认 5 个 → 100，超过剩余金额
    with pytest.raises(CustomerInvoiceError) as error:
        _from_service(conn, lines=[{
            'schedule_id': SERVICE_SCHEDULE_ID, 'qty': 5}])
    _expect(error, 'INVOICE_SERVICE_EXCEEDED')


def test_create_from_service_confirmation_rejects_duplicate_lines():
    conn = build_conn()
    _make_service_schedule(conn)

    with pytest.raises(CustomerInvoiceError) as error:
        _from_service(conn, lines=[
            {'schedule_id': SERVICE_SCHEDULE_ID, 'qty': 3},
            {'schedule_id': SERVICE_SCHEDULE_ID, 'qty': 3},
        ])
    _expect(error, 'INVOICE_SERVICE_EXCEEDED')


def test_post_service_confirmation_writes_back_billed_amount():
    conn = build_conn()
    _make_service_schedule(conn)
    service = _service(conn)
    created = _from_service(conn)

    service.submit(created['id'])
    service.post(created['id'], posting_date=INVOICE_DATE)

    schedule = _service_schedule_row(conn)
    assert Decimal(str(schedule['billed_amount'])) == Decimal('100')
    assert schedule['billing_status'] == 'full'


def test_reverse_service_confirmation_rolls_back_billed_amount():
    conn = build_conn()
    _make_service_schedule(conn)
    service = _service(conn)
    created = _from_service(conn)
    service.submit(created['id'])
    service.post(created['id'], posting_date=INVOICE_DATE)

    service.reverse(created['id'], '服务取消')

    schedule = _service_schedule_row(conn)
    assert Decimal(str(schedule['billed_amount'])) == Decimal('0')
    assert schedule['billing_status'] == 'none'


def test_service_confirmation_writes_own_doc_flow_edge(monkeypatch):
    calls = []

    def _fake_attach_edge(*args, **kwargs):
        calls.append((args, kwargs))
        return True

    monkeypatch.setattr('meta.core.doc_flow_attach.attach_edge',
                        _fake_attach_edge)
    conn = build_conn()
    _make_service_schedule(conn)
    service = _service(conn)
    created = _from_service(conn)

    service.submit(created['id'])
    service.post(created['id'], posting_date=INVOICE_DATE)

    line = get_lines(conn, created['id'])[0]
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[2] == SERVICE_DOC_FLOW_RULE_ID
    assert args[3] == SERVICE_SCHEDULE_ID
    assert args[4] == line['id']
    assert kwargs['amount'] == 100.0


def test_service_confirmation_line_source_policy_allows_source():
    """YAML line_source_policy.invoice 必须允许 service_confirmation。"""
    conn = build_conn()
    _make_service_schedule(conn)

    # 若策略缺该来源，_insert_lines 会抛 INVOICE_LINE_SOURCE_POLICY_VIOLATION
    result = _from_service(conn)
    assert result['status'] == 'draft'
