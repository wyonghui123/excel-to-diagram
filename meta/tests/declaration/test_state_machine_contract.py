# -*- coding: utf-8 -*-
"""[DTBO-12 2026-12-24] 状态机声明内核（state_machine_contract）契约测试。"""
from pathlib import Path

import pytest

from meta.core import state_machine_contract as contract
from meta.core.exceptions import StateMachineViolationError
from meta.core.state_machine_guard import check_declared_state_transition
from meta.core.transition_engine import TransitionError, build_state_graph


def _doc(**overrides):
    data = {
        'id': 'demo',
        'document': {'state_field': 'status'},
        'states': [
            {'code': 'draft', 'label': '草稿', 'category': 'initial', 'seq': 1},
            {'code': 'submitted', 'label': '已提交', 'category': 'normal', 'seq': 2},
            {'code': 'closed', 'label': '关闭', 'category': 'terminal', 'seq': 3},
        ],
        'transitions': [
            {'action': 'submit', 'from': ['draft'], 'to': 'submitted'},
            {'action': 'close', 'from': ['submitted'], 'to': 'closed'},
        ],
    }
    data.update(overrides)
    return data


def test_validate_accepts_wellformed_doc_and_derives_zero_diff():
    doc = _doc(rules=[
        {'id': 'submit_demo', 'type': 'state_transition', 'action_ref': 'demo:submit',
         'state_field': 'status', 'from_states': ['draft'], 'to_state': 'submitted'},
        {'id': 'close_demo', 'type': 'state_transition', 'action_ref': 'demo:close',
         'state_field': 'status', 'from_states': ['submitted'], 'to_state': 'closed'},
    ])
    reasons = {item.reason for item in contract.validate('demo', doc)}
    assert not reasons & {'unknown_from_state', 'unknown_to_state',
                          'duplicate_transition_edge', 'terminal_has_outgoing',
                          'transition_edge_missing_in_rules', 'rule_edge_not_derivable'}


def test_validate_reports_invalid_states_shape_and_duplicate_code():
    doc = _doc(states=[
        {'code': 'draft', 'label': '草稿', 'category': 'initial', 'seq': 1},
        {'code': 'draft', 'label': '重复', 'category': 'normal', 'seq': 2},
        {'code': 'bad', 'label': '坏分类', 'category': 'weird', 'seq': 3},
        'not-a-map',
    ], transitions=[])
    issues = contract.validate('demo', doc)
    reasons = [item.reason for item in issues]
    assert 'invalid_states_shape' in reasons
    messages = ' | '.join(item.message for item in issues)
    assert '重复声明' in messages
    assert 'category=' in messages


def test_validate_reports_unknown_state_and_duplicate_edge_and_terminal_outgoing():
    doc = _doc(transitions=[
        {'action': 'submit', 'from': ['ghost'], 'to': 'submitted'},
        {'action': 'submit', 'from': ['draft'], 'to': 'submitted'},
        {'action': 'submit', 'from': ['draft'], 'to': 'submitted'},
        {'action': 'reopen', 'from': ['closed'], 'to': 'draft'},
    ])
    reasons = {item.reason for item in contract.validate('demo', doc, strict=False)}
    assert 'unknown_from_state' in reasons
    assert 'duplicate_transition_edge' in reasons
    assert 'terminal_has_outgoing' in reasons


def test_validate_reports_rule_derivation_drift():
    doc = _doc(
        transitions=[
            {'action': 'submit', 'from': ['draft'], 'to': 'submitted'},
            {'action': 'close', 'from': ['submitted'], 'to': 'closed'},
        ],
        rules=[
            {'id': 'submit_demo', 'type': 'state_transition', 'action_ref': 'demo:submit',
             'state_field': 'status', 'from_states': ['draft'], 'to_state': 'submitted'},
            {'id': 'ghost_demo', 'type': 'state_transition', 'action_ref': 'demo:ghost',
             'state_field': 'status', 'from_states': ['submitted'], 'to_state': 'draft'},
        ])
    reasons = {item.reason for item in contract.validate('demo', doc, strict=False)}
    assert 'transition_edge_missing_in_rules' in reasons
    assert 'rule_edge_not_derivable' in reasons


def test_derive_rule_edges_merges_same_action_and_uses_permission():
    transitions = [
        {'action': 'close', 'from': ['draft'], 'to': 'closed'},
        {'action': 'close', 'from': ['submitted'], 'to': 'closed'},
        {'action': 'submit', 'from': ['draft'], 'to': 'submitted',
         'permission': 'demo:submit'},
    ]
    edges = contract.derive_rule_edges(transitions, object_id='demo')
    close_edges = [edge for edge in edges if edge['action'] == 'close']
    assert len(close_edges) == 1
    assert close_edges[0]['from_states'] == ['draft', 'submitted']
    assert close_edges[0]['action_ref'] == 'demo:close'
    submit = next(edge for edge in edges if edge['action'] == 'submit')
    assert submit['action_ref'] == 'demo:submit'


def test_compare_rule_edges_allows_alias_action_same_edge():
    """同边多动作（approve 别名）由 transitions 表达，规则按边覆盖不重复报缺。"""
    doc = _doc(
        transitions=[
            {'action': 'confirm', 'from': ['draft'], 'to': 'submitted'},
            {'action': 'approve', 'from': ['draft'], 'to': 'submitted'},
        ],
        rules=[
            {'id': 'confirm_demo', 'type': 'state_transition', 'action_ref': 'demo:confirm',
             'state_field': 'status', 'from_states': ['draft'], 'to_state': 'submitted'},
        ])
    comparison = contract.compare_rule_edges('demo', doc)
    assert comparison['missing'] == []
    assert comparison['extra'] == []
    assert comparison['edge_changed'] == []


def test_build_graph_delegates_and_rejects_terminal_outgoing(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    (schema_dir / 'demo.yaml').write_text(
        'id: demo\n'
        'document: {state_field: status}\n'
        'states:\n'
        '  - {code: draft, label: D, category: initial, seq: 1}\n'
        '  - {code: closed, label: C, category: terminal, seq: 2}\n'
        'transitions:\n'
        '  - {action: submit, from: [draft], to: closed}\n'
        '  - {action: reopen, from: [closed], to: draft}\n',
        encoding='utf-8')
    with pytest.raises(TransitionError):
        build_state_graph('demo', schema_dir=schema_dir, use_cache=False)


def test_guard_consumes_graph_not_legacy_rules():
    """守卫不再以 rules-first 为准：元对象 rules 撒谎时仍按统一状态图判定。"""
    class _LyingObject:
        id = 'sales_order'
        name = '销售订单'
        rules = [{
            'id': 'fake', 'rule_type': 'state_transition', 'state_field': 'status',
            'from_states': ['draft'], 'to_state': 'closed',
        }]

        @staticmethod
        def requires_state_machine():
            return False

    # 撒谎规则的边 draft→closed 不在 sales_order transitions 中 → 拒绝
    with pytest.raises(StateMachineViolationError):
        check_declared_state_transition(
            _LyingObject(), {'status': 'draft'}, {'status': 'closed'})
    # transitions 真源允许 draft→submitted（即使 rules 为空）
    empty = type('_Empty', (), {'id': 'sales_order', 'name': '订单', 'rules': [],
                                 'requires_state_machine': staticmethod(lambda: False)})()
    check_declared_state_transition(empty, {'status': 'draft'}, {'status': 'submitted'})


def test_all_callers_delegate_kernel():
    from meta.tools import domain_tx_bo_gate as gate

    root = Path(__file__).resolve().parents[3]
    for rel in gate.DELEGATING_FILES:
        path = root / rel
        assert path.exists(), rel
        _, called = gate._kernel_calls(path)
        assert called, '%s 未委派 state_machine_contract' % rel
