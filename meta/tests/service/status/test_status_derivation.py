# -*- coding: utf-8 -*-
"""[C1 / TP-26 2026-11-21] 状态徽标派生：顶层 states 优先，无 states 时回退 enum_values。"""
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.ui_view_derivation import _status_block, derive_detail


def _obj(object_id):
    from meta.core.models import registry
    obj = registry.get(object_id)
    assert obj is not None, object_id
    return obj


def test_status_block_falls_back_to_enum_values():
    """无 states 时回退 status 字段的对象形态 enum_values 派生状态块。"""
    obj = SimpleNamespace(
        states=[],
        document_profile=None,
        fields=[SimpleNamespace(
            id='status',
            enum_values=[
                {'value': 'draft', 'label': '草稿', 'color': 'default'},
                {'value': 'active', 'label': '启用', 'color': 'success'},
                {'value': 'inactive', 'label': '停用', 'color': 'info'},
            ],
        )],
    )
    block = _status_block(obj)

    assert block['field'] == 'status'
    assert [item['value'] for item in block['options']] == [
        'draft', 'active', 'inactive']
    assert block['options'][0]['label'] == '草稿'
    assert block['options'][1]['tone'] == 'success'


def test_status_block_prefers_states_catalog():
    """同时存在 states 与 enum_values 时，以 states 为准。"""
    obj = SimpleNamespace(
        states=[SimpleNamespace(code='posted', label='已过账',
                                category='normal', seq=1)],
        document_profile=None,
        fields=[SimpleNamespace(
            id='status',
            enum_values=[{'value': 'draft', 'label': '草稿', 'color': 'default'}],
        )],
    )
    block = _status_block(obj)

    assert [item['value'] for item in block['options']] == ['posted']
    assert block['options'][0]['tone'] == 'normal'


def test_status_block_supports_scalar_enum_values():
    """[FIX 2026-11-22] enum_values 为裸标量列表时也应派生状态块，
    而不是整块退化为空。"""
    obj = SimpleNamespace(
        states=[],
        document_profile=None,
        fields=[SimpleNamespace(id='status', enum_values=['draft', 'published'])],
    )
    block = _status_block(obj)

    assert block['field'] == 'status'
    assert [item['value'] for item in block['options']] == ['draft', 'published']
    assert block['options'][0]['label'] == 'draft'


def test_status_block_absent_without_states_or_enum():
    obj = SimpleNamespace(states=[], document_profile=None, fields=[])
    assert _status_block(obj) is None


def test_detail_without_status_field_has_no_status_block():
    detail = derive_detail(_obj('customer_consignment_site'))
    assert 'status' not in detail
