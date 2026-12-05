# -*- coding: utf-8 -*-
"""供应商生命周期对象模型 PR-1 声明测试（spec v0.7 TC-MD-001/003/005/007）。

覆盖：
  1. TC-MD-001 声明门禁：本域 7 个 YAML 0 错误，消费者登记 0 缺失；
  2. TC-MD-003 流程类型种子：6 类、编号唯一、唯一默认类型；
  3. TC-MD-005 枚举初值：每个枚举字段至多一个 is_initial，status 恰有一个；
  4. TC-MD-007 视图配置：list/form/detail 可渲染；资格投影只读。
"""
from pathlib import Path

import yaml

from meta.core.yaml_loader import get_yaml_schema_dir
from meta.tools.declaration_gate import collect_consumer_errors, collect_errors

SCHEMA_DIR = Path(get_yaml_schema_dir())

OBJECT_FILES = (
    'supplier_lifecycle_process.yaml',
    'supplier_process_participant.yaml',
    'supplier_form_template.yaml',
    'supplier_form_template_version.yaml',
    'supplier_form_response.yaml',
    'supplier_form_answer.yaml',
    'supplier_qualification.yaml',
)


def _load(name):
    with (SCHEMA_DIR / name).open(encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def test_tc_md_001_declaration_gate_clean_for_supplier_objects():
    errors = [item for item in collect_errors(str(SCHEMA_DIR))
              if item[0] in OBJECT_FILES]
    assert errors == [], errors
    assert collect_consumer_errors() == []


def test_tc_md_003_process_seed_types():
    data = _load('supplier_lifecycle_process.yaml')
    types = data['seeds']['types']
    numberings = {item['code'] for item in data['seeds']['numbering']}

    assert len(types) == 6
    assert len({item['code'] for item in types}) == 6
    assert sum(1 for item in types if item.get('is_default')) == 1
    # 每个类型独立编号序列，且与 seeds.numbering 一一对应
    assert {item['numbering'] for item in types} == numberings
    assert len(numberings) == 6


def test_tc_md_005_enum_initial_values():
    for name in OBJECT_FILES:
        data = _load(name)
        for field in data.get('fields') or []:
            values = field.get('enum_values') or []
            initials = [item for item in values if item.get('is_initial')]
            assert len(initials) <= 1, (name, field['id'], initials)
            if field['id'] == 'status':
                assert len(initials) == 1, (name, field['id'])


def test_tc_md_007_ui_view_config_renderable():
    for name in OBJECT_FILES:
        ui = _load(name).get('ui_view_config') or {}
        for key in ('list', 'form', 'detail'):
            assert key in ui, (name, key)
        assert ui['list'].get('columns'), name
        assert ui['form'].get('sections'), name
        assert ui['detail'].get('tabs') or ui['detail'].get('sections'), name


def test_tc_md_007_qualification_projection_is_read_only():
    data = _load('supplier_qualification.yaml')
    assert data.get('generic_api_mode') == 'read_only'
    assert not data.get('transitions')
    assert data['ui_view_config']['form']['readonly'] is True
    assert data['ui_view_config']['detail']['tabs'][0]['readonly'] is True