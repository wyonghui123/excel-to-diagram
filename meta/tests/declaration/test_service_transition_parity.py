# -*- coding: utf-8 -*-
"""服务内迁移表与 BO 声明的一致性守卫（spec-bo-generalization-p8 §10.4 M3）。

M1 核验结论：仅 rebate_contract / task_group 两处服务内 TRANSITIONS 与
YAML ``transitions:`` 重复。本文件只断言二者逐条一致（防分叉），
不改生产代码、不做迁移。
"""
import pytest

from meta.core.declaration_loader import load_declaration
from meta.services import rebate_contract_service as rebate
from meta.services import task_group_service as task_group

pytestmark = pytest.mark.unit


def _yaml_transitions(object_type):
    data = load_declaration(object_type) or {}
    return {
        str(item.get('action')): (
            frozenset(item.get('from') or ()), str(item.get('to')))
        for item in (data.get('transitions') or ())
    }


def test_rebate_contract_service_matches_yaml():
    declared = _yaml_transitions('rebate_contract')
    assert set(declared) == set(rebate.TRANSITIONS)
    for action, (from_states, to_state) in declared.items():
        allowed, target, _stamp_field = rebate.TRANSITIONS[action]
        assert frozenset(allowed) == from_states, action
        assert target == to_state, action


def test_rebate_contract_rules_subset_of_transitions():
    """rules 是 state_machine_loader 的真源；每条 transition（含 expire 系统动作）均有对应规则。"""
    data = load_declaration('rebate_contract') or {}
    declared = _yaml_transitions('rebate_contract')
    actions = set()
    for rule in (data.get('rules') or ()):
        if str(rule.get('type') or '') != 'state_transition':
            continue
        action = str(rule.get('action_ref') or '').split(':')[-1]
        actions.add(action)
        assert action in declared, action
        assert frozenset(rule.get('from_states') or ()) == declared[action][0], action
        assert str(rule.get('to_state')) == declared[action][1], action
    assert 'expire' in declared and 'expire' in actions
    assert actions == set(declared)


def test_task_group_service_matches_yaml():
    declared = _yaml_transitions('task_group')
    prefix = 'task_group_'
    normalized = {
        action[len(prefix):] if action.startswith(prefix) else action: states
        for action, states in declared.items()
    }
    assert set(normalized) == set(task_group.TRANSITIONS)
    for action, (from_states, to_state) in normalized.items():
        allowed, target = task_group.TRANSITIONS[action]
        assert frozenset(allowed) == from_states, action
        assert target == to_state, action