# -*- coding: utf-8 -*-
"""OD-P2 多用途组织层级元数据契约测试。"""
import unittest
from pathlib import Path

from meta.core import org_domain, yaml_compat as yaml
from meta.core.bo_capabilities import type_for_category

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / 'meta' / 'schemas'


def _load(name):
    with open(SCHEMAS / ('%s.yaml' % name), 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh) or {}


def _field(schema, field_id):
    for item in schema.get('fields') or ():
        if item.get('id') == field_id:
            return item
    return {}


class OrgHierarchyMetadataTest(unittest.TestCase):
    def test_hierarchy_def_metadata(self):
        schema = _load('org_hierarchy_def')
        self.assertEqual(schema.get('table_name'), 'org_hierarchy_defs')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        self.assertEqual((schema.get('semantics') or {}).get('category'), 'master_data')
        status = _field(schema, 'status')
        values = [v.get('value') for v in status.get('enum_values') or ()]
        self.assertEqual(set(values), {'active', 'inactive'})
        self.assertEqual((status.get('semantics') or {}).get('enum_type_ref'),
                         'org_hierarchy_def_status')
        source = ((status.get('value_help') or {}).get('source') or {})
        self.assertEqual(source.get('enum_type_id'), 'org_hierarchy_def_status')
        purpose = _field(schema, 'purpose')
        self.assertEqual((purpose.get('semantics') or {}).get('enum_type_ref'),
                         'org_hierarchy_purpose')
        self.assertEqual(set(v.get('value') for v in purpose.get('enum_values') or ()),
                         set(org_domain.enum_codes()['org_hierarchy_purpose']))
        profile = schema.get('master_data_profile') or {}
        self.assertEqual(profile.get('domain'), 'organization')
        self.assertEqual(profile.get('owner'), 'masterdata.organization')
        self.assertEqual(profile.get('sharing'), 'tenant')
        self.assertTrue(profile.get('change_fields'))
        self.assertTrue(schema.get('mastered_by'))
        self.assertTrue((_field(schema, 'code').get('semantics') or {}).get('cde'))
        self.assertIn('org_hierarchy_def',
                      (ROOT / 'meta/config/masterdata_scope.yaml').read_text(encoding='utf-8'))
        self.assertTrue((ROOT / 'meta/quality/rules/org_hierarchy_def.yaml').exists())

    def test_hierarchy_version_business_config_flow(self):
        schema = _load('org_hierarchy_version')
        self.assertEqual((schema.get('semantics') or {}).get('category'),
                         'business_config')
        self.assertTrue(schema.get('skip_generic_api'))
        self.assertNotIn('master_data_profile', schema)
        status = _field(schema, 'status')
        self.assertEqual(
            {v.get('value') for v in status.get('enum_values') or ()},
            {'draft', 'published', 'archived'})
        transitions = schema.get('transitions') or []
        flows = {(t.get('action'), tuple(t.get('from') or ()), t.get('to'))
                 for t in transitions}
        self.assertEqual(flows, {
            ('publish', ('draft',), 'published'),
            ('archive', ('published',), 'archived'),
        })
        for item in transitions:
            self.assertIn('event', item.get('effects') or (),
                          'business_config 转换必须投递状态事件')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        # capability 矩阵判定落到 config 类型
        cap = type_for_category((schema.get('semantics') or {}).get('category'))
        self.assertIsNotNone(cap)
        self.assertEqual(cap.id, 'config')

    def test_node_and_closure_are_auxiliary_no_state_machine(self):
        for name, table in (('org_hierarchy_node', 'org_hierarchy_nodes'),
                            ('org_hierarchy_closure', 'org_hierarchy_closures')):
            schema = _load(name)
            self.assertEqual(schema.get('table_name'), table)
            self.assertEqual(schema.get('tenancy'), 'tenant')
            self.assertEqual((schema.get('semantics') or {}).get('category'),
                             'auxiliary')
            self.assertTrue(schema.get('skip_generic_api'))
            self.assertFalse(schema.get('transitions'))
            self.assertFalse(schema.get('actions'))
            self.assertNotIn('master_data_profile', schema)
            cap = type_for_category((schema.get('semantics') or {}).get('category'))
            self.assertIsNotNone(cap)
            self.assertEqual(cap.id, 'support')
            self.assertEqual(cap.capabilities.get('state_machine'), 'forbidden')

    def test_generated_schema_contains_hierarchy_tables_and_indexes(self):
        sql = (SCHEMAS / 'generated_schema.sql').read_text(encoding='utf-8')
        for table in ('org_hierarchy_defs', 'org_hierarchy_versions',
                      'org_hierarchy_nodes', 'org_hierarchy_closures'):
            self.assertIn('CREATE TABLE IF NOT EXISTS %s (' % table, sql)
        for index in ('idx_org_hierarchy_def_code',
                      'idx_org_hierarchy_version_no',
                      'idx_org_hierarchy_node_unique',
                      'idx_org_hierarchy_closure_unique'):
            self.assertIn('CREATE UNIQUE INDEX IF NOT EXISTS %s' % index, sql)
        pg = (SCHEMAS / 'generated_schema_pg.sql').read_text(encoding='utf-8')
        for table in ('org_hierarchy_defs', 'org_hierarchy_versions',
                      'org_hierarchy_nodes', 'org_hierarchy_closures'):
            self.assertIn('CREATE TABLE IF NOT EXISTS %s' % table, pg)

    def test_migration_v626_present(self):
        self.assertTrue((ROOT / 'meta/migrations/v626__org_domain_hierarchy.py').exists())


if __name__ == '__main__':
    unittest.main()
