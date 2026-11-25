# -*- coding: utf-8 -*-
"""消息目录（message_catalog.yaml）契约与校验。"""

from meta.core.message_catalog import (
    get_catalog,
    message_to_contract,
    render_message,
    validate_catalog,
)


def test_catalog_passes_validation():
    assert validate_catalog() == []


def test_render_uses_tokens():
    text = render_message('VAL-0001', field_name='名称')
    assert '名称' in text
    assert '为必填项' in text


def test_render_missing_param_raises():
    try:
        render_message('VAL-0001')
    except ValueError as exc:
        assert 'field_name' in str(exc)
    else:
        raise AssertionError('缺少 token 时应抛 ValueError')


def test_contract_carries_type_and_disposition():
    contract = message_to_contract(
        get_catalog().get('RUL-0101'), object_name='订单', rule_name='毛利下限')
    assert contract['message_code'] == 'RUL-0101'
    assert contract['message_type'] == 'W'
    assert contract['disposition'] == 'warn_ack'
    assert '订单' in contract['text']


def test_unknown_code_returns_none():
    assert get_catalog().get('VAL-9999') is None
