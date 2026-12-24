# -*- coding: utf-8 -*-
"""[DTBO-01/02 2026-12-24] 状态机双轨守卫（薄门面）：transitions 为唯一动作级真源。

口径（spec-domain-transaction-bo-ssot-2026-12-24）：
  1. 任一 state_transition 规则必须能由同对象 transitions 派生（委派 state_machine_contract）；
  2. 任一条 transition 必须被同对象 rules[state_transition] 覆盖（transitions-only 单轨对象除外）；
  3. build_state_graph 与 YAML transitions 全等（不再限定费控对象）。
"""
import subprocess
from pathlib import Path

import yaml

from meta.core import state_machine_contract as contract
from meta.core.transition_engine import SCHEMA_DIR, build_state_graph, load_transitions
from meta.tools.platform_check import (
    _missing_edges,
    _schema_documents,
    _state_transition_rules,
)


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


def test_dual_track_parity_zero_divergence():
    """全对象（不限 document / 不限费控）：双轨边集零分叉。"""
    documents = _schema_documents()
    tracked_ids = _tracked_schema_ids()
    problems = []
    for data in documents:
        object_id = str(data.get('id') or '')
        if not object_id:
            continue
        if tracked_ids is not None and object_id not in tracked_ids:
            continue
        if not data.get('transitions') and not contract.state_transition_rules(data):
            continue
        comparison = contract.compare_rule_edges(object_id, data)
        for key in ('missing', 'extra', 'edge_changed'):
            for item in comparison[key]:
                problems.append('%s: %s %s' % (object_id, key, item))
        if comparison['legacy_rules_only']:
            problems.append('%s: legacy_rules_only（仅有 rules 无 transitions）' % object_id)
    assert not problems, '状态机双轨存在分叉：\n' + '\n'.join(problems)


def test_expense_build_state_graph_equals_yaml_transitions():
    """build_state_graph 与 YAML transitions 全等（统一状态图构建器，覆盖全部 transitions 对象）。"""
    declared = load_transitions()
    for object_id, transitions in sorted(declared.items()):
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
