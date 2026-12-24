# -*- coding: utf-8 -*-
"""[tenant-bo M0 2026-12-24] tenancy 策略/描述符防漂移测试（B1/B2/B5）。

依据: docs/specs/spec-tenant-bo-generalization-2026-12-24.md §12.4 M0 / §12.8。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml

from meta.core import identity_meta_model as identity_model
from meta.core import tenancy
from meta.core import tenancy_meta_model as model

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]


def _source(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def test_b1_tenancy_rules_have_single_source():
    """B1：枚举/缺省/reason/registry 集合名只出现在 policy/描述符/tenancy.py。"""
    schema_src = _source('meta/core/schema_generator.py')
    assert 'def resolve_tenancy' not in schema_src
    assert 'resolve_object_tenancy as resolve_tenancy' in schema_src
    assert not re.search(r"\[\s*['\"]tenant['\"]\s*,\s*['\"]platform['\"]", schema_src)

    for rel in ('meta/core/identity_contract.py',
                'meta/masterdata/lint_rules/declarations.py'):
        src = _source(rel)
        assert '_tenancy_kind' not in src, rel
        assert re.search(r"get\(\s*['\"]tenancy['\"]\s*\)\s*or\s*['\"]tenant['\"]", src) is None, rel
        assert 'resolve_object_tenancy' in src, rel

    lint_src = _source('meta/tools/metadata_model_lint.py')
    assert not re.search(r"frozenset\(\s*\{\s*['\"]tenant['\"]", lint_src)
    assert 'VALID_TENANCY' in lint_src

    gen_src = _source('tools/gen_tenant_tables.py')
    assert 'ALLOWED_TENANCY' not in gen_src
    assert 'LEGACY_WITHOUT_SCHEMA_REASONS' not in gen_src
    assert re.search(r"['\"](tenant|platform|exempt|shared)['\"]", gen_src) is None

    from meta.tools import metadata_model_lint

    policy = tenancy.load_tenancy_policy(ROOT)
    assert metadata_model_lint.VALID_TENANCY == frozenset(policy['states'])


def test_b2_policy_version_and_identity_policy_keys_aligned():
    policy = tenancy.load_tenancy_policy(ROOT)
    states = set(policy['states'])
    assert policy['version'] in model.SUPPORTED_POLICY_VERSIONS
    assert model.SUPPORTED_POLICY_VERSIONS == frozenset({policy['version']})
    assert set(policy['require_reason']) <= states
    assert set(policy['registry']['sets']) == states
    assert policy['default_for_missing'] in states

    id_payload = yaml.safe_load(
        (ROOT / identity_model.POLICY_PATH).read_text(encoding='utf-8'))
    assert id_payload['version'] in identity_model.SUPPORTED_POLICY_VERSIONS
    assert identity_model.SUPPORTED_POLICY_VERSIONS == frozenset({id_payload['version']})
    for section in ('tenancy', 'ddl_backing'):
        block = id_payload.get(section)
        if isinstance(block, dict):
            assert set(block) <= states, section

    bad = dict(policy)
    bad['version'] = 999
    with pytest.raises(tenancy.TenancyPolicyError):
        tenancy.validate_tenancy_policy(bad)
    bad_states = dict(policy)
    bad_states['states'] = ['tenant']
    with pytest.raises(tenancy.TenancyPolicyError):
        tenancy.validate_tenancy_policy(bad_states)


def test_b5_descriptor_tokens_bound_and_object_kind_exclusive():
    assert set(model.TOKEN_EVALUATORS) == set(model.EVIDENCE_TOKENS)
    assert all(callable(fn) for fn in model.TOKEN_EVALUATORS.values())

    src = _source('meta/core/tenancy_meta_model.py')
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split('.')[0])
    assert imported <= {'__future__', 'typing'}, imported
    for forbidden in ('open(', 'read_text', 'safe_load', 'load_tenancy_policy'):
        assert forbidden not in src, forbidden
    assert len(re.findall(r"['\"]tenancy\.[a-z_]+['\"]", src)) == len(model.EVIDENCE_TOKENS)

    from meta.core import identity_contract as contract

    seen_kinds = set()
    for rel, doc in contract.iter_schema_documents(ROOT):
        kind = tenancy.derive_object_kind(doc)
        assert kind in ('meta_config', 'view_alias', 'bo_table'), (rel, kind)
        if doc.get('persistent') is False:
            assert kind == 'meta_config', rel
        elif str(doc.get('object_type') or '').lower() == 'view' or doc.get('is_view'):
            assert kind == 'view_alias', rel
        else:
            assert kind == 'bo_table', rel
        seen_kinds.add(kind)
    assert {'meta_config', 'view_alias', 'bo_table'} <= seen_kinds


def test_b5_shared_object_ddl_has_no_tenant_prefix():
    """shared 对象生成结果不含 tenant_id 与租户前缀唯一索引。"""
    from meta.core.models import registry
    from meta.core.schema_generator import SchemaGenerator
    from meta.core.yaml_loader import load_yaml_file

    saved = dict(registry._objects)
    try:
        obj = load_yaml_file(str(ROOT / 'meta/schemas/stock_segment_stocking_policy.yaml'))
        assert obj is not None
        generator = SchemaGenerator('sqlite')
        table_sql = generator.generate_create_table(obj)
        assert 'tenant_id' not in table_sql
        index_sql = '\n'.join(generator.generate_create_index(obj))
        assert 'tenant_id' not in index_sql
        assert ('uq_stock_segment_stocking_policy ON stock_segment_stocking_policies'
                '(stocking_type, stock_segment_type)') in index_sql
    finally:
        registry._objects = saved


def test_m4_metadata_model_lint_reads_tenancy_policy():
    """M4：metadata_model_lint 的枚举/期望映射/reason 规则统一从 tenancy_policy 读取。"""
    from meta.tools import metadata_model_lint as lint

    policy = tenancy.load_tenancy_policy(ROOT)
    assert lint.VALID_TENANCY == frozenset(policy['states'])
    assert lint._require_reason_states() == frozenset(policy['require_reason'])
    assert lint._expected_tenancy('sales_orders') == 'tenant'
    assert lint._expected_tenancy('attribute_definitions') == 'exempt'
    assert lint._expected_tenancy('menus') == 'platform'
    assert lint._expected_tenancy('stock_segment_stocking_policies') == 'shared'
    assert lint._expected_tenancy('no_such_table_xyz') is None

    col = lint._Collector()
    lint._check_l3(
        'x', {'tenancy': 'platform', 'tenancy_reason': ''}, 'demo_platform', col)
    assert any('tenancy_reason' in item['message'] for item in col.violations)

    col2 = lint._Collector()
    lint._check_l3(
        'x', {'table_name': 'stock_segment_stocking_policies',
              'tenancy': 'tenant', 'tenancy_reason': 'r'}, 'stock_wrong', col2)
    assert any('不一致' in item['message'] for item in col2.violations)

    col3 = lint._Collector()
    lint._check_l3('x', {'tenancy': 'tenant'}, 'demo_tenant', col3)
    assert col3.violations == []


def test_m4_meta_config_docs_outside_registry_and_review_na():
    """M4：两份 persistent:false 元配置显式 platform + reason，review 标 not_applicable(meta_config)。"""
    from meta.core import identity_contract as contract
    from meta.core import tenant_tables_generated as generated

    docs = {doc.get('id'): doc for _rel, doc in contract.iter_schema_documents(ROOT)}
    registry_sets = set()
    for state, attr in tenancy.load_tenancy_policy(ROOT)['registry']['sets'].items():
        registry_sets.update(getattr(generated, attr, ()))
    for oid in ('hierarchies', 'dimension_object_mapping'):
        doc = docs[oid]
        assert doc.get('persistent') is False
        assert doc.get('tenancy') == 'platform'
        assert str(doc.get('tenancy_reason') or '').strip()
        assert not doc.get('table_name')
        assert doc.get('table_name') not in registry_sets
        assert tenancy.derive_object_kind(doc) == 'meta_config'

    review = contract.build_review(ROOT)
    by_obj = {item['object']: item for item in review['objects']}
    for oid in ('hierarchies', 'dimension_object_mapping'):
        item = by_obj[oid]
        assert item['status'] == 'not_applicable'
        assert item['applicability']['reason'] == 'meta_config'
    n4 = review['bm6']['N4_platform_identity']
    assert n4['meta_config_not_applicable'] == 2


def test_b5_legacy_exception_registry_metadata_valid():
    entries, issues = tenancy.load_legacy_exceptions(ROOT)
    assert issues == []
    assert len(entries) == 11
    for table, entry in entries.items():
        for key in ('reason', 'owner', 'expires_on'):
            assert str(entry.get(key) or '').strip(), (table, key)


def test_b5_legacy_exception_registry_rejects_bad_metadata(tmp_path):
    bad = tmp_path / 'meta' / 'config' / 'tenancy_exceptions.yaml'
    bad.parent.mkdir(parents=True)
    bad.write_text(
        'version: 1\nlegacy_without_schema:\n'
        '  - table: demo_legacy\n    reason: demo\n    owner: test\n'
        '    expires_on: 2000-01-01\n',
        encoding='utf-8')
    _entries, issues = tenancy.load_legacy_exceptions(tmp_path)
    assert any('已过期' in item for item in issues)
