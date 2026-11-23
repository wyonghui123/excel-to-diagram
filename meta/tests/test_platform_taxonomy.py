# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] G6 taxonomy 约束检查测试（spec-p4 §3）。"""
from meta.tools import platform_check


def _doc(object_id, category=None, **extra):
    data = {'id': object_id}
    if category is not None:
        data['semantics'] = {'category': category}
    data.update(extra)
    return data


def _run(monkeypatch, documents):
    monkeypatch.setattr(platform_check, '_schema_documents', lambda: documents)
    return platform_check.collect_taxonomy()


def test_classified_document_with_valid_states_passes(monkeypatch):
    documents = [_doc('ok_master', 'core_entity',
                      fields=[{'id': 'status', 'enum_values': [
                          {'value': 'active'}, {'value': 'inactive'}]}])]

    assert _run(monkeypatch, documents) == []


def test_missing_category_is_error(monkeypatch):
    issues = _run(monkeypatch, [_doc('no_category')])

    assert [issue['item'] for issue in issues] == ['category']
    assert issues[0]['level'] == platform_check.ERROR


def test_unknown_category_is_error(monkeypatch):
    issues = _run(monkeypatch, [_doc('weird', 'not_a_category')])

    assert issues and issues[0]['item'] == 'category'


def test_master_data_with_extra_state_is_error(monkeypatch):
    documents = [_doc('bad_master', 'core_entity',
                      fields=[{'id': 'status', 'enum_values': [
                          {'value': 'active'}, {'value': 'draft'}]}])]

    issues = _run(monkeypatch, documents)

    assert [issue['item'] for issue in issues] == ['status_enum']
    assert 'draft' in issues[0]['message']


def test_document_line_with_transitions_is_error(monkeypatch):
    documents = [_doc('bad_line', 'business_document_line',
                      transitions=[{'action': 'submit', 'from': ['draft'],
                                    'to': 'submitted'}])]

    items = {issue['item'] for issue in _run(monkeypatch, documents)}
    assert 'transitions' in items


def test_config_flow_and_effects_are_enforced(monkeypatch):
    documents = [_doc('bad_config', 'business_config',
                      transitions=[{'action': 'archive', 'from': ['published'],
                                    'to': 'draft'}])]

    items = {issue['item'] for issue in _run(monkeypatch, documents)}
    assert 'allowed_flows' in items
    assert 'transitions.archive.effects' in items


def test_document_rules_require_document_and_transitions(monkeypatch):
    documents = [_doc('bad_doc', 'business_document',
                      rules=[{'id': 'r1', 'type': 'state_transition',
                              'from_states': ['draft'], 'to_state': 'submitted'}])]

    items = {issue['item'] for issue in _run(monkeypatch, documents)}
    assert 'document' in items
