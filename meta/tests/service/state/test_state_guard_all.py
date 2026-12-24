# -*- coding: utf-8 -*-
"""「状态机声明校验 / lint」合并测试：迁移边守卫 + 语义 lint。

合并来源：
  · test_state_machine_guard.py（通用状态迁移边校验单测，spec §7.1）
  · test_state_semantics_lint.py（状态机语义 lint，spec §7.2）
"""
import json
import re

import pytest

from meta.core.exceptions import StateMachineViolationError
from meta.core.models import RuleType, registry
from meta.core.state_machine_guard import (
    GUARD_MODE_ENV,
    check_declared_state_transition,
    resolve_guard_mode,
)


@pytest.fixture(scope='module', autouse=True)
def _loaded_schemas():
    from meta.tests.conftest import get_shared_app
    get_shared_app()


# ===========================================================================
# 来源：test_state_machine_guard.py
# ===========================================================================

def _meta(object_id):
    meta_object = registry.get(object_id)
    assert meta_object is not None, f'schema {object_id} not loaded'
    return meta_object


class _NoRuleObject:
    id = 'stub_no_rules'
    name = '无状态机对象'
    rules = []

    @staticmethod
    def requires_state_machine():
        return False


def test_sales_order_draft_to_submitted_allowed():
    check_declared_state_transition(
        _meta('sales_order'), {'status': 'draft'}, {'status': 'submitted'})


def test_sales_order_draft_to_confirmed_rejected():
    with pytest.raises(StateMachineViolationError) as exc_info:
        check_declared_state_transition(
            _meta('sales_order'), {'status': 'draft'}, {'status': 'confirmed'})

    error = exc_info.value
    assert getattr(error, 'code', '') == 'STATE_MACHINE_VIOLATION'
    detail = error.details[0]
    assert detail['rule'] == 'STATE_MACHINE_VIOLATION'
    assert detail['object_type'] == 'sales_order'
    assert detail['from_state'] == 'draft'
    assert detail['to_state'] == 'confirmed'
    assert {'submitted', 'cancelled'} <= set(detail['allowed_targets'])


def test_purchase_order_submitted_to_confirmed_allowed():
    check_declared_state_transition(
        _meta('purchase_order'), {'status': 'submitted'}, {'status': 'confirmed'})


def test_purchase_order_draft_to_closed_rejected():
    with pytest.raises(StateMachineViolationError) as exc_info:
        check_declared_state_transition(
            _meta('purchase_order'), {'status': 'draft'}, {'status': 'closed'})

    detail = exc_info.value.details[0]
    assert detail['reason'] == 'from_state_not_allowed'
    assert 'confirmed' in detail['allowed_from']


def test_work_order_new_to_in_progress_allowed():
    check_declared_state_transition(
        _meta('work_order'), {'status': 'New'}, {'status': 'In Progress'})


def test_work_order_new_to_closed_rejected():
    with pytest.raises(StateMachineViolationError):
        check_declared_state_transition(
            _meta('work_order'), {'status': 'New'}, {'status': 'Closed'})


def test_object_without_rules_is_not_checked():
    assert check_declared_state_transition(
        _NoRuleObject(), {'status': 'a'}, {'status': 'b'}) is None


def test_same_status_is_skipped():
    check_declared_state_transition(
        _meta('sales_order'), {'status': 'draft'}, {'status': 'draft'})


class _TaskMachineStub:
    """无 YAML state_transition 规则、但 requires_state_machine=True 的回落对象。"""

    id = 'task_fallback_stub'
    name = '任务'
    rules = []

    @staticmethod
    def requires_state_machine():
        return True


def test_task_fallback_rejects_illegal_transition():
    from meta.core.task_state_machine import TRANSITIONS

    assert TRANSITIONS, 'task transitions not loaded'
    old_state = 'pending' if 'pending' in TRANSITIONS else next(iter(TRANSITIONS))
    legal_targets = TRANSITIONS.get(old_state, frozenset())
    illegal_target = next(
        state for state in ('draft', 'closed', 'archived', 'unknown')
        if state not in legal_targets)

    with pytest.raises(StateMachineViolationError) as exc_info:
        check_declared_state_transition(
            _TaskMachineStub(), {'status': old_state}, {'status': illegal_target})

    detail = exc_info.value.details[0]
    assert detail['reason'] == 'task_state_machine'
    assert detail['to_state'] == illegal_target


def test_bypass_returns_violation_and_warns(caplog):
    with caplog.at_level('WARNING'):
        detail = check_declared_state_transition(
            _meta('sales_order'), {'status': 'draft'}, {'status': 'confirmed'},
            bypass=True, trace_id='t-test', actor='tester')

    assert detail is not None
    assert detail['reason'] == 'from_state_not_allowed'
    assert 'submitted' in detail['allowed_from']
    assert any(
        'state_transition_bypass' in record.getMessage()
        for record in caplog.records)


def test_guard_mode_shadow_uses_bypass(monkeypatch):
    monkeypatch.setenv(GUARD_MODE_ENV, 'shadow')
    assert resolve_guard_mode() == 'shadow'

    detail = check_declared_state_transition(
        _meta('sales_order'), {'status': 'draft'}, {'status': 'confirmed'},
        bypass=(resolve_guard_mode() == 'shadow'))
    assert detail is not None


def test_guard_mode_off(monkeypatch):
    monkeypatch.setenv(GUARD_MODE_ENV, 'off')
    assert resolve_guard_mode() == 'off'


def test_guard_mode_invalid_falls_back_to_enforce(monkeypatch):
    monkeypatch.setenv(GUARD_MODE_ENV, 'unexpected')
    assert resolve_guard_mode() == 'enforce'


def test_bo_framework_rejects_illegal_status_update(monkeypatch):
    """接线验证：BO 通用更新入口命中守卫并返回 400。"""
    from meta.core.bo_framework import BOFramework

    class _FakeDataSource:
        pass

    monkeypatch.delenv(GUARD_MODE_ENV, raising=False)
    monkeypatch.setattr(BOFramework, '_ds', lambda self: _FakeDataSource())
    monkeypatch.setattr(
        BOFramework, '_load_old_data',
        lambda self, context: setattr(
            context, 'old_data', {'id': 1, 'status': 'draft'}))

    framework = BOFramework(data_source=_FakeDataSource())
    result = framework.execute(
        'sales_order', 'crud_update', {'id': 1, 'status': 'confirmed'})

    assert result.success is False
    assert result.status_code == 400
    assert result.code == 'STATE_MACHINE_VIOLATION'
    assert result.errors and result.errors[0]['to_state'] == 'confirmed'


def _admin_headers():
    from meta.services.auth_provider import UserInfo
    from meta.services.token_service import TokenService

    user = UserInfo(
        user_id='1', username='test_user', display_name='Test User',
        email='test@example.com', roles=['admin'], permissions=['*'])
    token, _ = TokenService.create_token(user)
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
        'X-User-Id': '1',
        'X-User-Name': 'test_user',
    }


def test_api_put_rejects_illegal_status():
    """HTTP 冒烟：BO v2 更新入口返回 400 STATE_MACHINE_VIOLATION。"""
    from meta.tests.conftest import get_shared_app

    _, client = get_shared_app()
    headers = _admin_headers()
    listing = client.get(
        '/api/v2/bo/sales_order?page=1&page_size=1', headers=headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)

    payload = listing.get_json() or {}
    data = payload.get('data') if isinstance(payload.get('data'), dict) else payload
    items = data.get('items') or data.get('records') or []
    if not items:
        pytest.skip('no sales_order seed record')

    record_id = items[0].get('id')
    resp = client.put(
        f'/api/v2/bo/sales_order/{record_id}',
        data=json.dumps({'status': '__illegal__'}),
        headers=headers,
    )
    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert 'STATE_MACHINE_VIOLATION' in resp.get_data(as_text=True)


# ===========================================================================
# 来源：test_state_semantics_lint.py
#
# 断言（spec §7.2）：
# 1. 状态值 snake_case（work_order Title Case 存量豁免，布尔状态对象豁免）。
# 2. 每条规则必须有 name 与 ui_hints.label。
# 3. 同一 (state_field, from, to) 不重复；同边多动作属双事实，撤回等审批轴动作
#    不得声明为状态边（D-SU-18）。
# 4. 无不可达状态；终态无出边（posted→reversed 例外）。
# 5. action_ref 覆盖率 100%。
# 6. action_ref 必须有声明来源（标准动作 id 或 <object>:<verb>，verb 在
#    _transition_actions.yaml 登记），且前缀不得跨对象复制。
# ===========================================================================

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


def _enum_items(field):
    """enum_values 必须为 dict 列表（含 value/category/is_initial），字符串列表无初始态信息。"""
    for item in getattr(field, 'enum_values', None) or []:
        if not isinstance(item, dict):
            raise AssertionError(f'{field.id} enum_values 项必须为 dict: {item!r}')
        yield item


def _declared_states(obj, state_field):
    """状态字段的取值：优先字段 enum_values，其次对象级 states。"""
    for field in getattr(obj, 'fields', None) or []:
        if field.id == state_field:
            try:
                values = [str(item['value']) for item in _enum_items(field)
                          if item.get('value') is not None]
            except AssertionError as error:
                raise AssertionError(f'{obj.id}.{state_field}: {error}') from error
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
        for item in _enum_items(field):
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


def _terminal_outbound_exceptions():
    from pathlib import Path
    import yaml
    vocab = yaml.safe_load(
        (Path(__file__).resolve().parents[3] / 'schemas'
         / '_transition_actions.yaml').read_text(encoding='utf-8')) or {}
    return {
        (str(item['object']), str(item['from']), str(item['to']))
        for item in vocab.get('terminal_outbound_exceptions') or []
        if item.get('object') and item.get('from') and item.get('to')
    }


def test_states_reachable_and_terminal_closed():
    violations = []
    exceptions = _terminal_outbound_exceptions()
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
                            and (from_state, str(rule.to_state)) not in TERMINAL_OUTBOUND_ALLOWED
                            and (obj.id, from_state, str(rule.to_state))
                            not in exceptions):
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
    path = Path(__file__).resolve().parents[3] / 'schemas' / filename
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    return {str(item['id'] if isinstance(item, dict) else item)
            for item in data.get(key) or []}


def test_action_ref_declared():
    """[D-SU-19] action_ref 必须有声明来源，且不得跨对象复制。

    合法形态只有两种：
      · 标准动作 id（_standard_actions.yaml）
      · <object>:<verb>，object 等于规则所属对象 id（或在
        _transition_actions.yaml 的 permission_namespaces 登记为权限命名空间别名），
        verb 在 transition_verbs 中声明。
    """
    standard_ids = _load_ids('_standard_actions.yaml', 'standard_actions')
    verbs = _load_ids('_transition_actions.yaml', 'transition_verbs')
    from pathlib import Path
    import yaml
    vocab = yaml.safe_load(
        (Path(__file__).resolve().parents[3] / 'schemas'
         / '_transition_actions.yaml').read_text(encoding='utf-8')) or {}
    namespaces = {str(k): str(v) for k, v in
                  (vocab.get('permission_namespaces') or {}).items()}
    violations = []
    for obj, rules in _state_objects():
        allowed_prefixes = {obj.id}
        if obj.id in namespaces:
            allowed_prefixes.add(namespaces[obj.id])
        for rule in rules:
            ref = str(getattr(rule, 'action_ref', '') or '').strip()
            if ref in standard_ids:
                continue
            prefix, sep, verb = ref.partition(':')
            if not sep:
                violations.append(
                    f'{obj.id}.{rule.id}: {ref!r} 既非标准动作 id，也不是 <object>:<verb>')
            elif prefix not in allowed_prefixes:
                violations.append(
                    f'{obj.id}.{rule.id}: {ref!r} 前缀与所属对象 {obj.id!r} 不一致')
            elif verb not in verbs:
                violations.append(
                    f'{obj.id}.{rule.id}: {ref!r} 的 verb {verb!r} 未在 '
                    f'_transition_actions.yaml 声明')
    assert not violations, (
        'action_ref 声明来源校验失败（先在词表登记 verb，再写进 rules）:\n'
        + '\n'.join(violations))