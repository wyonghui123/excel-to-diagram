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


def test_extra_context_visible_to_source_and_not_leaked(monkeypatch):
    """[DP-10] 来源可读内部上下文（源单/源单行），但内部键不写入结果。"""
    def resolver(payload, data_source):
        return {'x_id': payload.get('_source_order', {}).get('x_id')}

    monkeypatch.setitem(RESOLVERS, 'ctx_source', resolver)
    obj = SimpleNamespace(defaults=[{'field': 'x_id', 'from': 'ctx_source'}])

    result = apply_defaults(
        obj, {'a': 1}, extra_context={'_source_order': {'x_id': 7}})

    assert result == {'a': 1, 'x_id': 7}


def test_extra_context_does_not_override_payload(monkeypatch):
    """payload 中的显式值优先于 extra_context 同名字段。"""
    def resolver(payload, data_source):
        return {'x_id': payload.get('x_id')}

    monkeypatch.setitem(RESOLVERS, 'ctx_source', resolver)
    obj = SimpleNamespace(defaults=[{'field': 'x_id', 'from': 'ctx_source'}])

    result = apply_defaults(
        obj, {'x_id': 3}, extra_context={'x_id': 9})

    assert result == {'x_id': 3}


def test_shipment_delivery_declares_header_defaults():
    """[DP-10] 发货写锚的 4 个抬头默认值由声明驱动。"""
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object('shipment_delivery')
    assert {item['field'] for item in obj.defaults} == {
        'ship_to_party_id', 'ship_to_address_text',
        'ship_from_location_id', 'planned_ship_date'}


def test_shipment_from_order_resolver():
    """源单抬头 + 首行库位 + 最早承诺日。"""
    from meta.services.default_resolvers import resolve_shipment_from_order

    values = resolve_shipment_from_order({
        '_source_order': {'ship_to_party_id': 7, 'ship_to_address_text': '上海仓'},
        '_source_lines': [
            {'schedule': {'plant_location_id': 3, 'promised_date': '2026-12-02'}},
            {'schedule': {'plant_location_id': 3, 'promised_date': '2026-12-01'}},
        ],
    }, None)

    assert values == {
        'ship_to_party_id': 7,
        'ship_to_address_text': '上海仓',
        'ship_from_location_id': 3,
        'planned_ship_date': '2026-12-01',
    }
    assert resolve_shipment_from_order({}, None) == {}


def test_purchase_receipt_anchor_declares_header_defaults():
    """[DP-10] 收货写锚的 5 个抬头默认值由声明驱动。"""
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object('purchase_receipt_delivery')
    assert {item['field'] for item in obj.defaults} == {
        'org_id', 'purchase_org_id', 'supplier_party_id',
        'project_id', 'deliver_to_location_id'}


def test_receipt_from_order_resolver():
    from meta.services.default_resolvers import resolve_receipt_from_order

    values = resolve_receipt_from_order({
        '_source_order': {
            'org_id': 1, 'purchase_org_id': 2, 'supplier_party_id': 3,
            'project_id': None, 'deliver_to_location_id': 4,
        },
    }, None)

    assert values == {
        'org_id': 1, 'purchase_org_id': 2,
        'supplier_party_id': 3, 'deliver_to_location_id': 4,
    }
    assert resolve_receipt_from_order({}, None) == {}
