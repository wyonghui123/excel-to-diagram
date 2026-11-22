# -*- coding: utf-8 -*-
"""[DP-02 2026-11-22] 声明式默认值推导测试。"""
from types import SimpleNamespace

import pytest

from meta.core.defaults_resolver import RESOLVERS, apply_defaults


@pytest.fixture
def meta_obj():
    return SimpleNamespace(defaults=[
        {'field': 'payment_term_id', 'from': 'test_source',
         'triggers': ['customer_id']},
    ])


@pytest.fixture
def source(monkeypatch):
    """来源值随 customer_id 变化，便于断言三方比较。"""
    def resolver(payload, data_source):
        return {'payment_term_id': 'PT-%s' % payload.get('customer_id', 'none')}

    monkeypatch.setitem(RESOLVERS, 'test_source', resolver)
    return resolver


def test_no_declaration_is_noop():
    obj = SimpleNamespace(defaults=[])
    payload = {'customer_id': 1, 'payment_term_id': 9}
    assert apply_defaults(obj, payload) == payload


def test_create_fills_empty(meta_obj, source):
    result = apply_defaults(meta_obj, {'customer_id': 7})
    assert result['payment_term_id'] == 'PT-7'


def test_create_keeps_existing(meta_obj, source):
    result = apply_defaults(meta_obj, {'customer_id': 7, 'payment_term_id': 'MANUAL'})
    assert result['payment_term_id'] == 'MANUAL'


def test_update_without_trigger_is_noop(meta_obj, source):
    current = {'customer_id': 7, 'payment_term_id': 'PT-7'}
    result = apply_defaults(meta_obj, {'note': 'x'}, current=current, mode='update')
    assert 'payment_term_id' not in result


def test_update_recomputes_when_value_is_still_default(meta_obj, source):
    current = {'customer_id': 7, 'payment_term_id': 'PT-7'}
    result = apply_defaults(meta_obj, {'customer_id': 8}, current=current, mode='update')
    assert result['payment_term_id'] == 'PT-8'


def test_update_keeps_user_value(meta_obj, source):
    current = {'customer_id': 7, 'payment_term_id': 'MANUAL'}
    result = apply_defaults(meta_obj, {'customer_id': 8}, current=current, mode='update')
    assert 'payment_term_id' not in result


def test_unknown_source_does_not_raise(monkeypatch):
    obj = SimpleNamespace(defaults=[
        {'field': 'x_id', 'from': 'missing_source'},
    ])
    assert apply_defaults(obj, {'a': 1}) == {'a': 1}


def test_update_writes_none_when_new_default_empty(monkeypatch):
    """[DP-03B] 新解析为空时写 None，回退到账户级/控制参数/留空。"""
    def resolver(payload, data_source):
        return {'x_id': 5} if payload.get('customer_id') == 7 else {}

    monkeypatch.setitem(RESOLVERS, 'shrinking_source', resolver)
    obj = SimpleNamespace(defaults=[
        {'field': 'x_id', 'from': 'shrinking_source', 'triggers': ['customer_id']},
    ])
    current = {'customer_id': 7, 'x_id': 5}
    result = apply_defaults(obj, {'customer_id': 8}, current=current, mode='update')
    assert result['x_id'] is None


def test_update_respects_update_false(meta_obj, source):
    """[DP-03B] update: false 的字段只在创建期推导。"""
    meta_obj.defaults[0]['update'] = False
    current = {'customer_id': 7, 'payment_term_id': 'PT-7'}
    result = apply_defaults(meta_obj, {'customer_id': 8}, current=current, mode='update')
    assert 'payment_term_id' not in result


def test_sales_order_declares_defaults():
    """[DP-03] 销售订单走声明路径：6 个字段、来源与触发器齐全。"""
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object('sales_order')
    fields = {item['field'] for item in obj.defaults}
    assert fields == {
        'payment_term_id', 'incoterm_code', 'ship_to_address_id',
        'bill_to_address_id', 'salesperson_id', 'exchange_rate_date',
    }
    assert all(item.get('from') and item.get('triggers') for item in obj.defaults)


def test_vendor_invoice_declares_payment_term():
    """[DP-03] 采购发票默认付款条件由声明驱动。"""
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object('vendor_invoice')
    assert [item['field'] for item in obj.defaults] == ['payment_term_id']
