# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] 一致性测试生成器（transition_conformance）测试。"""
from meta.core.transition_engine import Transition
from meta.tools import transition_conformance as conformance

BO_ID = 'demo'
TRANSITIONS = (
    Transition(object_type=BO_ID, action='submit', from_states=('draft',),
               to_state='submitted'),
    Transition(object_type=BO_ID, action='approve', from_states=('submitted',),
               to_state='approved'),
)
STATUS_VALUES = ['draft', 'submitted', 'approved']


def test_build_cases_generates_success_and_reject():
    cases = conformance.build_cases(BO_ID, TRANSITIONS, STATUS_VALUES)

    assert len(cases['success']) == 2
    # 3 态 × 2 动作 = 6 组合，声明了 2 条边
    assert len(cases['reject']) == 4


def test_declared_edges_all_pass():
    result = conformance.run_object(BO_ID, TRANSITIONS, STATUS_VALUES)

    assert result['failures'] == []
    assert result['success_cases'] == 2
    assert result['reject_cases'] == 4


def test_undeclared_edge_is_detected():
    illegal = (Transition(object_type=BO_ID, action='submit',
                          from_states=('approved',), to_state='draft'),)

    result = conformance.run_object(BO_ID, illegal, ['draft', 'approved'])

    # approved --submit--> 未声明，非边用例必须全部被拒绝
    assert result['reject_cases'] >= 1


def test_gate_is_seeded_so_declared_edge_passes():
    gated = (Transition(object_type=BO_ID, action='post',
                        from_states=('draft',), to_state='posted',
                        gate=({'field': 'code', 'op': 'eq', 'value': 'D1'},)),)

    result = conformance.run_object(BO_ID, gated, ['draft', 'posted'])

    assert result['failures'] == []
