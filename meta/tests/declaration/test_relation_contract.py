# -*- coding: utf-8 -*-
"""[REL-C 2026-12-23] 关系声明可校验契约内核单测（P0）。"""
from __future__ import annotations

import json

from meta.core import declaration_consumers, declaration_schema, relation_contract as rc
from meta.core.models import MetaField


def _obj(oid, fields=None, relations=None, **extra):
    scope = {'id': oid, 'table_name': oid + 's',
             'master_data_profile': {'kind': 'core', 'domain': 'test'},
             'fields': [
        {'id': 'id', 'type': 'integer'}] + list(fields or []),
        'relations': list(relations or [])}
    scope.update(extra)
    return scope


def _codes(issues, severity='error'):
    return {item['code'] for item in issues
            if item.get('severity', 'error') == severity}


def test_valid_contract_passes_with_zero_issues():
    schemas = {
        'parent': _obj('parent'),
        'child': _obj(
            'child',
            fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'enforcement': 'database'}]),
    }
    issues = rc.validate_all(schemas)
    assert issues == []
    assert rc.summarize(issues)['errors'] == 0


def test_virtual_navigation_requires_description_and_no_source_field():
    base = {
        'nav': _obj('nav', relations=[{
            'id': 'nav_to_target', 'type': 'reference', 'target': 'target',
            'cardinality': '1:N', 'enforcement': 'virtual',
            'description': '导航列表'}]),
        'target': _obj('target'),
    }
    assert _codes(rc.validate_all(base)) == set()
    bad_source = {
        'nav': _obj('nav', fields=[{'id': 'target_id', 'type': 'integer'}],
                    relations=[{
                        'id': 'nav_to_target', 'type': 'reference',
                        'target': 'target', 'source_field': 'target_id',
                        'cardinality': 'N:1', 'enforcement': 'virtual',
                        'description': '导航'}]),
        'target': _obj('target'),
    }
    assert 'REL-C-05' in _codes(rc.validate_all(bad_source))
    missing_desc = {
        'nav': _obj('nav', relations=[{
            'id': 'nav_to_target', 'type': 'reference', 'target': 'target',
            'cardinality': '1:N', 'enforcement': 'virtual'}]),
        'target': _obj('target'),
    }
    assert 'REL-C-05' in _codes(rc.validate_all(missing_desc))


def test_cardinality_unquoted_1_1_int_61_reported_with_hint():
    schemas = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 61}]),
    }
    issues = rc.validate_all(schemas)
    error = next(item for item in issues if item['code'] == 'REL-C-02')
    assert error['error_code'] == 'REL_C_ENUM'
    assert '加引号' in error['message']


def test_unknown_relation_key_and_missing_fields():
    schemas = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'dangerous_extra_key': True}]),
    }
    assert 'REL-C-01' in _codes(rc.validate_all(schemas))

    missing_target = {
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_missing', 'type': 'reference',
                'target': 'ghost', 'source_field': 'parent_id',
                'cardinality': 'N:1'}]),
    }
    assert 'REL-C-03' in _codes(rc.validate_all(missing_target))

    bad_fields = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'ghost_id', 'target_field': 'ghost',
                'cardinality': 'N:1'}]),
    }
    ref_issues = [item for item in rc.validate_all(bad_fields)
                  if item['code'] == 'REL-C-03']
    assert len(ref_issues) >= 2


def test_constraint_shape_target_field_and_enum_type_errors():
    schemas = {
        'parent': _obj('parent', fields=[
            {'id': 'scope_status', 'type': 'string',
             'enum_values': [{'value': 'active'}, {'value': 'inactive'}]}]),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'enforcement': 'application',
                'target_constraint': {'field': 'scope_status',
                                      'value': 'active',
                                      'values': ['active']}}]),
    }
    assert 'REL-C-04' in _codes(rc.validate_all(schemas))

    no_field = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'enforcement': 'application',
                'target_constraint': {'field': 'missing_field',
                                      'value': 'active'}}]),
    }
    assert 'REL-C-04' in _codes(rc.validate_all(no_field))

    bad_enum = {
        'parent': _obj('parent', fields=[
            {'id': 'scope_status', 'type': 'string',
             'enum_values': [{'value': 'active'}]}]),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'enforcement': 'application',
                'target_constraint': {'field': 'scope_status',
                                      'value': 'not_allowed'}}]),
    }
    assert 'REL-C-04' in _codes(rc.validate_all(bad_enum))


def test_database_enforcement_rejects_view_and_non_id_target():
    schemas = {
        'view_target': _obj('view_target', object_type='view'),
        'code_target': _obj('code_target', fields=[
            {'id': 'code', 'type': 'string', 'unique': True}]),
        'child': _obj(
            'child', fields=[
                {'id': 'view_id', 'type': 'integer'},
                {'id': 'code_id', 'type': 'string'}],
            relations=[
                {
                    'id': 'child_to_view', 'type': 'reference',
                    'target': 'view_target', 'source_field': 'view_id',
                    'cardinality': 'N:1', 'enforcement': 'database'},
                {
                    'id': 'child_to_code', 'type': 'reference',
                    'target': 'code_target', 'source_field': 'code_id',
                    'target_field': 'code', 'cardinality': 'N:1',
                    'enforcement': 'database'},
            ]),
    }
    issues = [item for item in rc.validate_all(schemas)
              if item['code'] == 'REL-C-05']
    assert any('视图' in item['message'] for item in issues)
    assert any('target_field=id' in item['message'] for item in issues)


def test_application_relation_bad_guard_ref_fails():
    view_source = {
        'parent': _obj('parent'),
        'view_source': _obj(
            'view_source', object_type='view',
            fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'view_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'enforcement': 'application'}]),
    }
    assert 'REL-C-08' not in _codes(rc.validate_all(view_source))

    bad_guard = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            guards=[{'name': 'relation_target_exists',
                     'params': {'relation_id': 'ghost_relation'}}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1',
                'enforcement': 'application'}]),
    }
    assert 'REL-C-08' in _codes(rc.validate_all(bad_guard))


def test_duplicate_source_field_and_polymorphic_exception():
    duplicate = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[
                {'id': 'rel_a', 'type': 'reference', 'target': 'parent',
                 'source_field': 'parent_id', 'cardinality': 'N:1'},
                {'id': 'rel_b', 'type': 'reference', 'target': 'parent',
                 'source_field': 'parent_id', 'cardinality': 'N:1'}]),
    }
    assert 'REL-C-06' in _codes(rc.validate_all(duplicate))

    polymorphic = {
        'party_a': _obj('party_a', fields=[{'id': 'kind', 'type': 'string'}]),
        'party_b': _obj('party_b', fields=[{'id': 'kind', 'type': 'string'}]),
        'child': _obj(
            'child', fields=[{'id': 'party_id', 'type': 'integer'}],
            relations=[
                {'id': 'rel_a', 'type': 'reference', 'target': 'party_a',
                 'source_field': 'party_id', 'cardinality': 'N:1',
                 'target_constraint': {'field': 'kind', 'value': 'a'}},
                {'id': 'rel_b', 'type': 'reference', 'target': 'party_b',
                 'source_field': 'party_id', 'cardinality': 'N:1',
                 'target_constraint': {'field': 'kind', 'value': 'b'}}]),
    }
    assert 'REL-C-06' not in _codes(rc.validate_all(polymorphic))


def test_direction_mirror_and_self_reference():
    mismatch = {
        'a': _obj('a', fields=[{'id': 'b_id', 'type': 'integer'}],
                  relations=[{
                      'id': 'a_to_b', 'type': 'reference', 'target': 'b',
                      'source_field': 'b_id', 'cardinality': 'N:1'}]),
        'b': _obj('b', relations=[{
            'id': 'b_to_a', 'type': 'reference', 'target': 'a',
            'source_field': 'id', 'target_field': 'b_id',
            'cardinality': 'N:1'}]),
    }
    assert 'REL-C-07' in _codes(rc.validate_all(mismatch))

    self_ref = {
        'node': _obj(
            'node', fields=[{'id': 'parent_id', 'type': 'integer'}],
            relations=[{
                'id': 'node_to_parent', 'type': 'reference', 'target': 'node',
                'source_field': 'parent_id', 'cardinality': 'N:1'}]),
    }
    assert 'REL-C-07' not in _codes(rc.validate_all(self_ref))


def test_coverage_and_exemption_constraints():
    uncovered = {'child': _obj(
        'child', fields=[{'id': 'customer_id', 'type': 'integer'}])}
    assert 'REL-C-10' in _codes(rc.validate_all(uncovered))

    exempt_fields = {
        'id': 'customer_id', 'type': 'integer',
        'relation_exempt_reason': '外部历史弱引用，无数据库外键约束',
        'relation_exempt_owner': 'domain-owner',
        'relation_exempt_expiry': '2027-06-30'}
    exempted = {'child': _obj('child', fields=[dict(exempt_fields)])}
    assert _codes(rc.validate_all(exempted)) == set()

    short_reason = {'child': _obj(
        'child', fields=[{
            'id': 'customer_id', 'type': 'integer',
            'relation_exempt_reason': 'n/a',
            'relation_exempt_owner': 'domain-owner',
            'relation_exempt_expiry': '2027-06-30'}])}
    codes = _codes(rc.validate_all(short_reason))
    assert 'REL-C-11' in codes and 'REL-C-10' in codes

    missing_governance = {'child': _obj(
        'child', fields=[{
            'id': 'customer_id', 'type': 'integer',
            'relation_exempt_reason': '缺少责任人与到期日的豁免'}])}
    assert 'REL-C-11' in _codes(rc.validate_all(missing_governance))

    conflict = {
        'parent': _obj('parent'),
        'child': _obj(
            'child', fields=[{
                'id': 'parent_id', 'type': 'integer',
                'relation_exempt_reason': '已有关系却仍声明豁免理由',
                'relation_exempt_owner': 'domain-owner',
                'relation_exempt_expiry': '2027-06-30'}],
            relations=[{
                'id': 'child_to_parent', 'type': 'reference', 'target': 'parent',
                'source_field': 'parent_id', 'cardinality': 'N:1'}]),
    }
    assert 'REL-C-11' in _codes(rc.validate_all(conflict))


def test_party_merge_policy_and_enum():
    base = {
        'party': _obj('party', fields=[{'id': 'party_type', 'type': 'string'}]),
        'child': _obj(
            'child', fields=[{'id': 'party_id', 'type': 'integer'}],
            relations=[{
                'id': 'child_to_party', 'type': 'reference', 'target': 'party',
                'source_field': 'party_id', 'cardinality': 'N:1'}]),
    }
    assert 'REL-C-09' in _codes(rc.validate_all(base))

    invalid = json.loads(json.dumps(base))
    invalid['child']['relations'][0]['merge_policy'] = 'unknown_policy'
    assert 'REL-C-09' in _codes(rc.validate_all(invalid))

    valid = json.loads(json.dumps(base))
    valid['child']['relations'][0]['merge_policy'] = 'redirect'
    assert _codes(rc.validate_all(valid)) == set()


def test_normalize_helpers_and_issue_shape():
    assert rc.normalize_cardinality('N:N') == 'N:M'
    assert rc.normalize_cardinality('N:1') == 'N:1'
    assert rc.normalize_on_delete('CASCADE') == 'cascade'
    assert rc.normalize_on_delete('RESTRICT') == 'restrict'
    item = rc.issue('REL-C-10', object='example_object', field='customer_id',
                    message='msg', hint='hint')
    assert set(item) == {
        'code', 'error_code', 'severity', 'object', 'relation', 'field',
        'target', 'message', 'hint'}
    assert item['error_code'] == 'REL_C_COVERAGE'


def test_metadata_keys_and_consumer_registered():
    assert rc.RELATION_KEYS == declaration_schema.KNOWN_KEYS['relation_item']
    assert 'field.relation_exempt_reason' in declaration_consumers.CONSUMERS
    assert 'relation_exempt_reason' in {f.name for f in MetaField.__dataclass_fields__.values()}
    rules = set(rc.RULES)
    assert set(rc.RULE_META) == rules
    assert set(rc.ERROR_CODES) == rules
