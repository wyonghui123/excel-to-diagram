# -*- coding: utf-8 -*-
"""[C9 2026-11-21] UI detail 后端派生（TP-12）。

验收：两个寄售对象删除手动 ``detail`` 后，详情仍由后端派生
字段分区 / 控件 / 状态徽标 / 按钮；显式 detail 不被覆盖。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.ui_view_derivation import derive_detail, ensure_detail


def _obj(object_id):
    from meta.core.models import registry
    obj = registry.get(object_id)
    assert obj is not None, object_id
    return obj


def _all_field_ids(detail):
    return [fid for facet in detail['facets'] for fid in facet['fields']]


def test_site_detail_derived_from_form_sections():
    obj = _obj('customer_consignment_site')
    detail = derive_detail(obj)
    titles = [facet['title'] for facet in detail['facets']]
    # 分区标题以对象声明的 form.sections 为真源（模板演进不用改测试）
    sections = [s.title for s in (obj.ui_view_config.form.sections or [])]
    assert titles[:len(sections)] == sections
    assert '审计信息' in titles  # 审计字段单独分区，不由 form 声明

    fields = set(_all_field_ids(detail))
    assert {'code', 'org_id', 'customer_account_id', 'location_id',
            'is_active', 'effective_from', 'effective_to',
            'remark'} <= fields

    basic = detail['facets'][0]
    meta_map = {item['key']: item for item in basic['fields_meta']}
    assert meta_map['is_active']['widget'] == 'switch'
    assert meta_map['customer_account_id']['widget'] == 'select'

    assert detail['actions'] == []
    assert 'status' not in detail  # 地点映射无状态机


def test_consumption_detail_derived_actions_and_status():
    detail = derive_detail(_obj('customer_consignment_consumption'))
    actions = {item['id']: item for item in detail['actions']}
    assert actions['generate_invoice']['action'] == \
        'customer_invoice.create_from_consumption'
    assert actions['generate_invoice']['visible_when'] == \
        "status == 'confirmed'"

    assert detail['status']['field'] == 'status'
    assert [opt['value'] for opt in detail['status']['options']] == \
        ['draft', 'confirmed', 'reversed']

    fields = set(_all_field_ids(detail))
    assert {'consumption_no', 'customer_account_id', 'site_id', 'total_qty',
            'total_amount', 'remark'} <= fields


def test_ensure_detail_keeps_explicit():
    obj = _obj('customer_consignment_site')
    explicit = {'detail': {'facets': [{'title': '自定义', 'fields': ['code']}]}}
    merged = ensure_detail(explicit, obj)
    assert merged['detail']['facets'][0]['title'] == '自定义'


def test_ensure_detail_fills_missing():
    obj = _obj('customer_consignment_site')
    merged = ensure_detail({}, obj)
    assert merged['detail']['facets']
    assert merged['detail']['title'] == obj.name
