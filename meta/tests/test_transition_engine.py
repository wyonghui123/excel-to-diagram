# -*- coding: utf-8 -*-
"""[P3-2 2026-11-23] 状态迁移声明引擎单元测试（纯文件解析，无 DB）。"""
import pytest

from meta.core import transition_engine as engine


def _write(path, text):
    path.write_text(text, encoding='utf-8')
    return path


def test_loads_single_file(tmp_path):
    _write(tmp_path / 'a.yaml', """
id: demo
transitions:
  - action: submit
    from: [draft]
    to: submitted
""")
    result = engine.load_transitions(tmp_path)
    assert list(result) == ['demo']
    transition = result['demo'][0]
    assert transition.action == 'submit'
    assert transition.from_states == ('draft',)
    assert transition.to_state == 'submitted'


def test_skips_file_without_transitions(tmp_path):
    _write(tmp_path / 'b.yaml', 'id: plain\nname: 普通对象\n')
    assert engine.load_transitions(tmp_path) == {}


def test_unknown_key_raises(tmp_path):
    _write(tmp_path / 'c.yaml', """
id: demo
transitions:
  - action: submit
    from: [draft]
    to: submitted
    guard_typo: true
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_missing_action_raises(tmp_path):
    _write(tmp_path / 'd.yaml', """
id: demo
transitions:
  - from: [draft]
    to: submitted
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_empty_from_raises(tmp_path):
    _write(tmp_path / 'e.yaml', """
id: demo
transitions:
  - action: submit
    from: []
    to: submitted
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_duplicate_from_action_raises(tmp_path):
    _write(tmp_path / 'f.yaml', """
id: demo
transitions:
  - action: submit
    from: [draft]
    to: submitted
  - action: submit
    from: [draft]
    to: approved
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_same_action_from_different_states_is_legal(tmp_path):
    _write(tmp_path / 'g.yaml', """
id: demo
transitions:
  - action: cancel
    from: [draft, submitted]
    to: cancelled
""")
    transitions = engine.load_transitions(tmp_path)['demo']
    assert engine.find_transition('demo', 'draft', 'cancel', transitions).to_state == 'cancelled'
    assert engine.find_transition('demo', 'submitted', 'cancel', transitions).to_state == 'cancelled'


def test_find_transition_returns_none_for_unknown_edge():
    transitions = [engine.Transition(
        object_type='demo', action='post', from_states=('draft',), to_state='posted')]
    assert engine.find_transition('demo', 'posted', 'post', transitions) is None


def test_find_transition_loads_from_dir(tmp_path):
    _write(tmp_path / 'h.yaml', """
id: demo
transitions:
  - action: post
    from: [draft]
    to: posted
""")
    assert engine.find_transition('demo', 'draft', 'post', schema_dir=tmp_path).to_state == 'posted'


def test_validate_schema_flags_unknown_state():
    transitions = [engine.Transition(
        object_type='demo', action='submit', from_states=('draft',),
        to_state='ghost', source='demo[0]')]
    problems = engine.validate_schema('demo', transitions, ['draft', 'submitted'])
    assert problems and 'ghost' in problems[0]


def test_real_schema_delivery_edges_load():
    """真实 schema 目录必须能被引擎无损加载（delivery 是首个声明 transitions 的对象）。"""
    result = engine.load_transitions()
    assert 'delivery' in result
    edge = engine.find_transition('delivery', 'draft', 'release', result['delivery'])
    assert edge is not None and edge.to_state == 'released'
