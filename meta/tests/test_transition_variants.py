# -*- coding: utf-8 -*-
"""[P4-5c 2026-11-23] 状态机变体（applies_when）单元测试（纯文件解析，无 DB）。

覆盖 spec §12.3.5 的第 1–5 项：变体选择、上下文缺失、无命中、取值重叠、混用默认边。
运行期接线（apply_state / generic_action / conformance）由 P4-5c-2 覆盖。
"""
import pytest

from meta.core import transition_engine as engine
from meta.core.transition_service import TransitionConflict


def _write(path, text):
    path.write_text(text, encoding='utf-8')
    return path


def _document(transitions):
    """构造一个带判别字段的 business_document 声明。"""
    return '\n'.join([
        'id: demo',
        'semantics:',
        '  category: business_document',
        'document:',
        '  document_type_field: order_type',
        'fields:',
        '  - id: order_type',
        '    type: string',
        '  - id: status',
        '    type: string',
        'transitions:',
        transitions,
    ])


VARIANTS = """
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: order_type, op: eq, value: standard}]
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""


def test_variants_select_by_record(tmp_path):
    """spec §12.3.5-1：standard / service 分别命中对应变体。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']

    standard = engine.select_transition(
        'demo', 'draft', 'submit', {'order_type': 'standard'}, transitions)
    service = engine.select_transition(
        'demo', 'draft', 'submit', {'order_type': 'service'}, transitions)

    assert standard.to_state == 'submitted'
    assert service.to_state == 'submitted_for_review'


def test_missing_record_raises_context_missing(tmp_path):
    """spec §12.3.5-2：需要谓词但未提供记录 → E_TRANSITION_CONTEXT_MISSING。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']

    with pytest.raises(TransitionConflict) as captured:
        engine.select_transition('demo', 'draft', 'submit', None, transitions)

    assert captured.value.code == engine.CODE_TRANSITION_CONTEXT_MISSING


def test_predicate_miss_returns_none(tmp_path):
    """spec §12.3.5-3：谓词全不命中 → 无候选（调用方按「不允许」拒绝）。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']

    assert engine.select_transition(
        'demo', 'draft', 'submit', {'order_type': 'legacy'}, transitions) is None


def test_overlapping_values_raise_on_load(tmp_path):
    """spec §12.3.5-4：同一 (from, action) 谓词取值重叠 → 加载期报错。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: order_type, op: in, value: [standard, service]}]
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""))
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert '重叠' in str(captured.value)


def test_default_edge_mixed_with_variant_raises(tmp_path):
    """spec §12.3.5-5：默认边与谓词边混用 → 加载期报错。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""))
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert '混用' in str(captured.value)


def test_non_document_category_rejected(tmp_path):
    """规则 5：仅 business_document 可用 applies_when。"""
    text = _document(VARIANTS).replace(
        '  category: business_document', '  category: core_entity')
    _write(tmp_path / 'demo.yaml', text)
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert 'business_document' in str(captured.value)


def test_predicate_on_non_discriminator_rejected(tmp_path):
    """规则 1：谓词字段必须是 document.document_type_field。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: status, op: eq, value: draft}]
"""))
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert '判别字段' in str(captured.value)


def test_ambiguous_runtime_raises(tmp_path):
    """运行期兜底：手工构造重叠声明 → E_TRANSITION_AMBIGUOUS。"""
    transitions = [
        engine.Transition(
            object_type='demo', action='submit', from_states=('draft',),
            to_state='submitted',
            applies_when=({'field': 'order_type', 'op': 'in',
                           'value': ['standard', 'service']},)),
        engine.Transition(
            object_type='demo', action='submit', from_states=('draft',),
            to_state='submitted_for_review',
            applies_when=({'field': 'order_type', 'op': 'eq',
                           'value': 'service'},)),
    ]
    with pytest.raises(TransitionConflict) as captured:
        engine.select_transition(
            'demo', 'draft', 'submit', {'order_type': 'service'}, transitions)
    assert captured.value.code == engine.CODE_TRANSITION_AMBIGUOUS


def test_predicate_fields_collects_discriminator(tmp_path):
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']
    assert engine.predicate_fields('demo', transitions) == ('order_type',)


def test_duplicate_default_edge_still_raises(tmp_path):
    """无变体时重复声明仍按原行为报错。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
  - action: submit
    from: [draft]
    to: approved
"""))
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_real_schema_dir_still_loads():
    """回归：真实声明目录不含 applies_when，加载行为不变。"""
    declared = engine.load_transitions()
    assert declared
    assert engine.predicate_fields('delivery', declared.get('delivery')) == ()
