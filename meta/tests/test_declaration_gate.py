# -*- coding: utf-8 -*-
"""[C1 2026-11-21] 声明面未知键闸门：四类静默失效必须报 ERROR。"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.declaration_schema import (
    DeclarationError,
    ERROR,
    emit_issues,
    validate_declaration,
)


def _bo(**overrides):
    data = {'id': 'demo', 'name': '演示对象', 'fields': []}
    data.update(overrides)
    return data


def test_unknown_top_level_key_is_error():
    issues = validate_declaration(_bo(allow_reserve=True), source='demo.yaml')
    assert [item.path for item in issues] == ['allow_reserve']
    assert issues[0].level == ERROR
    assert issues[0].source == 'demo.yaml'


def test_typo_gets_close_match_suggestion():
    issues = validate_declaration(_bo(feilds=[]))
    assert issues[0].suggestion == 'fields'


def test_document_posting_states_plural_flagged():
    issues = validate_declaration(_bo(document={'posting_states': 'posted'}))
    assert [item.path for item in issues] == ['document.posting_states']
    assert issues[0].suggestion == 'posting_state'


def test_states_residual_id_name_sequence_flagged():
    issues = validate_declaration(_bo(states=[
        {'id': 1, 'name': 'draft', 'sequence': 1, 'category': 'initial'},
    ]))
    paths = {item.path for item in issues}
    assert paths == {'states[0].id', 'states[0].name', 'states[0].sequence'}


def test_seeds_unknown_key_flagged():
    issues = validate_declaration(_bo(seeds={
        'types': [{'level': 'header', 'code': 'X', 'name': 'X'}],
        'permisions': ['demo:create'],
    }))
    assert [item.path for item in issues] == ['seeds.permisions']
    assert issues[0].suggestion == 'permissions'


def test_non_object_config_dict_is_skipped():
    assert validate_declaration({'hierarchy_a': {'levels': []}}) == []


def test_enforce_mode_raises(monkeypatch):
    monkeypatch.setenv('METADATA_CONTRACT', 'enforce')
    with pytest.raises(DeclarationError):
        emit_issues(validate_declaration(_bo(allow_direct=True)), source='demo.yaml')


def test_warn_mode_does_not_raise(monkeypatch, caplog):
    monkeypatch.delenv('METADATA_CONTRACT', raising=False)
    emit_issues(validate_declaration(_bo(allow_direct=True)), source='demo.yaml')
    assert any('allow_direct' in record.message for record in caplog.records)
