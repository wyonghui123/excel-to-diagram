# -*- coding: utf-8 -*-
"""equipment.equipment_kind 兼容性（P2 §3.4）。

口径：
  · equipment_kind 可空，仅作分类 / 筛选 / 适配器路由，不参与状态机；
  · asset_class='PRODUCTION' 未填 equipment_kind 只提示「建议填写」，不构成必填，不得拒绝；
  · 枚举 11 值与迁移播种一致，非法值不在加载结果中。
"""

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_SCHEMA_PATH = Path(__file__).resolve().parents[2] / 'schemas' / 'equipment.yaml'

EXPECTED_VALUES = [
    'CONVEYOR', 'ASRS', 'SHUTTLE', 'SORTER', 'LIFT', 'AGV_AMR',
    'AUTOSTORE', 'ROBOT', 'INSPECTION', 'PACKAGING', 'OTHER',
]


def _schema():
    with open(_SCHEMA_PATH, encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _guard_text(schema):
    """收集 guards / validations 声明文本，用于确认无 equipment_kind 硬约束。"""
    parts = []
    for key in ('guards', 'validations'):
        for item in schema.get(key) or []:
            if isinstance(item, dict):
                parts.append(' '.join(str(v) for v in item.values()))
            else:
                parts.append(str(item))
    return ' '.join(parts)


def test_equipment_kind_is_nullable_hint_only():
    """asset_class='PRODUCTION' 未填 equipment_kind：只提示，不进入必填拒绝。"""
    schema = _schema()
    field = _field(schema, 'equipment_kind')

    assert field is not None
    assert field['db_column'] == 'equipment_kind'
    assert field['type'] == 'string'
    assert field.get('nullable') is True
    assert not field.get('required')
    # 提示落在描述里（UI 帮助文案），不是校验规则
    assert '建议填写' in field.get('description', '')
    assert field['value_help']['source']['enum_type_id'] == 'equipment_kind'

    # 字段级必填集合：asset_class 必填，equipment_kind 不在其中（不会被拒）
    required_ids = {f['id'] for f in schema['fields'] if f.get('required')}
    assert 'asset_class' in required_ids
    assert 'equipment_kind' not in required_ids

    # 守卫层也不得对 equipment_kind 施加硬约束
    assert 'equipment_kind' not in _guard_text(schema)


def test_equipment_kind_enum_matches_migration_seed():
    """枚举值加载校验：YAML 声明 11 值，与 v415 播种常量一致。"""
    schema = _schema()
    field = _field(schema, 'equipment_kind')
    yaml_values = [item['value'] for item in field.get('enum_values') or []]

    assert yaml_values == EXPECTED_VALUES
    assert len(yaml_values) == len(set(yaml_values)) == 11

    from meta.migrations import v415__device_integration_p2 as v415

    assert v415.EQUIPMENT_KIND_ENUM == 'equipment_kind'
    assert [code for code, _ in v415.EQUIPMENT_KIND_VALUES] == yaml_values


def test_equipment_kind_invalid_value_not_loadable():
    """枚举加载结果只含 11 个合法值，非法值（含 asset_class 值）不可用。"""
    schema = _schema()
    field = _field(schema, 'equipment_kind')
    loaded = {item['value'] for item in field.get('enum_values') or []}

    assert {'ROBOT', 'INSPECTION', 'PACKAGING'} <= loaded
    # 设备类别值不是设备类型值
    assert 'PRODUCTION' not in loaded
    assert 'PRODUCTION_LINE' not in loaded