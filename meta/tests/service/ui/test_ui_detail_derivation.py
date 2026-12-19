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


class _FakeObj:
    """最小对象桩：只提供 ui_view_config.detail 与 ui_actions（通用字段透传测试）。"""

    def __init__(self, detail=None, ui_actions=None):
        self.id = 'demo_object'
        self.name = '演示对象'
        self.fields = []
        self.states = []
        self.document_profile = None
        self.ui_view_config = {'detail': detail or {}}
        self.ui_actions = ui_actions or {}


def test_action_item_passthrough_input_fields_and_confirm():
    from meta.core.ui_view_derivation import _action_item
    item = _action_item('publish', {
        'label': '发布',
        'action': 'demo.publish',
        'permission': 'demo:publish',
        'confirm_message': '确认发布？',
        'input_fields': [
            {'field': 'effective_from', 'label': '生效日期',
             'type': 'date', 'required': True},
        ],
        'dialog': 'custom_dialog',
        'position': 'toolbar',
        'http': {'method': 'post'},
        'available_when': "status == 'draft'",
    })
    assert item['action'] == 'demo.publish'
    assert item['confirm_message'] == '确认发布？'
    assert item['dialog'] == 'custom_dialog'
    assert item['position'] == 'toolbar'
    assert item['http'] == {'method': 'post'}
    assert item['available_when'] == "status == 'draft'"
    assert item['input_fields'][0]['field'] == 'effective_from'


def test_action_item_params_alias_normalized_to_input_fields():
    from meta.core.ui_view_derivation import _action_item
    item = _action_item('end', {
        'label': '结束',
        'action': 'demo.end',
        'params': [
            {'id': 'effective_to', 'label': '结束日期',
             'type': 'string', 'required': True},
        ],
    })
    assert 'params' not in item
    assert item['input_fields'] == [{
        'field': 'effective_to', 'label': '结束日期',
        'type': 'text', 'required': True,
    }]


def test_ensure_detail_explicit_without_ui_actions_returns_same_content():
    obj = _FakeObj()
    explicit = {'detail': {
        'tabs': [{'id': 'basic', 'type': 'fields', 'fields': []}],
        'actions': [{'id': 'edit'}],
    }}
    merged = ensure_detail(explicit, obj)
    assert merged is explicit
    assert merged['detail'] == explicit['detail']


def test_ensure_detail_explicit_merges_ui_actions_incrementally():
    obj = _FakeObj(
        detail={
            'tabs': [{'id': 'basic', 'type': 'fields', 'fields': []}],
            'actions': [{'id': 'edit'},
                        {'id': 'end', 'action': 'demo.end',
                         'label': '显式结束'}],
        },
        ui_actions={
            'end': {'label': '派生结束', 'action': 'demo.end',
                    'confirm_message': '确认结束？'},
            'publish': {'label': '发布', 'action': 'demo.publish',
                        'confirm_message': '确认发布？',
                        'input_fields': [{'field': 'effective_from',
                                          'type': 'date', 'required': True}]},
        },
    )
    merged = ensure_detail(obj.ui_view_config, obj)
    assert merged is not obj.ui_view_config  # 有追加 → 返回新对象
    actions = {item.get('action') or item.get('id'): item
               for item in merged['detail']['actions']}
    assert actions['edit'] == {'id': 'edit'}
    # 已存在同名 action：不覆盖显式声明
    assert actions['demo.end']['label'] == '显式结束'
    # 追加派生动作且透传入参
    publish = actions['demo.publish']
    assert publish['label'] == '发布'
    assert publish['confirm_message'] == '确认发布？'
    assert publish['input_fields'][0]['field'] == 'effective_from'
    # 原对象未被原地修改
    assert len(obj.ui_view_config['detail']['actions']) == 2


def test_ensure_detail_keeps_explicit_tabs():
    obj = _obj('org')
    explicit = {'detail': {
        'tabs': [{'id': 'basic', 'type': 'fields', 'fields': ['code']}],
    }}
    merged = ensure_detail(explicit, obj)
    assert merged['detail']['tabs'][0]['id'] == 'basic'
    assert 'facets' not in merged['detail']
