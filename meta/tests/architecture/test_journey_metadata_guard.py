# -*- coding: utf-8 -*-
"""[PTOM J0 2026-12-25] journey / journey_task 状态机元数据守卫。

口径（spec-platform-task-case-workflow-model-2026-12-24 §15.2.4 / §16.3.2）：
  1. rules[state_transition] 与 transitions 边集一一对应（动作 / 源状态 / 目标状态）；
  2. transitions 引用的状态必须在 states 目录内，终态不得有出边；
  3. transitions[].guards 必须在 guard_registry 注册（fail-closed）；
  4. journey_task.task_code 标准码表 = 9 值（受控字典，DB 不生成 CHECK）。
"""
from pathlib import Path

import pytest
import yaml

from meta.core import guard_registry
from meta.core.transition_engine import find_transition

pytestmark = pytest.mark.unit

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'


def _load(object_id):
    path = _SCHEMA_DIR / ('%s.yaml' % object_id)
    return yaml.safe_load(path.read_text(encoding='utf-8')) or {}


def _rule_edges(data):
    edges = set()
    for rule in data.get('rules') or []:
        if str(rule.get('type') or '') != 'state_transition':
            continue
        action = str(rule.get('action_ref') or '').rsplit(':', 1)[-1]
        for from_state in rule.get('from_states') or []:
            edges.add((action, str(from_state), str(rule.get('to_state'))))
    return edges


def _transition_edges(data):
    edges = set()
    for item in data.get('transitions') or []:
        for from_state in item.get('from') or []:
            edges.add((str(item.get('action')), str(from_state),
                       str(item.get('to'))))
    return edges


@pytest.mark.parametrize('object_id', ['journey', 'journey_task'])
def test_rules_and_transitions_edge_parity(object_id):
    data = _load(object_id)
    assert _rule_edges(data) == _transition_edges(data)


@pytest.mark.parametrize('object_id', ['journey', 'journey_task'])
def test_transitions_states_and_terminal_shape(object_id):
    data = _load(object_id)
    states = {str(item['code']): str(item.get('category') or '')
              for item in data.get('states') or []}
    for item in data.get('transitions') or []:
        assert item.get('action'), '%s transition 缺少 action' % object_id
        for from_state in item.get('from') or []:
            assert str(from_state) in states, (
                '%s 源状态 %s 未在 states 声明' % (object_id, from_state))
            assert states[str(from_state)] != 'terminal', (
                '%s 终态 %s 不允许出边' % (object_id, from_state))
        assert str(item.get('to')) in states, (
            '%s 目标状态 %s 未在 states 声明' % (object_id, item.get('to')))


@pytest.mark.parametrize('object_id', ['journey', 'journey_task'])
def test_declared_guards_registered(object_id):
    data = _load(object_id)
    names = guard_registry.all_names()
    for item in data.get('transitions') or []:
        for name in item.get('guards') or []:
            assert str(name) in names, (
                '%s transition %s 引用未注册守卫 %s'
                % (object_id, item.get('action'), name))
    for rule in data.get('rules') or []:
        for name in rule.get('guards') or []:
            assert str(name) in names, (
                '%s rule %s 引用未注册守卫 %s'
                % (object_id, rule.get('id'), name))


def test_journey_complete_and_force_edges():
    complete = find_transition('journey', 'draft', 'complete')
    force = find_transition('journey', 'draft', 'force_complete')
    assert complete is not None and complete.to_state == 'completed'
    assert 'blocking_tasks_clear' in complete.guards
    assert force is not None and force.to_state == 'completed'
    assert not force.guards
    for state in ('in_progress', 'on_hold'):
        edge = find_transition('journey', state, 'complete')
        assert edge is not None and edge.to_state == 'completed'
    assert find_transition('journey', 'completed', 'cancel') is None
    assert find_transition('journey', 'cancelled', 'complete') is None


def test_journey_task_complete_requires_active_journey():
    edge = find_transition('journey_task', 'pending', 'complete')
    assert edge is not None and edge.to_state == 'completed'
    assert 'journey_active' in edge.guards
    for state in ('in_progress', 'blocked'):
        assert find_transition('journey_task', state, 'complete') is not None
    assert find_transition('journey_task', 'completed', 'complete') is None
    assert find_transition('journey_task', 'cancelled', 'start') is None


def test_journey_task_standard_task_code_dictionary():
    data = _load('journey_task')
    field = next(item for item in data.get('fields') or []
                 if item.get('id') == 'task_code')
    codes = [str(item['value']) for item in field.get('enum_values') or []]
    assert codes == [
        'account_provision', 'asset_issue', 'asset_return', 'access_revoke',
        'training', 'knowledge_transfer', 'settlement',
        'qualification_archive', 'other',
    ]


# ── PTOM J3：旅程模板覆盖与码表一致 ───────────────────────────────────────

def _enum_codes(object_id, field_id):
    data = _load(object_id)
    field = next(item for item in data.get('fields') or []
                 if item.get('id') == field_id)
    return [str(item['value']) for item in field.get('enum_values') or []]


def test_journey_type_coverage_by_template_or_declared_empty():
    """journey.yaml 的 journey_type 枚举 ⊆ 模板覆盖集合（locked_empty 显式登记）。"""
    from meta.core import journey_template

    journey_types = set(_enum_codes('journey', 'journey_type'))
    covered = set(journey_template.TEMPLATE_SEEDS) | set(
        journey_template.JOURNEY_EMPTY_TYPES)
    assert journey_types <= covered, (
        'journey_type 未覆盖: %s' % sorted(journey_types - covered))
    assert not (set(journey_template.TEMPLATE_SEEDS)
                & set(journey_template.JOURNEY_EMPTY_TYPES))


def test_journey_template_task_code_subset_of_enum():
    """模板 task_code ⊆ journey_task_code 枚举；同类型内 task_code 唯一。"""
    from meta.core import journey_template

    codes = set(_enum_codes('journey_task', 'task_code'))
    for journey_type, items in journey_template.TEMPLATE_SEEDS.items():
        seen = []
        for item in items:
            code = str(item['task_code'])
            assert code in codes, (
                '模板 %s 的 task_code=%s 不在 journey_task_code 枚举'
                % (journey_type, code))
            seen.append(code)
        assert len(seen) == len(set(seen)), (
            '模板 %s 存在重复 task_code' % journey_type)
    offboarding = {str(item['task_code']): bool(item.get('is_blocking'))
                   for item in journey_template.TEMPLATE_SEEDS['offboarding']}
    assert offboarding.get('asset_return') is True
    assert offboarding.get('access_revoke') is True


def test_journey_template_item_schema_enum_consistency():
    """journey_template_item.yaml 枚举与 journey / journey_task 唯一真源一致。"""
    assert _enum_codes('journey_template_item', 'journey_type') == _enum_codes(
        'journey', 'journey_type')
    assert _enum_codes('journey_template_item', 'task_code') == _enum_codes(
        'journey_task', 'task_code')
    from meta.core import journey_enums

    enums = {item[0]: list(item[2]) for item in journey_enums.ENUMS}
    assert enums['journey_journey_type'] == _enum_codes('journey', 'journey_type')
    assert enums['journey_task_code'] == _enum_codes('journey_task', 'task_code')


def test_journey_service_no_handwritten_status_update_or_template_constants():
    """J3：journey_service 不直写 UPDATE ... SET status；模板/类型常量已删除。"""
    import re

    root = Path(__file__).resolve().parents[2]
    service_src = (root / 'services' / 'journey_service.py').read_text(
        encoding='utf-8')
    assert not re.search(r'UPDATE\s+journey(?:_tasks)?\s+SET[^;]*\bstatus\s*=',
                         service_src, re.IGNORECASE), (
        'journey_service 不得手写 UPDATE ... SET status（走 apply_state）')
    support_src = (root / 'services' / 'employee_lifecycle_support.py').read_text(
        encoding='utf-8')
    assert 'JOURNEY_TEMPLATES' not in support_src
    assert 'JOURNEY_TYPES' not in service_src
