# -*- coding: utf-8 -*-
"""[C9 2026-11-21] TP-25：detail 派生首批 10 个「仅 list」对象抽样。

验收口径：
  1. 10 个高频单据头对象在未声明 ``detail`` 时，后端派生成功且分区非空；
  2. 派生字段集合覆盖 list 列（含业务主键）+ 状态字段；
  3. 显式 ``detail`` 不被派生覆盖。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.ui_view_derivation import derive_detail, ensure_detail

#: 首批抽样：高频单据头，且当前只声明了 list 视图、无显式 detail
SAMPLE_OBJECTS = (
    'purchase_order',
    'receipt',
    'purchase_contract',
    'sales_contract',
    'transfer_order',
    'demand_allocation',
    'delivery_ledger',
    'consignment_settlement',
    'customer_consignment_consumption',
    'customer_consignment_site',
)


def _obj(object_id):
    from meta.core.models import registry
    obj = registry.get(object_id)
    assert obj is not None, object_id
    return obj


def _covered(detail):
    return {fid for facet in detail['facets'] for fid in facet['fields']}


@pytest.mark.parametrize('object_id', SAMPLE_OBJECTS)
def test_derived_detail_covers_list_and_status(object_id):
    obj = _obj(object_id)
    detail = derive_detail(obj)

    assert detail['facets'], '%s 派生分区为空' % object_id

    columns = [c.key for c in (obj.ui_view_config.list.columns or [])]
    assert columns, '%s 缺少 list 列' % object_id
    assert set(columns) <= _covered(detail), (
        '%s 派生 detail 未覆盖 list 列: %s'
        % (object_id, sorted(set(columns) - _covered(detail))))

    field_ids = {f.id for f in (obj.fields or [])}
    if 'status' in field_ids:
        assert 'status' in _covered(detail), '%s 派生 detail 缺少状态字段' % object_id


@pytest.mark.parametrize('object_id', SAMPLE_OBJECTS)
def test_ensure_detail_derives_when_missing(object_id):
    obj = _obj(object_id)
    merged = ensure_detail({}, obj)
    assert merged['detail']['facets']


def test_ensure_detail_keeps_explicit_sample():
    obj = _obj(SAMPLE_OBJECTS[0])
    explicit = {
        'detail': {
            'facets': [{'title': '自定义分区', 'fields': ['id']}],
        },
    }
    merged = ensure_detail(explicit, obj)
    assert merged['detail']['facets'][0]['title'] == '自定义分区'
    assert merged['detail']['facets'] == explicit['detail']['facets']
