# -*- coding: utf-8 -*-
"""[REL-C 2026-12-23] P2：声明 fail-closed、生成器/守卫兑现、ssot 检查与豁免迁移。"""
from __future__ import annotations

import types
from pathlib import Path

from meta.core import declaration_schema, guard_registry, relation_contract as rc
from meta.core import exemption_registry, schema_generator
from meta.core.declaration_schema import ERROR, validate_declaration
from meta.core.interceptors.declarative_guard_interceptor import (
    DeclarativeGuardInterceptor,
)
from meta.tools import declaration_gate, metadata_model_lint, ssot_lint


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

        def execute(self, sql, params=None):
            if str(sql).startswith('PRAGMA table_info') or 'information_schema.columns' in str(sql):
                return types.SimpleNamespace(fetchall=lambda: [])
            raise AssertionError('unexpected sql: %s' % sql)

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
    assert not hasattr(metadata_model_lint, 'MDM_INTERNAL_EXEMPT')
    assert not hasattr(metadata_model_lint, 'MDM_MASTERED_BY_EXEMPT')
    assert not hasattr(metadata_model_lint, 'STATE_MACHINE_EXEMPT')
    result = metadata_model_lint.run_lint()
    assert result['ok'] is True
    assert result['summary']['exemptions'].get('L-M8') == 10
    assert result['summary']['exemptions'].get('L-M4') == 9
    assert result['summary']['exemptions'].get('L-M5') == 3
    assert all(str(item.get('reason') or '').strip()
               for item in result['exemptions'])
    assert all(str(item.get('owner') or '').strip()
               and str(item.get('expiry') or '').strip()
               for item in result['exemptions'])


def test_metadata_exemptions_fail_closed_when_registry_entry_invalid(monkeypatch):
    monkeypatch.setattr(exemption_registry, 'metadata_exemptions',
                        lambda root=None: {})
    result = metadata_model_lint.run_lint()
    assert result['ok'] is False
    assert any('master_data_profile' in str(item.get('message') or '')
               for item in result['violations'])


def test_exemption_registry_requires_owner_expiry_and_valid_rule(tmp_path):
    path = tmp_path / 'meta' / 'schemas' / 'org_scope_exemptions.yaml'
    path.parent.mkdir(parents=True)
    path.write_text(
        'exemptions:\n'
        '  - object: demo_obj\n'
        '    reason: 历史边界\n'
        'metadata_exemptions:\n'
        '  - rule: L-M4\n'
        '    object: demo_obj\n'
        '    field: master_data_profile\n'
        '    reason: 演示\n'
        '  - rule: L-M5\n'
        '    object: demo_obj\n'
        '    field: states\n'
        '    reason: 过期项\n'
        '    owner: x\n'
        '    expiry: "2020-01-01"\n',
        encoding='utf-8')
    errors = exemption_registry.validate_registry(tmp_path)
    joined = ' '.join(errors)
    assert '缺少 owner' in joined
    assert '缺少 expiry' in joined
    assert '豁免已过期' in joined
    assert exemption_registry.metadata_exemptions(tmp_path) == {}
    assert exemption_registry.validate_registry() == []


def test_declaration_gate_consumer_symbol_import_validation(monkeypatch):
    monkeypatch.setattr(
        declaration_gate, 'CONSUMERS',
        {'demo': ['meta.services.no_such_module_xyz.symbol']})
    errors = declaration_gate.collect_consumer_errors()
    assert any('consumer_import' in item
               and ('不存在' in item or '无法导入' in item)
               for item in errors)


def test_declaration_gate_baseline_only_shrinks(monkeypatch, tmp_path):
    schema_file = tmp_path / 'demo.yaml'
    schema_file.write_text(
        'id: demo\nname: 演示\nfields: []\nallow_reserve: true\n',
        encoding='utf-8')
    data = {'id': 'demo', 'name': '演示', 'fields': [], 'allow_reserve': True}
    issue = next(item for item in validate_declaration(data, source='demo.yaml')
                 if item.level == ERROR)
    fingerprint = issue.fingerprint()

    declaration_gate._ERROR_CACHE.clear()
    declaration_gate._BASELINE_STALE_CACHE.clear()
    monkeypatch.setattr(declaration_gate, 'load_baseline', lambda: [])
    errors = declaration_gate.collect_errors(str(tmp_path))
    assert any('DECLARATION_UNKNOWN_KEY' in message
               for _file, _path, message in errors)

    declaration_gate._ERROR_CACHE.clear()
    declaration_gate._BASELINE_STALE_CACHE.clear()
    monkeypatch.setattr(declaration_gate, 'load_baseline',
                        lambda: [fingerprint])
    assert declaration_gate.collect_errors(str(tmp_path)) == []
    assert declaration_gate.baseline_stale(str(tmp_path)) == []

    # 基线里多出的历史指纹只能提示清理，不能阻止新未知键失败
    declaration_gate._ERROR_CACHE.clear()
    declaration_gate._BASELINE_STALE_CACHE.clear()
    monkeypatch.setattr(declaration_gate, 'load_baseline',
                        lambda: [fingerprint, 'gone.yaml|x|x'])
    schema_file.write_text(
        'id: demo\nname: 演示\nfields: []\nallow_direct: true\n',
        encoding='utf-8')
    declaration_gate._ERROR_CACHE.clear()
    declaration_gate._BASELINE_STALE_CACHE.clear()
    errors = declaration_gate.collect_errors(str(tmp_path))
    assert any('DECLARATION_UNKNOWN_KEY' in message
               for _file, _path, message in errors)
    assert 'gone.yaml|x|x' in declaration_gate.baseline_stale(str(tmp_path))


def test_artifact_registry_hooks_wired_for_all_generated_files():
    root = Path(__file__).resolve().parents[3]
    result = ssot_lint.collect_artifact_report(root)
    assert result['ok'] is True, result['errors']
    assert result.get('unwired') == []
    assert len(result['entries']) == 12
    config = (root / '.pre-commit-config.yaml').read_text(encoding='utf-8')
    for entry in result['entries']:
        hook = entry.get('precommit_hook')
        assert hook
        assert ('id: %s' % hook) in config


def test_metadata_lint_source_has_no_anonymous_exemption_constants():
    import re
    source = Path(metadata_model_lint.__file__).read_text(encoding='utf-8')
    assert not re.search(
        r'(?m)^\s*[A-Z][A-Z0-9_]*EXEMPT[A-Z0-9_]*\s*=', source)
    for token in ('MDM_INTERNAL_EXEMPT', 'MDM_MASTERED_BY_EXEMPT',
                  'STATE_MACHINE_EXEMPT', 'FOREIGN_KEY_EXEMPT'):
        assert token not in source


def test_fast_delegate_hooks_all_exist_in_precommit_config():
    root = Path(__file__).resolve().parents[3]
    config = (root / '.pre-commit-config.yaml').read_text(encoding='utf-8')
    assert ssot_lint.FAST_DELEGATE_HOOKS
    for check_id, hook in ssot_lint.FAST_DELEGATE_HOOKS.items():
        assert hook, check_id
        assert ('id: %s' % hook) in config, (check_id, hook)


def test_exemption_ledger_fails_closed_without_owner_or_expiry(tmp_path):
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    (schema_dir / 'demo.yaml').write_text(
        'id: demo\nname: 演示\nfields:\n'
        '  - id: parent_id\n'
        '    relation_exempt_reason: 历史外部引用暂不建模关系\n',
        encoding='utf-8')
    ledger = ssot_lint._collect_exemption_ledger(tmp_path, {})
    assert ledger['missing_owner'] == 1
    assert ledger['missing_expiry'] == 1
    joined = ' '.join(ledger['errors'])
    assert '豁免缺少 owner' in joined
    assert '豁免缺少 expiry' in joined


def test_artifact_drift_check_fails_closed(monkeypatch):
    monkeypatch.setattr(
        ssot_lint, 'collect_artifact_report',
        lambda root: {'ok': True, 'errors': [], 'entries': [{
            'path': 'meta/generated/fake.json',
            'check': 'python -m meta.no_such_module_xyz --check',
        }]})
    result = ssot_lint.artifact_drift_check(Path('.'))
    assert result['ok'] is False
    assert result['artifacts'][0]['returncode'] != 0
    assert any('artifact_drift meta/generated/fake.json 失败' in item
               for item in result['errors'])
