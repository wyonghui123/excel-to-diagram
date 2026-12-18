# -*- coding: utf-8 -*-
"""[EM-P0] 主数据治理登记表 / manifest / schema API 测试。

依据：docs/specs/spec-masterdata-enterprise-followup-2026-12-18 §2.3 / EM-P0-1/4。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from meta.core.masterdata_registry import (
    MasterDataScopeError,
    build_manifest,
    collect_registry,
    load_scope_config,
    validate_registry,
)
from meta.core.yaml_loader import load_yaml_directory

SCHEMAS_DIR = Path(__file__).resolve().parents[1] / 'schemas'


class MasterDataRegistryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scope = load_scope_config()
        cls.objects = load_yaml_directory(str(SCHEMAS_DIR))
        cls.by_id = {obj.id: obj for obj in cls.objects}

    def test_scope_config_is_single_machine_source(self):
        self.assertEqual(self.scope['version'], 1)
        self.assertEqual(self.scope['kinds'],
                         ['core', 'business', 'reference', 'configuration'])
        self.assertIn('item', self.scope['required_first_batch'])
        self.assertIn('org_functions', self.scope['required_first_batch'])
        self.assertIn('reason_code', self.scope['required_first_batch'])
        # schema id 而非文件名
        self.assertNotIn('items', self.scope['required_first_batch'])
        self.assertEqual(len(set(self.scope['required_first_batch'])),
                         len(self.scope['required_first_batch']))

    def test_scope_config_rejects_invalid_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'scope.yaml'
            path.write_text('version: 1\nkinds: []\n', encoding='utf-8')
            with self.assertRaises(MasterDataScopeError):
                load_scope_config(path)

    def test_collect_registry_is_derived_from_schema_declarations(self):
        entries = collect_registry(self.objects, self.scope)
        self.assertGreaterEqual(len(entries), 70)
        by_id = {row['id']: row for row in entries}
        self.assertEqual([row['id'] for row in entries],
                         sorted(row['id'] for row in entries))

        item = by_id['item']
        self.assertEqual(item['file_name'], 'items.yaml')
        self.assertEqual(item['kind'], 'core')
        self.assertEqual(item['domain'], 'item')
        self.assertEqual(item['owner'], 'masterdata.item')
        self.assertEqual(item['sharing'], 'tenant')
        self.assertIn('base_uom', item['cde_fields'])
        self.assertEqual(item['change_fields'],
                         ['code', 'name', 'item_type', 'base_uom',
                          'item_group_id', 'status'])
        self.assertNotIn(item['bo_type'], ('transaction', 'support'))
        self.assertIn('item_code_unique', item['dq_rules'])

        reason_code = by_id['reason_code']
        self.assertEqual(reason_code['domain'], 'platform_reference')
        self.assertEqual(reason_code['owner'], 'masterdata.platform')
        self.assertEqual(reason_code['sharing'], 'shared')
        self.assertIn('reason_code_scope_code_unique', reason_code['dq_rules'])

        # 配置文件不是 schema 对象，不进入登记清单
        self.assertNotIn('resource_types', by_id)

    def test_party_organization_functions_declarations(self):
        party = self.by_id['party']
        self.assertTrue(party.is_masterdata_governed())
        self.assertEqual(party.master_data_profile['kind'], 'core')

        org_functions = self.by_id['org_functions']
        self.assertEqual(org_functions.table_name, 'org_functions')
        self.assertEqual(org_functions.tenancy, 'exempt')
        self.assertTrue(org_functions.skip_generic_api)
        self.assertTrue(org_functions.tenancy_reason)
        field_ids = {field.id for field in org_functions.fields}
        self.assertEqual(field_ids,
                         {'id', 'org_id', 'function_type', 'is_primary',
                          'effective_from', 'effective_to'})
        function_field = next(f for f in org_functions.fields
                              if f.id == 'function_type')
        # 枚举值真源仍为 meta/core/org_function.py，YAML 不复制清单
        self.assertFalse(getattr(function_field, 'enum_values', None))

    def test_validate_registry_current_schema_has_no_violation(self):
        violations = validate_registry(self.objects, rules=None, scope=self.scope)
        self.assertEqual(violations, [])

    def test_manifest_is_deterministic_and_timestamp_free(self):
        from meta.tools.masterdata_registry import render_manifest
        manifest_a = build_manifest(self.objects, self.scope)
        manifest_b = build_manifest(self.objects, self.scope)
        text_a = render_manifest(manifest_a)
        text_b = render_manifest(manifest_b)
        self.assertEqual(text_a, text_b)
        self.assertNotIn('generated_at', text_a)
        payload = json.loads(text_a)
        self.assertEqual(payload['version'], 1)
        self.assertEqual(payload['object_count'], len(payload['objects']))
        self.assertEqual([row['id'] for row in payload['objects']],
                         sorted(row['id'] for row in payload['objects']))

    def test_schema_api_exposes_master_data_profile(self):
        from meta.core.bo_framework import bo_framework
        schema = bo_framework.get_schema('party')
        if not schema:
            self.skipTest('全局 registry 未就绪')
        profile = schema.get('master_data_profile')
        self.assertIsInstance(profile, dict)
        self.assertEqual(profile.get('domain'), 'party')
        self.assertEqual(profile.get('owner'), 'masterdata.party')
        # 与能力分类并列输出（只读治理画像，不改写 bo_category）
        self.assertIn('bo_category', schema)

    def test_item_bo_category_not_rewritten_by_profile(self):
        from meta.tools.lint_metamodel import lint_master_data
        from meta.core import yaml_compat as yaml
        raw = yaml.safe_load((SCHEMAS_DIR / 'items.yaml').read_text(encoding='utf-8'))
        self.assertEqual(raw.get('semantics', {}).get('category'), 'business_object')
        self.assertEqual(raw['master_data_profile']['kind'], 'core')


if __name__ == '__main__':
    unittest.main()
