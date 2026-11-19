# -*- coding: utf-8 -*-
"""[State Semantics 2026-11-17] 状态机语义 lint。

断言（spec §7.2）：
1. 状态值 snake_case（work_order Title Case 存量豁免，布尔状态对象豁免）。
2. 每条规则必须有 name 与 ui_hints.label。
3. 同一 (state_field, from, to) 不重复；同边多动作属双事实，撤回等审批轴动作
   不得声明为状态边（D-SU-18）。
4. 无不可达状态；终态无出边（posted→reversed 例外）。
5. action_ref 覆盖率 100%。
6. action_ref 必须有声明来源（标准动作 id 或 <object>:<verb>，verb 在
   _transition_actions.yaml 登记），且前缀不得跨对象复制。
"""
import re

import pytest

from meta.core.models import RuleType, registry

STATE_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')
# D-SU-06：work_order 存量 Title Case 状态值不迁移，仅此对象豁免大小写。
EXEMPT_STATE_CASE = {'work_order'}
BOOLEAN_STATE_VALUES = {'True', 'False', 'true', 'false', '1', '0'}
# D-SU-14：布尔状态仅允许存量主数据对象；单据对象必须使用 status 枚举。
BOOLEAN_STATE_OBJECTS = {
    'change_subscription',  # enabled：订阅启停
    'permission_set',       # is_active：权限集启停
    'product',              # is_active：物料启停
    'version',              # is_current：当前版本切换
}
# §3.2：posted 是终态但允许唯一出边 reverse。
TERMINAL_OUTBOUND_ALLOWED = {('posted', 'reversed')}


@pytest.fixture(scope='module', autouse=True)
def _loaded_schemas():
    from meta.tests.conftest import get_shared_app
    get_shared_app()


def _rule_type(rule):
    rule_type = getattr(rule, 'rule_type', '')
    return str(getattr(rule_type, 'value', rule_type))


def _state_rules(obj):
    return [r for r in getattr(obj, 'rules', None) or []
            if _rule_type(r) == RuleType.STATE_TRANSITION.value]


def _state_objects():
    pairs = []
    for obj in registry.get_all().values():
        rules = _state_rules(obj)
        if rules:
            pairs.append((obj, rules))
    return pairs


def _declared_states(obj, state_field):
    """状态字段的取值：优先字段 enum_values，其次对象级 states。"""
    for field in getattr(obj, 'fields', None) or []:
        if field.id == state_field:
            values = [str(item.get('value')) for item in
                      (getattr(field, 'enum_values', None) or [])
                      if item.get('value') is not None]
            if values:
                return values
            break
    return [str(getattr(state, 'code', '')) for state in
            (getattr(obj, 'states', None) or []) if getattr(state, 'code', '')]


def _initial_states(obj, state_field):
    initial = set()
    for field in getattr(obj, 'fields', None) or []:
        if field.id != state_field:
            continue
        for item in getattr(field, 'enum_values', None) or []:
            if item.get('is_initial') or item.get('category') == 'initial':
                initial.add(str(item.get('value')))
    for state in getattr(obj, 'states', None) or []:
        if getattr(state, 'category', '') == 'initial':
            initial.add(str(state.code))
    initial.add('draft')
    return initial


def _terminal_states(obj):
    terminal = set()
    for state in getattr(obj, 'states', None) or []:
        if getattr(state, 'category', '') == 'terminal':
            terminal.add(str(state.code))
    # §3.2 保留字终态；posted 通过 TERMINAL_OUTBOUND_ALLOWED 放行 reverse。
    terminal |= {'closed', 'cancelled', 'reversed', 'posted'}
    return terminal


def _is_boolean_object(obj, states):
    return (obj.id in BOOLEAN_STATE_OBJECTS and bool(states)
            and set(states) <= BOOLEAN_STATE_VALUES)


def test_state_values_are_snake_case():
    violations = []
    for obj, rules in _state_objects():
        if obj.id in EXEMPT_STATE_CASE:
            continue
        for state_field in {r.state_field for r in rules}:
            states = _declared_states(obj, state_field)
            if not states:
                continue
            if _is_boolean_object(obj, states):
                continue
            if set(states) <= BOOLEAN_STATE_VALUES:
                violations.append(
                    f'{obj.id}.{state_field}: 布尔状态仅限主数据豁免对象 '
                    f'{sorted(BOOLEAN_STATE_OBJECTS)}')
                continue
            bad = [s for s in states if not STATE_PATTERN.match(s)]
            if bad:
                violations.append(f'{obj.id}.{state_field}: {bad}')
    assert not violations, (
        '状态值必须为 snake_case 小写（豁免对象：'
        f'{sorted(EXEMPT_STATE_CASE)}）:\n' + '\n'.join(violations))


def test_rules_have_name_and_label():
    violations = []
    for obj, rules in _state_objects():
        for rule in rules:
            label = getattr(getattr(rule, 'ui_hints', None), 'label', '') or ''
            if not str(getattr(rule, 'name', '') or '').strip():
                violations.append(f'{obj.id}.{rule.id}: 缺 name')
            if not str(label).strip():
                violations.append(f'{obj.id}.{rule.id}: 缺 ui_hints.label')
    assert not violations, (
        '每条状态规则必须有 name 与 ui_hints.label:\n' + '\n'.join(violations))


def test_no_duplicate_edges():
    violations = []
    for obj, rules in _state_objects():
        seen = {}
        for rule in rules:
            from_states = [str(s) for s in (getattr(rule, 'from_states', None) or [])] or ['*']
            for from_state in from_states:
                key = (rule.state_field, from_state, rule.to_state)
                if key in seen:
                    violations.append(
                        f'{obj.id}: {key} 重复（{seen[key]} / {rule.id}）')
                else:
                    seen[key] = rule.id
    assert not violations, (
        '同一 (state_field, from, to) 不得重复声明；'
        '同边多动作请把审批轴动作留在服务层（D-SU-18）:\n'
        + '\n'.join(violations))


def test_states_reachable_and_terminal_closed():
    violations = []
    for obj, rules in _state_objects():
        fields = {r.state_field for r in rules}
        for state_field in fields:
            states = _declared_states(obj, state_field)
            if not states or _is_boolean_object(obj, states):
                continue
            reachable = _initial_states(obj, state_field)
            for rule in rules:
                if rule.state_field == state_field:
                    reachable.add(str(rule.to_state))
            unreachable = [s for s in states if s not in reachable]
            if unreachable:
                violations.append(f'{obj.id}.{state_field}: 不可达状态 {unreachable}')

            terminal = _terminal_states(obj)
            for rule in rules:
                if rule.state_field != state_field:
                    continue
                for from_state in getattr(rule, 'from_states', None) or []:
                    from_state = str(from_state)
                    if (from_state in terminal
                            and (from_state, str(rule.to_state)) not in TERMINAL_OUTBOUND_ALLOWED):
                        violations.append(
                            f'{obj.id}: 终态 {from_state} 存在出边 → {rule.to_state}'
                            f'（{rule.id}）')
    assert not violations, (
        '状态可达性与终态不可逆检查失败:\n' + '\n'.join(violations))


def test_action_ref_coverage():
    violations = []
    for obj, rules in _state_objects():
        for rule in rules:
            if not str(getattr(rule, 'action_ref', '') or '').strip():
                violations.append(f'{obj.id}.{rule.id}')
    assert not violations, (
        f'action_ref 覆盖率必须 100%，缺失 {len(violations)} 条:\n'
        + '\n'.join(violations))


def _load_ids(filename, key):
    from pathlib import Path
    import yaml
    path = Path(__file__).resolve().parents[1] / 'schemas' / filename
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    return {str(item['id'] if isinstance(item, dict) else item)
            for item in data.get(key) or []}


def test_action_ref_declared():
    """[D-SU-19] action_ref 必须有声明来源，且不得跨对象复制。

    合法形态只有两种：
      · 标准动作 id（_standard_actions.yaml）
      · <object>:<verb>，object 等于规则所属对象 id，verb 在
        _transition_actions.yaml 的 transition_verbs 中声明。
    """
    standard_ids = _load_ids('_standard_actions.yaml', 'standard_actions')
    verbs = _load_ids('_transition_actions.yaml', 'transition_verbs')
    violations = []
    for obj, rules in _state_objects():
        for rule in rules:
            ref = str(getattr(rule, 'action_ref', '') or '').strip()
            if ref in standard_ids:
                continue
            prefix, sep, verb = ref.partition(':')
            if not sep:
                violations.append(
                    f'{obj.id}.{rule.id}: {ref!r} 既非标准动作 id，也不是 <object>:<verb>')
            elif prefix != obj.id:
                violations.append(
                    f'{obj.id}.{rule.id}: {ref!r} 前缀与所属对象 {obj.id!r} 不一致')
            elif verb not in verbs:
                violations.append(
                    f'{obj.id}.{rule.id}: {ref!r} 的 verb {verb!r} 未在 '
                    f'_transition_actions.yaml 声明')
    assert not violations, (
        'action_ref 声明来源校验失败（先在词表登记 verb，再写进 rules）:\n'
        + '\n'.join(violations))
