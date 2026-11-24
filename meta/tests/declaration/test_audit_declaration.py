# -*- coding: utf-8 -*-
"""[P4-5b 2026-11-23] 审计声明登记与保留期单一化测试。"""
import pytest

from meta.core.declaration_schema import ERROR, validate_declaration
from meta.core.yaml_loader import parse_audit_config


def _errors(payload):
    return [item for item in validate_declaration(payload) if item.level == ERROR]


def test_unknown_audit_key_reported():
    issues = _errors({'id': 'demo', 'audit': {'enabled': True, 'updates': {}}})
    assert any(item.path == 'audit.updates' for item in issues)


def test_unknown_action_key_reported():
    issues = _errors({'id': 'demo', 'audit': {'update': {'enabeld': True}}})
    assert any(item.path == 'audit.update.enabeld' for item in issues)


def test_unknown_history_key_reported():
    issues = _errors({'id': 'demo',
                      'audit': {'history': {'exclude_child': ['line']}}})
    assert any(item.path == 'audit.history.exclude_child' for item in issues)


@pytest.mark.parametrize('months', [0, 61, 'bad'])
def test_retention_months_out_of_range(months):
    issues = _errors({'id': 'demo', 'audit': {'retention_months': months}})
    assert any(item.path == 'audit.retention_months' for item in issues)


def test_action_fields_mode_enum():
    issues = _errors({'id': 'demo', 'audit': {'update': {'fields': 'all_fields'}}})
    assert any(item.path == 'audit.update.fields' for item in issues)


def test_action_exclude_must_be_list():
    issues = _errors({'id': 'demo', 'audit': {'update': {'exclude': 'id'}}})
    assert any(item.path == 'audit.update.exclude' for item in issues)


def test_valid_audit_block_is_clean():
    issues = _errors({'id': 'demo', 'audit': {
        'enabled': True,
        'retention_months': 24,
        'create': {'enabled': True, 'fields': 'all'},
        'update': {'enabled': True, 'fields': 'changed_only',
                   'exclude': ['id', 'created_at']},
        'dissociate': {'enabled': False},
        'history': {'excluded_child_object_types': ['demo_line']},
    }})
    assert issues == []


def test_dissociate_declaration_is_parsed():
    config = parse_audit_config({'dissociate': {'enabled': False}})
    assert config.dissociate.enabled is False


def test_retention_defaults_to_inherit():
    assert parse_audit_config({}).retention_months is None
    assert parse_audit_config({'retention_months': 'bad'}).retention_months is None


def test_declared_months_is_single_source(monkeypatch):
    from meta.services import audit_service

    class _Meta:
        audit_retention_months = 24

    monkeypatch.setattr('meta.core.yaml_loader.get_meta_object',
                        lambda object_type: _Meta())
    assert audit_service._declared_retention_months('demo') == 24
    assert audit_service._declared_retention_months('') is None


def test_resolve_retention_uses_declared_months(monkeypatch):
    from meta.core.audit_constants import retention_days
    from meta.services import audit_service

    class _Meta:
        audit_retention_months = 24

    monkeypatch.setattr('meta.core.yaml_loader.get_meta_object',
                        lambda object_type: _Meta())
    assert audit_service.resolve_retention('demo', 'business') == 24 * 30

    monkeypatch.setattr('meta.core.yaml_loader.get_meta_object',
                        lambda object_type: None)
    assert audit_service.resolve_retention(
        'demo', 'business') == retention_days('business')
