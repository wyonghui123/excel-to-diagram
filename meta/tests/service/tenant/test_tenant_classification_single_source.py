# -*- coding: utf-8 -*-
"""WP3 租户分类单一真源测试（spec-tenant-defense-hardening-2026-12-23）。"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
import yaml

from meta.core import tenancy
from meta.core.tenant_tables_generated import (
    SCHEMA_EXEMPT_TABLES,
    SCHEMA_PLATFORM_TABLES,
    SCHEMA_SHARED_TABLES,
    SCHEMA_TENANT_TABLES,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]


def test_generated_sets_match_generator_output():
    sys.path.insert(0, str(ROOT))
    from tools import gen_tenant_tables

    buckets, _skipped, _gaps = gen_tenant_tables.collect()
    assert set(SCHEMA_TENANT_TABLES) == buckets['tenant']
    assert set(SCHEMA_EXEMPT_TABLES) == buckets['exempt']
    assert set(SCHEMA_SHARED_TABLES) == buckets['shared']
    assert set(SCHEMA_PLATFORM_TABLES) == buckets['platform']
    content = gen_tenant_tables.render(buckets)
    target = ROOT / 'meta' / 'core' / 'tenant_tables_generated.py'
    assert target.read_text(encoding='utf-8') == content


def test_tenancy_has_no_handwritten_platform_collection():
    source = (ROOT / 'meta' / 'core' / 'tenancy.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if not any(n in ('PLATFORM_TABLES', 'EXEMPT_TABLES') for n in names):
            continue
        value = node.value
        # 不允许直接字面量集合 / frozenset({...}) 手写集合
        if isinstance(value, (ast.Set, ast.Dict)):
            pytest.fail('%s 仍然手写集合字面量' % names)
        if isinstance(value, ast.Call) and value.args:
            first = value.args[0]
            if isinstance(first, (ast.Set, ast.Dict, ast.Call)):
                pytest.fail('%s 仍然手写集合' % names)


def test_all_schema_tables_uniquely_classified():
    sets = {
        'tenant': set(SCHEMA_TENANT_TABLES),
        'platform': set(SCHEMA_PLATFORM_TABLES),
        'exempt': set(SCHEMA_EXEMPT_TABLES),
        'shared': set(SCHEMA_SHARED_TABLES),
    }
    names = list(sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            assert not (sets[a] & sets[b]), '%s/%s overlap: %s' % (a, b, sorted(sets[a] & sets[b]))

    # 生成器 collect() 已校验每张 schema 表唯一归类；这里校验分类函数与生成集合一致
    for table in sets['tenant']:
        assert tenancy.classify_table(table) == 'tenant'
    for table in sets['platform']:
        assert tenancy.classify_table(table) == 'platform'
    for table in sets['exempt']:
        assert tenancy.classify_table(table) == 'exempt'
    for table in sets['shared']:
        assert tenancy.classify_table(table) == 'platform'


def test_classify_table_four_states():
    assert tenancy.classify_table('sales_orders') == 'tenant'
    assert tenancy.classify_table('menus') == 'platform'
    assert tenancy.classify_table('reason_codes') == 'platform'
    assert tenancy.classify_table('attribute_definitions') == 'exempt'
    assert tenancy.classify_table('zz_not_declared_anywhere') == 'unknown'
    assert tenancy.classify_table('') == 'unknown'
    # unknown fail-closed：is_tenant_scoped 按租户表处理
    assert tenancy.is_tenant_scoped('zz_not_declared_anywhere') is True
    assert tenancy.is_tenant_scoped('menus') is False


def test_resolve_object_tenancy_preserves_shared():
    """[tenant-bo M0] shared 不再折叠成 tenant/platform；运行期隔离判定仍非租户。"""
    shared_doc = {
        'id': 'stock_segment_stocking_policy',
        'table_name': 'stock_segment_stocking_policies',
        'tenancy': 'shared',
        'tenancy_reason': '平台共享配置',
    }
    assert tenancy.resolve_object_tenancy(shared_doc) == 'shared'
    assert tenancy.registry_tenancy('stock_segment_stocking_policies') == 'shared'
    assert tenancy.is_tenant_scoped('stock_segment_stocking_policies') is False
    assert tenancy.classify_table('stock_segment_stocking_policies') == 'platform'

    tenant_doc = {'table_name': 'sales_orders'}
    assert tenancy.resolve_object_tenancy(tenant_doc) == 'tenant'
    platform_doc = {'table_name': 'menus'}
    assert tenancy.resolve_object_tenancy(platform_doc) == 'platform'
    exempt_doc = {'table_name': 'attribute_definitions'}
    assert tenancy.resolve_object_tenancy(exempt_doc) == 'exempt'


def test_derive_object_kind_from_declared_flags():
    assert tenancy.derive_object_kind({'persistent': False}) == 'meta_config'
    assert tenancy.derive_object_kind({'is_view': True}) == 'view_alias'
    assert tenancy.derive_object_kind({'object_type': 'view'}) == 'view_alias'
    assert tenancy.derive_object_kind({'table_name': 'sales_orders'}) == 'bo_table'
    assert tenancy.derive_object_kind({'persistent': True, 'is_view': False}) == 'bo_table'


def test_rotating_classification_change_triggers_check_failure(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT))
    from tools import gen_tenant_tables

    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    (schema_dir / 'demo.yaml').write_text(
        'table_name: demo_widgets\ntenancy: tenant\n', encoding='utf-8')
    target = tmp_path / 'generated.py'
    # 生成一次基线
    monkeypatch.setattr(gen_tenant_tables, 'SCHEMA_DIR', schema_dir)
    monkeypatch.setattr(gen_tenant_tables, 'TARGET', target)
    monkeypatch.setattr(gen_tenant_tables, '_legacy_tenant_tables', lambda: set())
    monkeypatch.setattr(gen_tenant_tables, '_load_legacy_exceptions', lambda: ({}, []))
    monkeypatch.setattr(sys, 'argv', ['gen_tenant_tables.py'])
    assert gen_tenant_tables.main() == 0

    # 旋转分类：tenant -> platform（带理由），--check 必须失败
    (schema_dir / 'demo.yaml').write_text(
        'table_name: demo_widgets\ntenancy: platform\ntenancy_reason: demo\n',
        encoding='utf-8')
    monkeypatch.setattr(sys, 'argv', ['gen_tenant_tables.py', '--check'])
    assert gen_tenant_tables.main() == 1
