"""[OMC-M0 2026-12-22] 元数据键契约：字段 deprecated/projection_source/semantic_role
与对象 lifecycle 必须被解析、校验、登记消费者（元数据规范 §12）。
"""
from __future__ import annotations

from meta.core.declaration_consumers import consumers_for, unconsumed_keys
from meta.core.declaration_schema import (
    ERROR,
    LIFECYCLE_STATUSES,
    PROJECTION_MODES,
    SEMANTIC_ROLES,
    validate_declaration,
)
from meta.core.yaml_loader import parse_field, parse_meta_object


def _errors(issues):
    return [i for i in issues if i.level == ERROR]


def test_parse_field_keeps_lifecycle_and_projection_keys():
    field = parse_field({
        'id': 'manager_id',
        'type': 'string',
        'deprecated': True,
        'deprecated_since': '2026-12-22',
        'deprecated_message': 'use org_role_assignment',
        'semantic_role': 'manager_projection',
        'projection_source': {
            'canonical_object': 'org_role_assignment',
            'canonical_field': 'assignee_id',
            'writer': 'OrgRoleService._sync_projection',
            'mode': 'projection',
        },
    })
    assert field.deprecated is True
    assert field.deprecated_since == '2026-12-22'
    assert field.deprecated_message == 'use org_role_assignment'
    assert field.semantic_role == 'manager_projection'
    assert field.projection_source['canonical_object'] == 'org_role_assignment'
    assert field.projection_source['mode'] == 'projection'


def test_parse_field_defaults_are_empty():
    field = parse_field({'id': 'code', 'type': 'string'})
    assert field.deprecated is False
    assert field.projection_source == {}
    assert field.semantic_role == ''


def test_parse_meta_object_reads_lifecycle_and_deprecated():
    obj = parse_meta_object({
        'id': 'org_hierarchy',
        'lifecycle': {
            'status': 'legacy_readonly',
            'replacement': 'org_hierarchy_def',
            'removal_gate': 'OD-P4-5',
            'owner': 'org-domain',
        },
        'fields': [],
        'relations': [],
    })
    assert obj.lifecycle['status'] == 'legacy_readonly'
    assert obj.lifecycle['replacement'] == 'org_hierarchy_def'
    assert obj.deprecated is False

    legacy = parse_meta_object({'id': 'old_obj', 'deprecated': True,
                                'fields': [], 'relations': []})
    assert legacy.deprecated is True
    assert legacy.lifecycle['status'] == 'legacy_readonly'


def test_validate_declaration_rejects_bad_lifecycle_keys():
    bad_role = validate_declaration({
        'id': 't1', 'fields': [{'id': 'f1', 'type': 'string', 'semantic_role': 'bogus'}],
    })
    assert any('semantic_role' in i.path for i in _errors(bad_role))

    bad_projection = validate_declaration({
        'id': 't2', 'fields': [{
            'id': 'f1', 'type': 'string',
            'projection_source': {'canonical_object': 'x', 'mode': 'copy', 'unknown': 1},
        }],
    })
    paths = {i.path for i in _errors(bad_projection)}
    assert 'fields[f1].projection_source.mode' in paths
    assert 'fields[f1].projection_source.unknown' in paths

    bad_lifecycle = validate_declaration({
        'id': 't3', 'lifecycle': {'status': 'draft', 'bogus': 1},
    })
    paths = {i.path for i in _errors(bad_lifecycle)}
    assert 'lifecycle.status' in paths
    assert 'lifecycle.bogus' in paths

    bad_deprecated = validate_declaration({
        'id': 't4', 'fields': [{'id': 'f1', 'type': 'string', 'deprecated': 'yes'}],
        'deprecated': 'yes',
    })
    assert any(i.path == 'fields[f1].deprecated' for i in _errors(bad_deprecated))
    assert any(i.path == 'deprecated' for i in _errors(bad_deprecated))


def test_validate_declaration_accepts_valid_lifecycle_contract():
    issues = validate_declaration({
        'id': 't5',
        'lifecycle': {'status': 'legacy_readonly', 'replacement': 'x',
                      'removal_gate': 'gate', 'owner': 'team'},
        'fields': [{
            'id': 'f1', 'type': 'string', 'deprecated': True,
            'semantic_role': 'home_org_unit',
            'projection_source': {'canonical_object': 'a', 'mode': 'snapshot'},
        }],
    })
    assert _errors(issues) == []


def test_new_keys_have_registered_consumers():
    assert not unconsumed_keys(), unconsumed_keys()
    for kind, key in (
        ('field_projection', 'canonical_object'),
        ('field_projection', 'mode'),
        ('object_lifecycle', 'status'),
        ('bo', 'lifecycle'),
        ('bo', 'deprecated'),
    ):
        assert consumers_for(kind, key), (kind, key)


def test_constants_cover_spec_vocabulary():
    assert {'projection', 'snapshot'} == set(PROJECTION_MODES)
    assert {'active', 'dual_read', 'legacy_readonly', 'frozen', 'retired'} == set(LIFECYCLE_STATUSES)
    assert {'employer_legal_entity', 'home_org_unit', 'security_org',
            'manager_projection', 'assignee', 'legacy_compat', 'none',
            'org_mirror', 'legal_entity_scope', 'party_anchor',
            'party_relation_party1', 'party_relation_party2', 'account_relation',
            'merge_redirect', 'sso_principal', 'cost_center_ref',
            'external_worker_ref', 'org_scope',
            'position_reporting_projection'} == set(SEMANTIC_ROLES)
