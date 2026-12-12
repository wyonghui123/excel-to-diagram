# -*- coding: utf-8 -*-
"""销售退货订单建单：`sales_order.create_return`（spec-sales-return-order v1.0 §4）。

覆盖：价格复制（R-RET-11）、折扣/附加费符号翻转、金额口径（sign=-1）、
      计划行自动创建、price_override 语义、退货原因必填、原单类型/状态/物料守卫。

用假数据源 + 假 BO 执行器，只断言载荷，不落库。
"""

import pytest

pytestmark = pytest.mark.unit

import meta.services.sales_order_return_actions as sar
from meta.core.bo_framework import bo_framework


class _FakeDS:
    """按 SQL 特征返回样例行；无 transaction()（走透传）。"""

    def __init__(self, order=None, lines=None):
        self.order = order
        self.lines = lines or {}

    def query(self, sql, params=None):
        if 'FROM sales_orders o' in sql:
            return [self.order] if self.order else []
        if 'FROM sales_order_lines' in sql:
            return [self.lines[params[0]]] if params and params[0] in self.lines else []
        if 'FROM type_definitions' in sql:
            level, code = params[0], params[1]
            mapping = {('header', 'RE'): 701, ('line', 'RET'): 702}
            type_id = mapping.get((level, code))
            return [{'id': type_id}] if type_id else []
        return []


class _Result:
    def __init__(self, data, success=True, message=''):
        self.success = success
        self.data = data
        self.message = message


def _order(**overrides):
    row = {
        'id': 1, 'order_no': 'SO-0001', 'status': 'confirmed',
        'document_category': 'standard', 'customer_account_id': 300,
        'ship_to_party_id': 500, 'ship_to_address_text': '上海市浦东新区世纪大道 100 号',
        'org_id': 1, 'sales_org_id': 2, 'currency_id': 3,
        'exchange_rate': 1.0, 'exchange_rate_type': 'spot',
    }
    row.update(overrides)
    return row


def _source_line(**overrides):
    row = {
        'id': 11, 'order_id': 1, 'item_id': 900, 'customer_item_code': 'C-01',
        'description': '标准件', 'uom_id': 7, 'tax_code_id': 13,
        'tax_rate_percent': 13.0, 'qty': 10.0, 'unit_price': 20.0,
        'header_discount_amount': -2.0, 'header_surcharge_amount': 1.0,
        'plant_location_id': 77,
    }
    row.update(overrides)
    return row


def _install(monkeypatch, ds, *, fail_action=None):
    """注入假数据源 / 假执行器 / 假取号，返回捕获的调用列表。"""
    calls = []
    seq = {'sales_order': 123, 'sales_order_line': 456,
           'sales_order_schedule': 789}

    def fake_execute(object_type, action, payload):
        calls.append((object_type, action, dict(payload)))
        if fail_action and fail_action == object_type:
            return _Result(None, success=False, message='guard rejected')
        return _Result({'id': seq[object_type]})

    monkeypatch.setattr(sar, '_get_data_source', lambda: ds)
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)
    monkeypatch.setattr(bo_framework, 'execute', fake_execute)
    # 幂等包裹在本文件是透传（真实去重语义见 test_sales_order_return_idempotency）
    monkeypatch.setattr(sar, 'ensure_idempotency_table', lambda _ds: True)
    monkeypatch.setattr(
        sar, 'run_idempotent',
        lambda _ds, _key, _fn, **_kw: {'status': 'executed',
                                       'result': _fn(_ds),
                                       'idem_key': _key})

    from meta.services.document_number_service import DocumentNumberService
    monkeypatch.setattr(DocumentNumberService, 'allocate_for',
                        lambda self, name, ctx=None: 'SR-202611-000001')
    return calls


def _params(**overrides):
    params = {
        'source_order_id': 1,
        'return_date': '2026-11-19',
        'lines': [{'source_line_id': 11, 'qty': 3,
                   'return_reason': 'defective'}],
    }
    params.update(overrides)
    return params


def _payload(calls, object_type):
    for item_type, _action, payload in calls:
        if item_type == object_type:
            return payload
    raise AssertionError('未调用 %s' % object_type)


def test_create_return_copies_price_and_flips_adjustments(monkeypatch):
    calls = _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))

    result = sar.create_sales_return_handler(_params())

    assert result['success'] is True, result
    assert result['data']['order_no'] == 'SR-202611-000001'
    assert result['data']['lines'][0]['order_line_id'] == 456
    assert result['data']['lines'][0]['schedule_id'] == 789

    header = _payload(calls, 'sales_order')
    assert header['order_no'] == 'SR-202611-000001'
    assert header['document_type_id'] == 701
    assert header['order_date'] == '2026-11-19'
    assert header['customer_account_id'] == 300
    assert header['header_discount_amount'] == 0
    assert header['header_surcharge_amount'] == 0

    line = _payload(calls, 'sales_order_line')
    assert line['order_id'] == 123
    assert line['line_type_id'] == 702
    assert line['reference_line_id'] == 11
    assert line['qty'] == 3.0
    assert line['unit_price'] == 20.0           # 复制原行单价
    assert line['tax_code_id'] == 13
    assert line['return_reason'] == 'defective'
    # 分摊额按 3/10 复制并翻转符号：折扣 +0.6、附加费 -0.3
    assert line['header_discount_amount'] == pytest.approx(0.6)
    assert line['header_surcharge_amount'] == pytest.approx(-0.3)
    # sign=-1：-59.70 / -7.76 / -67.46
    assert line['net_amount'] == pytest.approx(-59.7)
    assert line['tax_amount'] == pytest.approx(-7.76)
    assert line['gross_amount'] == pytest.approx(-67.46)

    schedule = _payload(calls, 'sales_order_schedule')
    assert schedule['schedule_kind'] == 'delivery'
    assert schedule['status'] == 'confirmed'
    assert schedule['promised_qty'] == 3.0
    assert schedule['plant_location_id'] == 77


def test_price_override_false_ignores_input(monkeypatch):
    calls = _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))
    params = _params()
    params['lines'][0]['unit_price'] = 18.0

    result = sar.create_sales_return_handler(params)

    assert result['success'] is True
    assert _payload(calls, 'sales_order_line')['unit_price'] == 20.0


def test_price_override_true_uses_input(monkeypatch):
    calls = _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))
    params = _params(price_override=True)
    params['lines'][0]['unit_price'] = 18.0

    result = sar.create_sales_return_handler(params)

    assert result['success'] is True
    line = _payload(calls, 'sales_order_line')
    assert line['unit_price'] == 18.0
    # -54 + 0.6 - 0.3 = -53.70；税 -6.98；含税 -60.68
    assert line['net_amount'] == pytest.approx(-53.7)
    assert line['tax_amount'] == pytest.approx(-6.98)
    assert line['gross_amount'] == pytest.approx(-60.68)


def test_return_reason_required(monkeypatch):
    _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))
    params = _params()
    params['lines'][0].pop('return_reason')

    result = sar.create_sales_return_handler(params)
    assert result['success'] is False
    assert result['code'] == 'RV_REASON_REQUIRED'


def test_header_reason_falls_back_to_lines(monkeypatch):
    params = _params(return_reason='wrong_item')
    params['lines'][0].pop('return_reason')

    calls = _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))
    result = sar.create_sales_return_handler(params)

    assert result['success'] is True, result
    assert _payload(calls, 'sales_order_line')['return_reason'] == 'wrong_item'


def test_origin_return_order_rejected(monkeypatch):
    _install(monkeypatch, _FakeDS(_order(document_category='return'),
                                  {11: _source_line()}))

    result = sar.create_sales_return_handler(_params())

    assert result['success'] is False
    assert result['code'] == 'RET_ORIGIN_IS_RETURN'


def test_origin_status_must_be_confirmed_or_closed(monkeypatch):
    _install(monkeypatch, _FakeDS(_order(status='draft'), {11: _source_line()}))

    result = sar.create_sales_return_handler(_params())

    assert result['success'] is False
    assert result['code'] == 'RET_ORIGIN_STATUS_INVALID'


def test_item_mismatch_rejected(monkeypatch):
    _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))
    params = _params()
    params['lines'][0]['item_id'] = 999

    result = sar.create_sales_return_handler(params)

    assert result['success'] is False
    assert result['code'] == 'RET_ITEM_MISMATCH'


def test_returnable_lines_computes_available(monkeypatch):
    line = _source_line(line_no='10', returned_qty=4.0)
    ds = _FakeDS(_order(), {1: line})
    monkeypatch.setattr(sar, '_get_data_source', lambda: ds)
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)

    result = sar.returnable_lines_handler({'source_order_id': 1})

    assert result['success'] is True, result
    row = result['data']['lines'][0]
    assert row['returned_qty'] == 4.0
    assert row['returnable_qty'] == 6.0


def test_returnable_lines_rejects_return_source(monkeypatch):
    ds = _FakeDS(_order(document_category='return'), {1: _source_line()})
    monkeypatch.setattr(sar, '_get_data_source', lambda: ds)
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)

    result = sar.returnable_lines_handler({'source_order_id': 1})

    assert result['success'] is False
    assert result['code'] == 'RETURN_SOURCE_IS_RETURN'


def test_returnable_lines_rejects_draft(monkeypatch):
    ds = _FakeDS(_order(status='draft'), {1: _source_line()})
    monkeypatch.setattr(sar, '_get_data_source', lambda: ds)
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)

    result = sar.returnable_lines_handler({'source_order_id': 1})

    assert result['success'] is False
    assert result['code'] == 'RETURN_SOURCE_STATUS_INVALID'


def test_qty_must_be_positive(monkeypatch):
    _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}))
    params = _params()
    params['lines'][0]['qty'] = 0

    result = sar.create_sales_return_handler(params)

    assert result['success'] is False
    assert result['code'] == 'RET_QTY_INVALID'


def test_line_failure_returns_create_failed(monkeypatch):
    _install(monkeypatch, _FakeDS(_order(), {11: _source_line()}),
             fail_action='sales_order_line')

    result = sar.create_sales_return_handler(_params())

    assert result['success'] is False
    assert result['code'] == 'RETURN_CREATE_FAILED'


# ---------------- 服务行：不走退货单，红字贷项即可（spec-service-return v1.0） ----------------


def test_service_line_rejected(monkeypatch):
    service_line = _source_line(item_type='service')
    _install(monkeypatch, _FakeDS(_order(), {11: service_line}))

    result = sar.create_sales_return_handler(_params())

    assert result['success'] is False
    assert result['code'] == 'RET_SERVICE_LINE'


def test_all_service_order_rejected(monkeypatch):
    service_line = _source_line(item_type='service')
    _install(monkeypatch,
             _FakeDS(_order(), {1: service_line, 11: service_line}))

    result = sar.create_sales_return_handler(_params())

    assert result['success'] is False
    assert result['code'] == 'RET_NO_GOODS_LINE'


def test_returnable_lines_marks_service(monkeypatch):
    service_line = _source_line(line_no='10', returned_qty=0.0,
                                item_type='service')
    ds = _FakeDS(_order(), {1: service_line})
    monkeypatch.setattr(sar, '_get_data_source', lambda: ds)
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)

    result = sar.returnable_lines_handler({'source_order_id': 1})

    assert result['success'] is True, result
    row = result['data']['lines'][0]
    assert row['is_service'] is True
    assert row['returnable_qty'] == 0.0
