# -*- coding: utf-8 -*-
"""P0-8a 设备资产契约测试（plan §13.10.4 T9）。

四条契约（对应 spec §13.1 / §13.10）：
  1. 13 个投影/派生字段声明 `semantics.readonly_always: true`，业务侧不可写；
  2. 拆卡幂等 2 条唯一索引：`(source_receipt_line_id, card_seq)`、
     `(source_inventory_txn_id, card_seq)`；
  3. 生命周期动作在 `action_runtime:` 全量声明，handler 可解析；
  4. 状态枚举逐值声明 `category`，终态落在 `inactive`。

口径：只读 YAML 声明与声明加载器，不连 DB、不加载 MetaObject（避免依赖迁移）。
"""

from pathlib import Path

import pytest
import yaml

from meta.core.action_runtime_loader import load_declarations, resolve_handler

SCHEMA_PATH = Path(__file__).resolve().parents[3] / 'schemas' / 'equipment.yaml'

#: 13 个只读字段（投影 / 派生 / 事实回写，只由 AssetLifecycleService 写）
READONLY_FIELDS = {
    'lifecycle_status',
    'operational_status',
    'location_id',
    'acquisition_cost',
    'low_value_flag',
    'capitalization_status',
    'capitalized_cost',
    'capitalization_date',
    'card_seq',
    'retirement_ref',
    'retired_at',
    'commission_date',
    'retirement_date',
}

#: 拆卡幂等唯一索引（P0-8a 新增的 2 条）
CARD_IDEMPOTENT_INDEXES = {
    'uk_equipment_receipt_card': ['source_receipt_line_id', 'card_seq'],
    'uk_equipment_issue_card': ['source_inventory_txn_id', 'card_seq'],
}

#: 生命周期动作（建卡 2 个入口 + 安装/拆卸/投运/资本化/冲销/退役）
ACTION_REFS = {
    'equipment.create_from_receipt',
    'equipment.create_from_inventory_issue',
    'equipment.install',
    'equipment.dismantle',
    'equipment.commission',
    'equipment.capitalize',
    'equipment.reverse_capitalization',
    'equipment.retire',
}

#: 必须逐值声明 category 的状态枚举
CATEGORIZED_ENUMS = ('lifecycle_status', 'capitalization_status', 'source_type')


@pytest.fixture(scope='module')
def raw():
    return yaml.safe_load(SCHEMA_PATH.read_text(encoding='utf-8')) or {}


def _fields(raw):
    return {field['id']: field for field in raw.get('fields') or []}


def _enum_values(raw, field_id):
    return _fields(raw)[field_id].get('enum_values') or []


def test_readonly_fields_are_exactly_thirteen(raw):
    fields = _fields(raw)
    actual = {
        field_id for field_id, field in fields.items()
        if (field.get('semantics') or {}).get('readonly_always') is True
    }
    assert actual == READONLY_FIELDS


def test_required_readonly_fields_have_defaults(raw):
    """只读字段若 required，必须声明默认值：创建口剥离传值后由默认值兜底。

    否则（B1 拦截生效后）创建必然缺值失败；结构父键应改用
    `parent_key` / `context_field` 豁免，而不是 required。
    """
    fields = _fields(raw)
    missing = [
        field_id for field_id in READONLY_FIELDS
        if fields[field_id].get('required') is True
        and fields[field_id].get('default') is None
    ]
    assert missing == []


def test_card_idempotency_unique_indexes(raw):
    indexes = {index['name']: index for index in raw.get('indexes') or []}
    fields = _fields(raw)

    for name, columns in CARD_IDEMPOTENT_INDEXES.items():
        assert name in indexes, name
        index = indexes[name]
        assert index.get('unique') is True, name
        assert index.get('fields') == columns, name
        for column in columns:
            assert column in fields, (name, column)

    # 拆卡序号必须只读，且两条索引共用同一序号列
    assert (fields['card_seq'].get('semantics') or {}).get('readonly_always') is True


def test_action_runtime_declares_all_lifecycle_actions():
    declarations = [item for item in load_declarations()
                    if item.object_type == 'equipment']
    # [MES P1] 设备停机/复产挂在 equipment_downtime_actions，不属生命周期动作集
    lifecycle = [
        item for item in declarations
        if item.handler_ref.startswith('meta.services.asset_lifecycle_actions:')
    ]
    assert {item.action_ref for item in lifecycle} == ACTION_REFS
    assert {
        item.action_ref for item in declarations
        if item.handler_ref.startswith('meta.services.equipment_downtime_actions:')
    } == {'equipment.open_downtime', 'equipment.close_downtime'}

    for declaration in lifecycle:
        kwargs = declaration.kwargs
        assert kwargs.get('permission_required', '').startswith('equipment:'), \
            declaration.action_ref
        assert kwargs.get('governance') == 'audit', declaration.action_ref
        assert isinstance(kwargs.get('idempotent'), bool), declaration.action_ref
        assert callable(resolve_handler(declaration.handler_ref)), \
            declaration.action_ref
        schema = kwargs.get('input_schema') or {}
        assert schema.get('type') == 'object', declaration.action_ref
        assert declaration.handler_ref.startswith(
            'meta.services.asset_lifecycle_actions:'), declaration.action_ref

    install = next(item for item in lifecycle
                   if item.action_ref == 'equipment.install')
    assert install.kwargs['input_schema'].get('required') == [
        'equipment_id', 'location_id']


def test_enum_values_declare_category(raw):
    for field_id in CATEGORIZED_ENUMS:
        values = _enum_values(raw, field_id)
        assert values, field_id
        for value in values:
            assert str(value.get('category') or '').strip(), (field_id,
                                                              value.get('value'))


def test_detail_actions_declare_lifecycle_buttons(raw):
    """T12：详情页生命周期按钮组由 detail.actions 声明，权限复用 equipment:update。"""
    detail = (raw.get('ui_view_config') or {}).get('detail') or {}
    actions = detail.get('actions') or []
    by_id = {}
    for item in actions:
        assert isinstance(item, dict) and item.get('action'), item
        assert item['action'] in ACTION_REFS, item['action']
        assert item.get('label'), item['action']
        assert item.get('permission') == 'equipment:update', item['action']
        for field in item.get('input_fields') or []:
            assert field.get('field'), (item['action'], field)
            assert field.get('label'), (item['action'], field)
        by_id[item['action']] = item

    # 6 个手工触发生命周期动作（建卡 2 个入口由收货/领用事件触发，不做按钮）
    assert set(by_id) == {
        'equipment.install',
        'equipment.dismantle',
        'equipment.commission',
        'equipment.capitalize',
        'equipment.reverse_capitalization',
        'equipment.retire',
    }
    # 安装必须要求位置；冲销必须要求原因
    install_fields = {f['field']: f for f in by_id['equipment.install']['input_fields']}
    assert install_fields['location_id'].get('required') is True
    reverse_fields = {
        f['field']: f for f in by_id['equipment.reverse_capitalization']['input_fields']
    }
    assert reverse_fields['reason'].get('required') is True


def test_financial_link_child_section_declared(raw):
    """T12：详情页声明「财务关联」子表页签，只读展示 asset_financial_link。"""
    sections = (raw.get('ui_view_config') or {}).get('child_sections') or []
    targets = {section.get('child_object'): section for section in sections}
    assert 'asset_financial_link' in targets
    section = targets['asset_financial_link']
    assert section.get('title') == '财务关联'
    assert section.get('display') == 'tab'
    assert section.get('useMetaList') is True
    assert section.get('enableAutoCrud') is False


def test_lifecycle_terminal_states_are_inactive(raw):
    lifecycle = {value['value']: value.get('category')
                 for value in _enum_values(raw, 'lifecycle_status')}
    assert lifecycle['DRAFT'] == 'draft'
    assert lifecycle['IN_STOCK'] == 'active'
    assert lifecycle['INSTALLED'] == 'active'
    assert lifecycle['IN_SERVICE'] == 'active'
    assert lifecycle['RETIRED'] == 'inactive'
    assert lifecycle['SCRAPPED'] == 'inactive'

    capitalization = {value['value']: value.get('category')
                      for value in _enum_values(raw, 'capitalization_status')}
    assert capitalization['NOT_CAPITALIZED'] == 'draft'
    assert capitalization['CAPITALIZED'] == 'active'
    assert capitalization['REVERSED'] == 'inactive'
