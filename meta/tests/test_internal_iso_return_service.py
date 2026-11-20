# -*- coding: utf-8 -*-
"""P2-0 尾项：pair 退货 / 折让双腿编排。"""

import pytest

from meta.services.internal_iso_return_service import InternalIsoReturnService
from meta.services.internal_trade_policy import ReturnQuantityError


class _Invoice:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def reverse(self, invoice_id, reason, invoice_date=None, **kwargs):
        if self.fail:
            raise RuntimeError('reverse failed')
        self.calls.append((invoice_id, reason))
        return {'invoice_id': invoice_id, 'status': 'reversed'}


def _service(ar=None, ap=None):
    return InternalIsoReturnService(
        data_source=object(),
        customer_invoice_service=ar or _Invoice(),
        vendor_invoice_service=ap or _Invoice())


def test_goods_return_reverses_both_legs():
    ar, ap = _Invoice(), _Invoice()
    result = _service(ar, ap).reverse_pair(
        kind='goods_return', ar_invoice_id=801, ap_invoice_id=901,
        reason='客户退货', requested_qty=2, received_qty=10, returned_qty=3)

    assert result['status'] == 'completed'
    assert ar.calls == [(801, '客户退货')]
    assert ap.calls == [(901, '客户退货')]


def test_missing_counterpart_goes_exception():
    result = _service().reverse_pair(kind='goods_return', ap_invoice_id=901)

    assert result['status'] == 'exception'
    assert result['reason'] == 'counterpart_not_found'


def test_leg_failure_goes_exception_without_compensation():
    ar, ap = _Invoice(), _Invoice(fail=True)
    result = _service(ar, ap).reverse_pair(
        kind='price_adjustment', ar_invoice_id=801, ap_invoice_id=901,
        reason='价格折让', requested_amount=50, invoiced_amount=100,
        reversed_amount=10)

    assert result['status'] == 'exception'
    assert result['reason'] == 'ap_leg_failed'
    assert result['legs']['ar']['status'] == 'reversed'


def test_quantity_guard_still_applies():
    with pytest.raises(ReturnQuantityError):
        _service().reverse_pair(
            kind='goods_return', ar_invoice_id=801, ap_invoice_id=901,
            reason='超退', requested_qty=9, received_qty=10, returned_qty=5)
