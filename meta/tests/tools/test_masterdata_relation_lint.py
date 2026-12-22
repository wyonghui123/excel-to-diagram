# -*- coding: utf-8 -*-
"""身份/角色关系契约与 metadata 驱动回归测试（MD-IDR 2026-12-22）。"""
from __future__ import annotations

import inspect
from pathlib import Path

import yaml

from meta.tools import masterdata_relation_lint as lint

ROOT = Path(__file__).resolve().parents[3]


def _write_schema(root: Path, name: str, data: dict) -> None:
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / (name + '.yaml')).write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding='utf-8')


def _base_schemas(root: Path) -> None:
    _write_schema(root, 'party', {
        'id': 'party', 'table_name': 'parties',
        'fields': [{'id': 'id'}, {'id': 'name'}, {'id': 'code'}],
        'relations': [],
    })
    _write_schema(root, 'org', {
        'id': 'org', 'table_name': 'orgs',
        'fields': [{'id': 'id'}], 'relations': [],
    })
    _write_schema(root, 'party_relation', {
        'id': 'party_relation', 'table_name': 'party_relations',
        'fields': [{'id': 'id'}, {'id': 'party1_id'}, {'id': 'party2_id'},
                   {'id': 'role'}],
        'relations': [
            {'id': 'party_relation_to_party1', 'target': 'party',
             'source_field': 'party1_id', 'target_field': 'id',
             'cardinality': 'N:1', 'merge_policy': 'relation_dedupe'},
            {'id': 'party_relation_to_party2', 'target': 'party',
             'source_field': 'party2_id', 'target_field': 'id',
             'cardinality': 'N:1', 'merge_policy': 'relation_dedupe'},
        ],
    })


def test_repo_identity_relation_contracts_pass():
    assert lint.collect_issues(ROOT) == []
    assert lint.main(['--root', str(ROOT)]) == 0


def test_relation_lint_catches_missing_target_and_bad_cardinality(tmp_path):
    _base_schemas(tmp_path)
    _write_schema(tmp_path, 'carrier', {
        'id': 'carrier', 'table_name': 'carriers',
        'fields': [{'id': 'id'}, {'id': 'party_id'}, {'id': 'code'}],
        'relations': [{
            'id': 'carrier_to_party', 'target': 'missing_object',
            'source_field': 'party_id', 'target_field': 'id',
            'cardinality': 61,
        }],
    })
    issues = lint.lint_relations(tmp_path)
    rules = {item['rule'] for item in issues}
    assert 'IDR-REL-01' in rules
    assert 'IDR-REL-02' in rules
    assert 'IDR-REL-03' not in rules  # 缺省 database 合法


def test_identity_contract_requires_role_and_snapshot(tmp_path):
    _base_schemas(tmp_path)
    _write_schema(tmp_path, 'customer_account', {
        'id': 'customer_account', 'table_name': 'customer_accounts',
        'fields': [{'id': 'id'}, {'id': 'relation_id'},
                   {'id': 'name'}],
        'relations': [{
            'id': 'customer_account_to_party_relation',
            'target': 'party_relation', 'source_field': 'relation_id',
            'target_field': 'id', 'cardinality': 'N:1',
            'enforcement': 'application',
            'role_constraint': {'field': 'role', 'value': 'vendor'},
            'merge_policy': 'account_relation',
        }],
    })
    issues = lint.collect_issues(tmp_path)
    messages = ' '.join(item['message'] for item in issues)
    assert 'role_constraint 必须为 role=customer' in messages
    assert 'snapshot_source' in messages


def test_relation_target_exists_honors_role_constraint():
    from meta.core.guard_registry import GuardContext, relation_target_exists
    import types

    class _RoleDataSource:
        dialect = 'sqlite'

        def query(self, sql, params=()):
            text = str(sql)
            if 'party_relations' in text and '1 AS hit' in text:
                values = list(params or [])
                if len(values) >= 2:
                    return [{'hit': 1}] if (
                        values[0] == 11 and values[1] == 'customer') else []
                return [{'hit': 1}] if values[:1] in ([11], [12]) else []
            return []

    meta_object = types.SimpleNamespace(
        id='customer_account',
        relations=[types.SimpleNamespace(
            id='customer_account_to_party_relation',
            source_field='relation_id', target='party_relation',
            target_object='party_relation', target_field='id',
            role_constraint={'field': 'role', 'value': 'customer'},
        )])

    def ctx(relation_id):
        return GuardContext(
            object_id='customer_account', action='crud_create',
            params={'relation_id': relation_id}, old_data={},
            data_source=_RoleDataSource(), meta_object=meta_object,
            declaration={'params': {
                'relation_id': 'customer_account_to_party_relation'}})

    assert relation_target_exists(ctx(11)).ok is True
    rejected = relation_target_exists(ctx(12))
    assert rejected.ok is False


def test_resource_subject_consistency_guard_rejects_field_for_kind():
    from meta.core.guard_registry import GuardContext, resource_subject_consistency

    declaration = {'params': {
        'kind_field': 'resource_kind',
        'allowed_fields': {
            'person': ['person_ref', 'party_id'],
            'machine': [],
            'external': ['party_id', 'external_worker_id'],
        },
    }}

    def ctx(data):
        return GuardContext(object_id='resource', action='crud_create',
                            params=data, declaration=declaration)

    assert resource_subject_consistency(ctx(
        {'resource_kind': 'person', 'party_id': 1})).ok is True
    assert resource_subject_consistency(ctx(
        {'resource_kind': 'machine', 'party_id': 1})).ok is False
    assert resource_subject_consistency(ctx(
        {'resource_kind': 'external', 'party_id': 1,
         'external_worker_id': 2})).ok is True


def test_party_relations_schema_and_sql_use_party2_id():
    schema = yaml.safe_load(
        (ROOT / 'meta' / 'schemas' / 'party_relation.yaml').read_text(
            encoding='utf-8'))
    fields = {item['id'] for item in schema['fields']}
    assert {'party1_id', 'party2_id'} <= fields
    assert 'party_id' not in fields

    from meta.services import party_account_service
    from meta.core import master_data_merge
    account_sql = inspect.getsource(party_account_service)
    merge_sql = inspect.getsource(master_data_merge)
    assert 'party_id FROM party_relations' not in account_sql
    assert 'party2_id' in account_sql
    assert 'party_relations WHERE party_id' not in merge_sql
    assert 'r.party_id' not in merge_sql
    assert "WHERE party2_id = ?" in merge_sql


def test_application_enforcement_skips_db_fk():
    pg = (ROOT / 'meta' / 'schemas' / 'generated_schema_pg.sql').read_text(
        encoding='utf-8')
    assert 'ALTER TABLE customer_accounts ADD FOREIGN KEY (relation_id)' not in pg
    assert 'ALTER TABLE vendor_accounts ADD FOREIGN KEY (relation_id)' not in pg
    assert 'ALTER TABLE carriers ADD FOREIGN KEY (party_id) REFERENCES parties(id);' in pg


def test_party_merge_registry_generated_and_consistent():
    from meta.core import party_merge_registry as registry

    assert registry.check_registry(ROOT) == []
    entries = registry.get_entries()
    by_key = {(item['table'], item['source_field']): item for item in entries}
    assert by_key[('customer_accounts', 'relation_id')]['policy'] == 'account_relation'
    assert by_key[('vendor_accounts', 'relation_id')]['policy'] == 'account_relation'
    assert by_key[('carriers', 'party_id')]['policy'] == 'redirect'
    assert by_key[('users', 'party_id')]['policy'] == 'redirect'
    assert by_key[('resources', 'party_id')]['policy'] == 'role_via_subject'
    assert by_key[('party_relations', 'party2_id')]['policy'] == 'relation_dedupe'
    assert by_key[('person_contacts', 'person_id')]['policy'] == 'person_extension'
    assert by_key[('sales_orders', 'ship_to_party_id')]['policy'] == 'preserve_history'


def test_account_guards_declared_and_not_hardcoded_wiring():
    from meta.core.party_merge_registry import load_schemas

    schemas = load_schemas(ROOT)
    expected = {
        'customer_account': 'customer_account_to_party_relation',
        'vendor_account': 'vendor_account_to_party_relation',
    }
    for object_id, relation_id in expected.items():
        guards = schemas[object_id].get('guards') or []
        assert any(
            isinstance(guard, dict)
            and guard.get('name') == 'relation_target_exists'
            and (guard.get('params') or {}).get('relation_id') == relation_id
            for guard in guards), object_id
    wiring = (ROOT / 'meta' / 'api' / 'wiring.py').read_text(encoding='utf-8')
    assert 'register_interceptor(PartyAccountGuardInterceptor())' not in wiring


def test_party_reference_active_and_merged_readonly_guard():
    from meta.core.guard_registry import (
        GuardContext, merged_source_readonly, party_reference_active,
    )

    class _MergedDataSource:
        dialect = 'sqlite'

        def query(self, sql, params=()):
            text = str(sql)
            values = list(params or [])
            first = values[0] if values else None
            if 'FROM party_relations' in text:
                if first == 11:
                    return [{'party2_id': 1, 'status': 'inactive',
                             'merged_into_party_id': 2}]
                if first == 12:
                    return [{'party2_id': 2, 'status': 'active',
                             'merged_into_party_id': None}]
            if 'FROM person_profiles' in text:
                if first == 51:
                    return [{'status': 'inactive',
                             'merged_into_party_id': 2}]
                return [{'status': 'active', 'merged_into_party_id': None}]
            if 'FROM parties' in text:
                if first == 1:
                    return [{'status': 'inactive',
                             'merged_into_party_id': 2}]
                if first == 2:
                    return [{'status': 'active',
                             'merged_into_party_id': None}]
            return []

    ds = _MergedDataSource()
    declaration = {'params': {
        'fields': ['party_id'],
        'relation_fields': ['relation_id'],
        'profile_fields': ['person_ref'],
    }}

    def ctx(data, row_id=None):
        return GuardContext(object_id='carrier', action='crud_update',
                            params=data, data_source=ds, row_id=row_id,
                            declaration=declaration)

    assert party_reference_active(ctx({'party_id': 1})).ok is False
    assert party_reference_active(ctx({'party_id': 2})).ok is True
    assert party_reference_active(ctx({'relation_id': 11})).ok is False
    assert party_reference_active(ctx({'relation_id': 12})).ok is True
    assert party_reference_active(ctx({'person_ref': 51})).ok is False
    assert merged_source_readonly(ctx({}, row_id=1)).ok is False
    assert merged_source_readonly(ctx({}, row_id=2)).ok is True


def test_party_reference_guards_declared_on_role_schemas():
    from meta.core.party_merge_registry import load_schemas

    schemas = load_schemas(ROOT)
    for object_id in ('customer_account', 'vendor_account', 'carrier',
                      'user', 'resource'):
        guards = schemas[object_id].get('guards') or []
        assert any(isinstance(guard, dict)
                   and guard.get('name') == 'party_reference_active'
                   for guard in guards), object_id
    party_guards = schemas['party'].get('guards') or []
    assert any(isinstance(guard, dict)
               and guard.get('name') == 'merged_source_readonly'
               for guard in party_guards)
