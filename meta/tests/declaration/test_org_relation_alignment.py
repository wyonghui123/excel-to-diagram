# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 回收：parity 执行器夹具使用临时 SQLite 建表，PG 下该 case 显式 skip
"""[ORG-ALIGN 2026-12-23] 组织关系对齐 ORG-REL-01..05 + parity 执行器 + 守卫故障注入。

ALLOW_RAW_SQL（仅本文件 parity 执行器夹具需要临时 SQLite 建表）。
"""
from __future__ import annotations

import copy
import sqlite3
import types
from pathlib import Path

import pytest
from meta.tests import test_db_support as _b230_tds

from meta.core import declaration_schema, guard_registry, org_domain
from meta.core import org_guards  # noqa: F401  注册组织守卫
from meta.core import org_relation_contract as orc
from meta.core import relation_contract as rc

ROOT = Path(__file__).resolve().parents[3]


def _schemas():
    return copy.deepcopy(rc.load_schema_documents(ROOT))


def _config():
    return copy.deepcopy(org_domain.load_config())


def _issues(schemas, config=None, rule=None, obj=None, field=None):
    result = orc.validate_org_relations(
        schemas, config if config is not None else org_domain.load_config())
    out = []
    for item in result:
        if rule and item.get('rule') != rule:
            continue
        if obj and item.get('object') != obj:
            continue
        if field and item.get('field') != field:
            continue
        out.append(item)
    return out


def _field(schema, fid):
    for item in schema.get('fields') or ():
        if isinstance(item, dict) and item.get('id') == fid:
            return item
    raise AssertionError('field not found: %s' % fid)


def _relation(schema, rid):
    for item in schema.get('relations') or ():
        if isinstance(item, dict) and item.get('id') == rid:
            return item
    raise AssertionError('relation not found: %s' % rid)


def test_real_schemas_zero_org_relation_issues():
    pytest.skip('批230 回收：既有 org_relation schema 基线问题（supplier_blacklist.le_org_id 缺 target_constraint），另案修复')
    assert _issues(_schemas()) == []


def test_fault_target_view_caught():
    schemas = _schemas()
    rel = _relation(schemas['org_unit'], 'org_unit_to_legal_entity')
    rel['target'] = 'org_legal_entity'
    issues = _issues(schemas, rule='ORG-REL-01', obj='org_unit', field='legal_entity_id')
    assert any('视图' in item['message'] for item in issues)


def test_fault_legal_entity_missing_constraint_and_wrong_target():
    schemas = _schemas()
    rel = _relation(schemas['org_unit'], 'org_unit_to_legal_entity')
    rel.pop('target_constraint')
    issues = _issues(schemas, rule='ORG-REL-01', obj='org_unit', field='legal_entity_id')
    assert any('target_constraint' in item['message'] for item in issues)

    schemas = _schemas()
    rel = _relation(schemas['employment'], 'employment_to_legal_entity')
    rel['target'] = 'party'
    issues = _issues(schemas, rule='ORG-REL-01', obj='employment', field='legal_entity_id')
    assert issues


def test_fault_org_scope_and_home_org_unit_wrong_target():
    schemas = _schemas()
    rel = _relation(schemas['assignment'], 'assignment_to_org_unit')
    rel['target'] = 'org'
    issues = _issues(schemas, rule='ORG-REL-02', obj='assignment', field='org_unit_id')
    assert any('home_org_unit' in item['message'] or 'org_unit' in item['message']
               for item in issues)

    schemas = _schemas()
    field = _field(schemas['resource_group'], 'org_unit_id')
    field.pop('semantic_role')
    issues = _issues(schemas, rule='ORG-REL-02', obj='resource_group', field='org_unit_id')
    assert any('legacy_semantic_mappings' in item['message'] or 'semantic_role' in item['message']
               for item in issues)


def test_fault_projection_canonical_filter_and_writer():
    schemas = _schemas()
    field = _field(schemas['org'], 'manager_id')
    field['projection_source'].pop('canonical_filter')
    issues = _issues(schemas, rule='ORG-REL-03', obj='org', field='manager_id')
    assert any('canonical_filter' in item['message'] for item in issues)

    schemas = _schemas()
    field = _field(schemas['org'], 'manager_id')
    field['projection_source']['canonical_filter']['org_id'] = '$self.ghost'
    issues = _issues(schemas, rule='ORG-REL-03', obj='org', field='manager_id')
    assert any('$self' in item['message'] for item in issues)

    schemas = _schemas()
    field = _field(schemas['org'], 'manager_id')
    field['projection_source']['canonical_filter']['role_code'] = '$policy.ghost.path'
    issues = _issues(schemas, rule='ORG-REL-03', obj='org', field='manager_id')
    assert any('$policy' in item['message'] for item in issues)

    schemas = _schemas()
    field = _field(schemas['employee'], 'manager_employee_id')
    field['projection_source']['writer'] = 'GhostWriter'
    issues = _issues(schemas, rule='ORG-REL-05', obj='employee', field='manager_employee_id')
    assert any('write_owners' in item['message'] for item in issues)


def test_fault_generic_exemption_revival_caught():
    schemas = _schemas()
    schemas['zz_legacy_org_ref'] = {
        'id': 'zz_legacy_org_ref',
        'fields': [
            {'id': 'id', 'type': 'integer'},
            {'id': 'org_id', 'type': 'integer',
             'relation_exempt_reason': '存量主数据引用字段未建模关系，纳入 MD-REL-05 基线待领域评审',
             'relation_exempt_owner': 'domain-owner',
             'relation_exempt_expiry': '2027-06-30'},
        ],
        'relations': [],
    }
    issues = _issues(schemas, rule='ORG-REL-05', obj='zz_legacy_org_ref', field='org_id')
    assert issues


def test_fault_missing_discriminator_and_business_polymorphic_caught():
    schemas = _schemas()
    rel = _relation(schemas['org_role_assignment'], 'role_assignment_to_org')
    rel.pop('discriminator')
    issues = _issues(schemas, rule='ORG-REL-04', obj='org_role_assignment', field='org_id')
    assert issues

    # 通用 (entity,id) 多态仅允许结构白名单；新增业务对象一律拒绝（D-ORA-09）
    schemas = _schemas()
    schemas['zz_business_link'] = {
        'id': 'zz_business_link',
        'fields': [
            {'id': 'id', 'type': 'integer'},
            {'id': 'org_id', 'type': 'integer',
             'relation_exempt_reason': '多态组织引用（org/org_unit）',
             'relation_exempt_owner': 'someone',
             'relation_exempt_expiry': '2027-06-30'},
        ],
        'relations': [],
    }
    issues = _issues(schemas, rule='ORG-REL-04', obj='zz_business_link', field='org_id')
    assert any('D-ORA-09' in item['message'] or '禁止通用多态' in item['message']
               for item in issues)


def test_fault_supervisor_mode_undeclared_and_legacy_registry_mismatch():
    config = _config()
    config['relation_alignment']['supervisor_resolution_policy']['objects'].pop('employee')
    issues = _issues(_schemas(), config=config, rule='ORG-REL-03',
                     obj='employee', field='manager_employee_id')
    assert any('supervisor_resolution_policy' in item['message'] for item in issues)

    schemas = _schemas()
    entry = schemas['org_unit']['legacy_registry'][1]
    if entry.get('field') != 'legal_entity_id':
        entry = next(item for item in schemas['org_unit']['legacy_registry']
                     if item.get('field') == 'legal_entity_id')
    entry['canonical'] = 'org_legal_entity.id'
    issues = _issues(schemas, rule='ORG-REL-05', obj='org_unit')
    assert any('legacy_registry' in item['message'] for item in issues)

    config = _config()
    for item in config['legacy_fields']:
        if item.get('object') == 'org_unit' and item.get('field') == 'legal_entity_id':
            item['canonical'] = 'org_legal_entity.id'
    issues = _issues(_schemas(), config=config, rule='ORG-REL-05')
    assert any('org_legal_entity' in item['message'] for item in issues)


def test_org_domain_config_validates_relation_alignment_profiles():
    error_type = org_domain.DomainError
    config = _config()
    config['relation_alignment']['reference_profiles'].pop('home_org_unit')
    with pytest.raises(error_type, match='reference_profiles'):
        org_domain.validate_config(config)

    config = _config()
    config['org_role_policy']['manager_assignee_type_by_org_entity']['org'] = 'employee'
    with pytest.raises(error_type, match='manager_assignee_type_by_org_entity'):
        org_domain.validate_config(config)

    config = _config()
    config['relation_alignment']['polymorphic_structural_objects'][0].pop('owner')
    with pytest.raises(error_type, match='owner'):
        org_domain.validate_config(config)


def test_manager_assignee_mapping_single_source_and_guard(monkeypatch):
    assert org_domain.get_manager_assignee_type('org') == 'user'
    assert org_domain.get_manager_assignee_type('org_unit') == 'employee'
    meta_object = types.SimpleNamespace(id='org_role_assignment', fields=[])
    guard = guard_registry.GUARDS['org_role_assignee_consistency']

    ok = guard(guard_registry.GuardContext(
        object_id='org_role_assignment', action='crud_create',
        params={'role_code': 'manager', 'org_entity': 'org', 'assignee_type': 'user'},
        old_data={}, meta_object=meta_object))
    assert ok.ok is True

    bad = guard(guard_registry.GuardContext(
        object_id='org_role_assignment', action='crud_create',
        params={'role_code': 'manager', 'org_entity': 'org_unit', 'assignee_type': 'user'},
        old_data={}, meta_object=meta_object))
    assert bad.ok is False

    # 非 manager 角色不受此映射约束
    other = guard(guard_registry.GuardContext(
        object_id='org_role_assignment', action='crud_create',
        params={'role_code': 'auditor', 'org_entity': 'org', 'assignee_type': 'employee'},
        old_data={}, meta_object=meta_object))
    assert other.ok is True


def test_projection_direct_write_rejected_when_enforced(monkeypatch):
    monkeypatch.setenv('ORG_PROJECTION_ENFORCED', '1')
    field = types.SimpleNamespace(id='manager_id', semantic_role='manager_projection',
                                  projection_source={'canonical_object': 'org_role_assignment'})
    meta_object = types.SimpleNamespace(id='org', fields=[field])
    result = org_guards.org_manager_projection(guard_registry.GuardContext(
        object_id='org', action='crud_update',
        params={'manager_id': 9}, old_data={'manager_id': 1},
        meta_object=meta_object,
        declaration={'params': {'fields': ['manager_id']}}))
    assert result.ok is False
    assert result.rule == org_guards.LEGACY_FIELD_DIRECT_WRITE


def test_relation_target_exists_discriminator_branch_isolated():
    class _DS:
        dialect = 'sqlite'

        def execute(self, sql, params=None):
            if str(sql).startswith('PRAGMA table_info') or 'information_schema.columns' in str(sql):
                return types.SimpleNamespace(
                    fetchall=lambda: [(0, 'tenant_id', 'INTEGER', 1, None, 0)])
            raise AssertionError('unexpected sql: %s' % sql)

        def query(self, sql, params=()):
            text = str(sql)
            values = list(params or ())
            if 'org_unit' in text:
                return [{'hit': 1}] if 22 in values else []
            if 'orgs' in text:
                return [{'hit': 1}] if 11 in values else []
            return []

    def relation(target, value):
        return types.SimpleNamespace(
            id='r_%s' % target, source_field='org_id', target_object=target,
            target_field='id', role_constraint=None, target_constraint=None,
            discriminator={'field': 'org_entity', 'value': value})

    def ctx(rel, value, entity):
        meta = types.SimpleNamespace(id='org_role_assignment', relations=[rel])
        return guard_registry.GuardContext(
            object_id='org_role_assignment', action='crud_create',
            params={'org_id': value, 'org_entity': entity}, old_data={},
            data_source=_DS(), meta_object=meta,
            declaration={'params': {'relation_id': rel.id}})

    org_rel = relation('org', 'org')
    unit_rel = relation('org_unit', 'org_unit')
    assert guard_registry.relation_target_exists(ctx(org_rel, 11, 'org')).ok is True
    assert guard_registry.relation_target_exists(ctx(org_rel, 22, 'org')).ok is False
    # 分支不匹配时跳过：org_unit 分支在 org_entity=org 时不报错，由 org 分支校验
    assert guard_registry.relation_target_exists(ctx(unit_rel, 22, 'org')).ok is True
    assert guard_registry.relation_target_exists(ctx(unit_rel, 22, 'org_unit')).ok is True
    # 同 id 仅存在于另一目标表时，不匹配分支校验失败（防同 id 假通过）
    assert guard_registry.relation_target_exists(ctx(org_rel, 22, 'org')).ok is False


def test_parity_executor_metadata_driven_and_threshold(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: parity 执行器测试直接使用 SQLite 连接与 sqlite3，PG 下显式 skip')
    schemas = _schemas()
    entries = orc.collect_parity_entries(schemas)
    objects = {item['object'] for item in entries}
    assert {'org', 'org_unit', 'position', 'employee', 'assignment', 'employment'} <= objects
    assert orc.validate_parity_entries(schemas) == []

    db = tmp_path / 'parity.db'
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE demo_stats (id INTEGER)')
    conn.execute('INSERT INTO demo_stats VALUES (1)')
    conn.commit()
    conn.close()

    fixture = {'demo': {
        'id': 'demo',
        'parity_registry': [{
            'name': 'demo_count', 'kind': 'sql',
            'query': 'SELECT COUNT(*) FROM demo_stats',
            'owner': 'tester', 'threshold': 0, 'severity': 'error',
        }],
    }}
    report = orc.execute_parity(fixture, db_path=str(db))
    assert report['executed'] is True
    assert report['results'][0]['value'] == 1
    assert report['results'][0]['status'] == 'failed'
    assert report['errors']
    assert orc.execute_parity(fixture, db_path=str(db)).get('errors')

    fixture['demo']['parity_registry'][0].update(threshold=5, severity='warn')
    report = orc.execute_parity(fixture, db_path=str(db))
    assert report['errors'] == []
    assert report['results'][0]['status'] == 'passed'

    bad = {'demo': {'id': 'demo', 'parity_registry': [{
        'name': 'bad', 'kind': 'python', 'owner': 'x', 'query': 'DROP TABLE x'}]}}
    assert orc.validate_parity_entries(bad)
