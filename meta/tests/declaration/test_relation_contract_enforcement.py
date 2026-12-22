# -*- coding: utf-8 -*-
"""[REL-C 2026-12-23] P2：声明 fail-closed、生成器/守卫兑现、ssot 检查与豁免迁移。"""
from __future__ import annotations

import types
from pathlib import Path

from meta.core import declaration_schema, guard_registry, relation_contract as rc
from meta.core import schema_generator
from meta.core.interceptors.declarative_guard_interceptor import (
    DeclarativeGuardInterceptor,
)
from meta.tools import metadata_model_lint, ssot_lint


def test_declaration_schema_fails_closed_on_bad_relation():
    issues = declaration_schema.validate_declaration({
        'id': 'demo_child',
        'relations': [{
            'id': 'demo_to_parent', 'type': 'reference',
            'target': 'parent', 'source_field': 'parent_id',
            'cardinality': 61,
        }],
    })
    messages = ' '.join(item.message for item in issues)
    assert 'REL-C-02' in messages
    assert '加引号' in messages


def test_generator_never_falls_back_or_emits_non_database_fk(monkeypatch):
    monkeypatch.setattr(
        schema_generator.registry, 'get',
        lambda target: types.SimpleNamespace(
            table_name='parents', object_type=None))

    def rel(**kwargs):
        base = {
            'enforcement': 'database', 'cardinality': 'N:1',
            'source_field': 'parent_id', 'target_object': 'parent',
            'target_field': 'id', 'relation_type': None,
        }
        base.update(kwargs)
        return types.SimpleNamespace(**base)

    generator = object.__new__(schema_generator.SchemaGenerator)
    assert generator._generate_foreign_key(rel()) == (
        'FOREIGN KEY (parent_id) REFERENCES parents(id)')
    assert generator._generate_foreign_key(
        rel(source_field='')) is None  # 禁止回退 parent_id
    assert generator._generate_foreign_key(
        rel(enforcement='application')) is None
    assert generator._generate_foreign_key(
        rel(enforcement='virtual')) is None
    assert generator._generate_foreign_key(
        rel(target_field='code')) is None


def test_relation_guard_enforces_role_and_target_constraints():
    class _DS:
        dialect = 'sqlite'

        def query(self, sql, params=()):
            text = str(sql)
            if 'FROM parties' in text:
                return ([{'hit': 1}]
                        if params and params[0] == 11
                        and 'scope_status' in text
                        and 'active' in params
                        and 'person' not in params else [])
            return []

    relation = types.SimpleNamespace(
        id='child_to_party', source_field='party_id',
        target_object='party', target_field='id',
        role_constraint=None,
        target_constraint={'field': 'scope_status', 'value': 'active'})
    meta_object = types.SimpleNamespace(id='child', relations=[relation])

    def ctx(value):
        return guard_registry.GuardContext(
            object_id='child', action='crud_create',
            params={'party_id': value}, old_data={},
            data_source=_DS(), meta_object=meta_object,
            declaration={'params': {'relation_id': 'child_to_party'}})

    assert guard_registry.relation_target_exists(ctx(11)).ok is True
    rejected = guard_registry.relation_target_exists(ctx(12))
    assert rejected.ok is False
    assert rejected.rule == guard_registry.GET_RELATION_TARGET_MISSING

    # AND 语义：role_constraint + target_constraint 同时满足才通过
    relation.role_constraint = {'field': 'party_type', 'value': 'organization'}
    context = guard_registry.GuardContext(
        object_id='child', action='crud_create',
        params={'party_id': 11}, old_data={}, data_source=_DS(),
        meta_object=meta_object,
        declaration={'params': {'relation_id': 'child_to_party'}})
    assert guard_registry.relation_target_exists(context).ok is True
    relation.role_constraint = {'field': 'party_type', 'value': 'person'}
    assert guard_registry.relation_target_exists(context).ok is False


def test_declarative_guard_auto_binds_and_dedups_application_relations():
    app_rel = types.SimpleNamespace(
        id='child_to_party', enforcement='application',
        source_field='party_id', target_object='party', target_field='id',
        role_constraint=None, target_constraint=None)
    virtual_rel = types.SimpleNamespace(
        id='nav_to_party', enforcement='virtual', source_field='',
        target_object='party', target_field='id',
        role_constraint=None, target_constraint=None)
    obj = types.SimpleNamespace(
        guards=[], states=[], relations=[app_rel, virtual_rel])
    context = types.SimpleNamespace(
        action='crud_create', object_id=None, params={}, old_data={},
        data_source=None, meta_object=obj)
    interceptor = DeclarativeGuardInterceptor()
    items = interceptor._applicable_items(obj, context)
    relation_guards = [item for item in items
                       if item.get('name') == 'relation_target_exists']
    assert len(relation_guards) == 1
    assert relation_guards[0]['params']['relation_id'] == 'child_to_party'

    obj.guards = [{'name': 'relation_target_exists',
                   'params': {'relation_id': 'child_to_party'},
                   'actions': ['crud_create']}]
    deduped = interceptor._applicable_items(obj, context)
    assert len([item for item in deduped
                if item.get('name') == 'relation_target_exists']) == 1


def test_ssot_relation_check_reports_unified_issues(monkeypatch):
    bad = {
        'child': {
            'id': 'child', 'table_name': 'children',
            'master_data_profile': {'kind': 'core'},
            'fields': [{'id': 'id'}, {'id': 'parent_id'}],
            'relations': [{
                'id': 'child_to_parent', 'type': 'reference',
                'target': 'parent', 'source_field': 'parent_id',
                'cardinality': 61}],
        },
    }
    monkeypatch.setattr(rc, 'load_schema_documents', lambda root=None: bad)
    result = ssot_lint.relation_contract_check(Path('.'))
    assert result['ok'] is False
    assert result['issues']
    assert set(result['issues'][0]) >= {
        'code', 'error_code', 'severity', 'object', 'relation',
        'field', 'target', 'message', 'hint'}
    assert any(item['code'] == 'REL-C-02' for item in result['issues'])
    assert any('REL_C_ENUM' in err for err in result['errors'])


def test_org_l8_exemptions_migrated_to_field_reasons():
    assert not hasattr(metadata_model_lint, 'FOREIGN_KEY_EXEMPT')
    result = metadata_model_lint.run_lint()
    assert result['ok'] is True
    assert result['summary']['exemptions'].get('L-M8') == 18
    assert all(str(item.get('reason') or '').strip()
               for item in result['exemptions'])
