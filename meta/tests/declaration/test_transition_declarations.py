# -*- coding: utf-8 -*-
"""[P4-2 2026-11-23] transitions 扩展声明测试（extra_fields / gate / reason_codes）。"""
import pytest

from meta.core import transition_engine as engine


def _write(tmp_path, text):
    path = tmp_path / 'demo.yaml'
    path.write_text(text, encoding='utf-8')
    return path


def test_extra_fields_parsed(tmp_path):
    _write(tmp_path, """
id: demo
transitions:
  - action: post
    from: [submitted]
    to: posted
    extra_fields: [posting_date, net_amount]
""")
    transition = engine.load_transitions(tmp_path)['demo'][0]
    assert transition.extra_fields == ('posting_date', 'net_amount')


def test_extra_fields_must_be_declared_object_fields():
    transition = engine.Transition(
        object_type='demo', action='post', from_states=('submitted',),
        to_state='posted', extra_fields=('ghost_field',), source='demo[0]')
    problems = engine.validate_schema(
        'demo', [transition], field_ids=['status', 'posting_date'])
    assert problems and 'ghost_field' in problems[0]


def test_gate_parsed_as_restricted_conditions(tmp_path):
    _write(tmp_path, """
id: demo
transitions:
  - action: approve
    from: [submitted]
    to: approved
    gate:
      - field: approval_status
        op: eq
        value: pending
""")
    transition = engine.load_transitions(tmp_path)['demo'][0]
    assert transition.gate == (
        {'field': 'approval_status', 'op': 'eq', 'value': 'pending'},)


def test_gate_rejects_unknown_operator(tmp_path):
    _write(tmp_path, """
id: demo
transitions:
  - action: approve
    from: [submitted]
    to: approved
    gate:
      - field: approval_status
        op: regex
        value: ".*"
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_gate_field_must_be_declared():
    transition = engine.Transition(
        object_type='demo', action='approve', from_states=('submitted',),
        to_state='approved',
        gate=({'field': 'ghost', 'op': 'eq', 'value': 1},), source='demo[0]')
    problems = engine.validate_schema('demo', [transition], field_ids=['status'])
    assert problems and 'ghost' in problems[0]


def test_reason_codes_require_reason_required():
    transition = engine.Transition(
        object_type='demo', action='reject', from_states=('submitted',),
        to_state='rejected', reason_codes=('PRICE', 'STOCK'), source='demo[0]')
    problems = engine.validate_schema('demo', [transition])
    assert problems and 'reason_required' in problems[0]


def test_effects_must_be_declared_in_config():
    transition = engine.Transition(
        object_type='demo', action='post', from_states=('submitted',),
        to_state='posted', effects=('ghost_effect',), source='demo[0]')
    problems = engine.validate_schema(
        'demo', [transition], effect_names=['event', 'audit'])
    assert problems and 'ghost_effect' in problems[0]


def test_real_schema_transitions_still_load_with_extended_keys():
    result = engine.load_transitions()
    assert 'delivery' in result and 'handling_unit' in result
