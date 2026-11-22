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
