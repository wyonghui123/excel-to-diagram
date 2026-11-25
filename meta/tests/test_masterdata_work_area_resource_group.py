# -*- coding: utf-8 -*-
"""主数据 · 作业区工作中心 work_area_resource_groups（2026-11-24）

依据: docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md
      §4.10.1 工作中心并入统一资源模型（C1 裁决）
      §4.10.2 work_area_resource_groups / MD-29 同仓 / MD-32 只挂叶子

口径:
  - 工作中心 = resource_group.group_kind='work_center'，不建独立 work_center 表
  - 只允许挂叶子工作中心，父节点产能读时汇总
  - 工作中心声明了 location_id 时，其派生仓库必须等于 work_area.warehouse_id
"""
import os
import sys

import pytest
import yaml

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
sys.path.insert(0, _PROJECT_ROOT)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')

pytestmark = pytest.mark.unit


def _load(bo_id):
    with open(os.path.join(_SCHEMA_DIR, bo_id + '.yaml'), 'r',
              encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


# ────────────────────────────────────────
# 声明层
# ────────────────────────────────────────
def test_schema_declared():
    schema = _load('work_area_resource_group')
    assert schema['table_name'] == 'work_area_resource_groups'
    assert schema['hierarchy']['parent_field'] == 'work_area_id'
    assert schema['semantics']['category'] == 'auxiliary'

    fields = {item['id'] for item in schema['fields']}
    assert {'id', 'work_area_id', 'resource_group_id',
            'created_at', 'updated_at'} == fields

    assert _field(schema, 'work_area_id')['required'] is True
    assert _field(schema, 'resource_group_id')['required'] is True


def test_indexes_and_relations():
    schema = _load('work_area_resource_group')
    indexes = {item['name']: item for item in schema['indexes']}

    assert indexes['uq_work_area_resource_group']['unique'] is True
    assert indexes['uq_work_area_resource_group']['fields'] == [
        'work_area_id', 'resource_group_id']
    assert indexes['idx_war_group_resource_group']['fields'] == [
        'resource_group_id']

    targets = {item['target'] for item in schema['relations']}
    assert {'work_area', 'resource_group'} == targets


def test_guards_declared():
    schema = _load('work_area_resource_group')
    guards = {item['name']: item for item in schema['guards']}
    assert set(guards) == {
        'work_area_resource_group_is_leaf_work_center',
        'work_area_resource_group_same_warehouse',
    }
    for guard in guards.values():
        assert 'crud_create' in guard['actions']
        assert 'crud_update' in guard['actions']


def test_guard_registered():
    """守卫必须在 registry 中注册，否则 schema 校验会失败。"""
    from meta.core import guard_registry  # noqa: F401
    from meta.core.guard_registry import GUARDS

    for name in ('work_area_resource_group_is_leaf_work_center',
                 'work_area_resource_group_same_warehouse'):
        assert name in GUARDS


def test_ui_three_layers():
    schema = _load('work_area_resource_group')
    ui = schema['ui_view_config']
    assert ui['skip_auto_menu'] is True
    assert set(['list', 'form', 'detail']).issubset(ui)

    column = ui['list']['columns'][0]
    assert column['field'] == 'resource_group_id'
    assert column['render_as'] == 'association'
    assert column['target_type'] == 'resource_group'


# ────────────────────────────────────────
# C1 / C2 裁决层
# ────────────────────────────────────────
def test_no_standalone_work_center_schema():
    """C1：不建独立 work_center 表，工作中心由 resource_group 承载。"""
    assert not os.path.exists(os.path.join(_SCHEMA_DIR, 'work_center.yaml'))

    group = _load('resource_group')
    assert group['table_name'] == 'resource_groups'
    assert '工作中心' in group['description'] or \
        '工作中心' in (group.get('semantics', {}).get('aliases') or [])


def test_task_has_executor_resource_id():
    """C2：任务执行人可关联资源主数据（弱引用，不建外键）。"""
    task = _load('task')
    field = _field(task, 'executor_resource_id')
    assert field is not None
    assert field['type'] == 'integer'
    assert field.get('nullable') is True

    relation_sources = {item['source_field']
                        for item in task.get('relations') or []}
    assert 'executor_resource_id' not in relation_sources
