# -*- coding: utf-8 -*-
"""跨法人内部购销纯策略单测（P2-0 A/B/C）。

覆盖 spec-intercompany-iso-so-po-2026-11-20.md §1.4：
  · A 所有权转移时点与 AR 数量基准
  · B 直发判定
  · C 退货 / 折让双腿方向与数量、金额守卫

只调用纯函数，不建库、不启服务。
"""

import pytest

from meta.services.internal_trade_policy import (
    DEFAULT_TITLE_TRANSFER_POINT,
    InternalTradePolicyError,
    ReversalAmountError,
    ReturnQuantityError,
    ar_quantity_basis,
    is_drop_ship,
    plan_return,
    resolve_title_transfer_point,
)

pytestmark = pytest.mark.unit


# ---------- A. 所有权转移时点 ----------

def test_default_title_transfer_point_is_departure():
    assert resolve_title_transfer_point() == DEFAULT_TITLE_TRANSFER_POINT
    assert DEFAULT_TITLE_TRANSFER_POINT == 'departure'
    assert resolve_title_transfer_point({'title_transfer_point': ''}) == 'departure'
    assert resolve_title_transfer_point({'other': 'x'}) == 'departure'


def test_document_type_attribute_overrides():
    assert resolve_title_transfer_point(
        {'title_transfer_point': 'arrival'}) == 'arrival'


def test_invalid_title_transfer_point_raises():
    with pytest.raises(InternalTradePolicyError):
        resolve_title_transfer_point({'title_transfer_point': 'shipping'})


@pytest.mark.parametrize('point,expected', [
    ('pickup', 'shipped'),
    ('departure', 'shipped'),
    ('arrival', 'received'),
    ('acceptance', 'received'),
])
def test_ar_quantity_basis_mapping(point, expected):
    assert ar_quantity_basis(point) == expected


def test_ar_quantity_basis_defaults_to_shipped():
    assert ar_quantity_basis() == 'shipped'
    assert ar_quantity_basis(None) == 'shipped'


def test_ar_quantity_basis_rejects_invalid_point():
    with pytest.raises(InternalTradePolicyError):
        ar_quantity_basis('in_transit')


# ---------- B. 直发判定 ----------

def test_drop_ship_when_consignee_is_not_pair_buyer():
    assert is_drop_ship(to_party_id=501, buyer_party_id=101) is True


def test_not_drop_ship_when_consignee_is_pair_buyer():
    assert is_drop_ship(to_party_id=101, buyer_party_id=101) is False


def test_not_drop_ship_when_consignee_missing():
    assert is_drop_ship(to_party_id=None, buyer_party_id=101) is False


def test_drop_ship_requires_pair_buyer():
    with pytest.raises(InternalTradePolicyError):
        is_drop_ship(to_party_id=501, buyer_party_id=None)


# ---------- C. 退货 / 折让联动 ----------

def test_goods_return_is_buyer_initiated_and_red_on_both_legs():
    plan = plan_return('goods_return', counterpart_doc_id=9001,
                       requested_qty=5, received_qty=10, returned_qty=0)
    assert plan.initiator == 'buyer'
    assert plan.legs == (('ar', 'credit_memo'), ('ap', 'credit_memo'))
    assert plan.status == 'paired'
    assert plan.reason is None


def test_price_adjustment_is_seller_initiated_with_ap_debit():
    plan = plan_return('price_adjustment', counterpart_doc_id=9002,
                       requested_amount='100.00', invoiced_amount='500.00',
                       reversed_amount='0')
    assert plan.initiator == 'seller'
    assert plan.legs == (('ar', 'credit_memo'), ('ap', 'debit_memo'))
    assert plan.status == 'paired'


def test_missing_counterpart_marks_exception_without_raising():
    plan = plan_return('goods_return', counterpart_doc_id=None,
                       requested_qty=1, received_qty=10, returned_qty=0)
    assert plan.status == 'exception'
    assert plan.reason == 'counterpart_not_found'
    assert plan.legs == (('ar', 'credit_memo'), ('ap', 'credit_memo'))


def test_invalid_return_kind_raises():
    with pytest.raises(InternalTradePolicyError):
        plan_return('refund')


def test_return_quantity_guard_allows_exact_remaining():
    plan = plan_return('goods_return', counterpart_doc_id=1,
                       requested_qty='7.5', received_qty='10',
                       returned_qty='2.5')
    assert plan.status == 'paired'


def test_return_quantity_guard_rejects_excess():
    with pytest.raises(ReturnQuantityError):
        plan_return('goods_return', counterpart_doc_id=1,
                    requested_qty='8', received_qty='10', returned_qty='2.5')


def test_return_quantity_guard_rejects_non_positive():
    with pytest.raises(ReturnQuantityError):
        plan_return('goods_return', counterpart_doc_id=1,
                    requested_qty=0, received_qty=10, returned_qty=0)


def test_return_quantity_guard_rejects_inconsistent_base():
    with pytest.raises(ReturnQuantityError):
        plan_return('goods_return', counterpart_doc_id=1,
                    requested_qty=1, received_qty=2, returned_qty=3)


def test_reversal_amount_guard_allows_exact_remaining():
    plan = plan_return('price_adjustment', counterpart_doc_id=1,
                       requested_amount='75.00', invoiced_amount='100.00',
                       reversed_amount='25.00')
    assert plan.status == 'paired'


def test_reversal_amount_guard_rejects_excess():
    with pytest.raises(ReversalAmountError):
        plan_return('price_adjustment', counterpart_doc_id=1,
                    requested_amount='75.01', invoiced_amount='100.00',
                    reversed_amount='25.00')


def test_reversal_amount_guard_rejects_non_positive():
    with pytest.raises(ReversalAmountError):
        plan_return('price_adjustment', counterpart_doc_id=1,
                    requested_amount='-1', invoiced_amount='100.00',
                    reversed_amount='0')
