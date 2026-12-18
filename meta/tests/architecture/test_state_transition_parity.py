# -*- coding: utf-8 -*-
"""[B2] 状态机双轨守卫：rules[type=state_transition] 与顶层 transitions 必须双向一致。

口径（spec-domain-rule-config-completion-2026-12-15 §4）：
  1. 任一 state_transition 规则必须能由同对象 transitions 派生（platform_check 口径）；
  2. 任一条 transition 必须被同对象 state_transition 规则覆盖（防止只有 transitions
     绕过通用写守卫）；故意例外集中在 TRANSITION_ONLY_WHITELIST 登记。
"""

import subprocess
from pathlib import Path

import yaml

from meta.core.transition_engine import SCHEMA_DIR, load_transitions
from meta.tools.platform_check import (
    _missing_edges,
    _schema_documents,
    _state_transition_rules,
)

#: 存量遗留边白名单：历史动作别名/便捷路径，仅靠 transitions 直连（未建双轨规则）。
#: 键为对象 id，值为 {(action, to_state)}；新增条目必须写清业务理由。
LEGACY_TRANSITION_EDGE_WHITELIST = {
    'attendance_shift_swap': {('submit_open', 'pending_approval')},
    'inventory_count': {('auto_approve', 'approved')},
    'purchase_contract': {('approve', 'active')},
    'purchase_order': {('approve', 'confirmed')},
    'sales_contract': {('approve', 'active')},
    'service_request': {('close_on_case', 'closed')},
    'task': {('task_ready_to_done', 'done'), ('task_claimed_to_done', 'done')},
}


def _tracked_schema_ids():
    """只校验已入库的 schema 文件（并行会话未跟踪草稿不参与）。"""
    try:
        root = Path(__file__).resolve().parents[3]
        out = subprocess.check_output(
            ['git', 'ls-files', '-z', '--', 'meta/schemas'],
            cwd=str(root), stderr=subprocess.DEVNULL)
    except Exception:
        return None
    ids = set()
    for rel in out.decode('utf-8').split('\0'):
        if not rel.endswith('.yaml'):
            continue
        path = SCHEMA_DIR / Path(rel).name
        if not path.exists():
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:
            continue
        if isinstance(data, dict) and data.get('id'):
            ids.add(str(data['id']))
    return ids


def _rule_verbs(rule, object_id):
    action_ref = str(rule.get('action_ref') or '').strip()
    verbs = set()
    if action_ref:
        verbs.add(action_ref.split(':')[-1])
        verbs.add(action_ref)
    rule_id = str(rule.get('id') or '')
    if rule_id:
        verbs.add(rule_id)
        suffix = '_' + object_id
        if rule_id.endswith(suffix):
            verbs.add(rule_id[:-len(suffix)])
    return verbs


def test_rules_derivable_from_transitions():
    declared = load_transitions()
    documents = _schema_documents()
    for entry in _state_transition_rules(documents):
        object_id = entry['object']
        transitions = declared.get(object_id) or []
        assert transitions, '%s 有 state_transition 规则但无 transitions 声明' % object_id
        for rule in entry['rules']:
            missing = _missing_edges(rule, transitions, object_id)
            assert not missing, '%s 规则 %s 无法由 transitions 派生: %s' % (
                object_id, rule.get('id'), '; '.join(missing))


def test_every_transition_covered_by_rule():
    declared = load_transitions()
    documents = _schema_documents()
    tracked_ids = _tracked_schema_ids()
    rules_by_object = {
        entry['object']: entry['rules'] for entry in _state_transition_rules(documents)
    }
    uncovered = []
    for object_id, transitions in sorted(declared.items()):
        if tracked_ids is not None and object_id not in tracked_ids:
            continue
        legacy_edges = LEGACY_TRANSITION_EDGE_WHITELIST.get(object_id, set())
        rules = rules_by_object.get(object_id) or []
        # [EX-01 2026-12-18] 费控对象以 transitions 为唯一迁移声明，不再要求 rules 双轨
        if object_id.startswith('expense_') and not rules:
            continue
        for transition in transitions:
            if (transition.action, transition.to_state) in legacy_edges:
                continue
            matched = False
            for rule in rules:
                if str(rule.get('to_state') or '') != transition.to_state:
                    continue
                from_states = [str(s) for s in (rule.get('from_states') or [])]
                if transition.from_states and not (
                        set(transition.from_states) <= set(from_states)):
                    continue
                verbs = _rule_verbs(rule, object_id)
                action_ref = str(rule.get('action_ref') or '').strip()
                if transition.action in verbs or (
                        action_ref and (transition.permission or '') == action_ref):
                    matched = True
                    break
            if not matched:
                uncovered.append('%s: %s -> %s (%s)' % (
                    object_id, transition.action, transition.to_state,
                    transition.from_states))
    assert not uncovered, '存在未被 state_transition 规则覆盖的 transitions：\n' + '\n'.join(uncovered)


def test_expense_build_state_graph_equals_yaml_transitions():
    """[EX-01] build_state_graph 与费控 YAML transitions 全等（单一状态图构建器）。"""
    from meta.core.transition_engine import build_state_graph

    declared = load_transitions()
    for object_id, transitions in sorted(declared.items()):
        if not object_id.startswith('expense_'):
            continue
        graph = build_state_graph(object_id, use_cache=False)
        assert graph is not None, '%s 未能构建状态图' % object_id
        expected = []
        for transition in transitions:
            for from_state in transition.from_states:
                expected.append((transition.action, from_state, transition.to_state))
        actual = [(edge.action, edge.from_state, edge.to_state)
                  for edge in graph.edges]
        assert sorted(actual) == sorted(expected), (
            '%s build_state_graph 与 YAML transitions 不一致' % object_id)
