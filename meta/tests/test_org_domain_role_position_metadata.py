# -*- coding: utf-8 -*-
"""OD-P4 岗位汇报线 / 组织角色分派元数据契约测试。"""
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


class OrgRolePositionMetadataTest(unittest.TestCase):
    def test_position_hierarchy_edge_metadata(self):
        schema = _load('position_hierarchy_edge')
        self.assertEqual(schema.get('table_name'), 'position_hierarchy_edges')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        self.assertEqual((schema.get('semantics') or {}).get('category'),
                         'relationship')
        self.assertTrue(schema.get('skip_generic_api'))
        self.assertFalse(schema.get('transitions'))
        self.assertFalse(schema.get('action_runtime'))
        self.assertFalse(schema.get('actions'))
        self.assertNotIn('status', {f.get('id') for f in schema.get('fields') or ()})
        edge_type = _field(schema, 'hierarchy_type_code')
        self.assertEqual((edge_type.get('semantics') or {}).get('enum_type_ref'),
                         'position_hierarchy_type')
        self.assertEqual(
            {v.get('value') for v in edge_type.get('enum_values') or ()},
            set(org_domain.enum_codes()['position_hierarchy_type']))
        for field_id in ('position_id', 'reports_to_position_id',
                         'effective_from', 'effective_to'):
            self.assertIn(field_id, {f.get('id') for f in schema.get('fields') or ()})
        self.assertNotIn('master_data_profile', schema)
        cap = type_for_category((schema.get('semantics') or {}).get('category'))
        self.assertEqual(cap.id, 'support')
        self.assertEqual(cap.capabilities.get('state_machine'), 'forbidden')

    def test_org_role_assignment_metadata(self):
        schema = _load('org_role_assignment')
        self.assertEqual(schema.get('table_name'), 'org_role_assignments')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        self.assertEqual((schema.get('semantics') or {}).get('category'), 'master_data')
        role = _field(schema, 'role_code')
        self.assertEqual((role.get('semantics') or {}).get('enum_type_ref'),
                         'org_role_type')
        self.assertEqual({v.get('value') for v in role.get('enum_values') or ()},
                         set(org_domain.enum_codes()['org_role_type']))
        assignee = _field(schema, 'assignee_type')
        self.assertEqual((assignee.get('semantics') or {}).get('enum_type_ref'),
                         'org_assignee_type')
        self.assertEqual({v.get('value') for v in assignee.get('enum_values') or ()},
                         set(org_domain.enum_codes()['org_assignee_type']))
        status = _field(schema, 'status')
        self.assertEqual((status.get('semantics') or {}).get('enum_type_ref'),
                         'org_role_assignment_status')
        self.assertEqual({v.get('value') for v in status.get('enum_values') or ()},
                         {'active', 'inactive'})
        flows = {(t.get('action'), tuple(t.get('from') or ()), t.get('to'))
                 for t in schema.get('transitions') or ()}
        self.assertEqual(flows, {
            ('activate', ('inactive',), 'active'),
            ('deactivate', ('active',), 'inactive'),
        })
        profile = schema.get('master_data_profile') or {}
        self.assertEqual(profile.get('domain'), 'organization')
        self.assertEqual(profile.get('owner'), 'masterdata.organization')
        self.assertEqual(profile.get('sharing'), 'tenant')
        self.assertTrue(profile.get('change_fields'))
        self.assertTrue(schema.get('mastered_by'))
        self.assertIn('org_role_assignment',
                      (ROOT / 'meta/config/masterdata_scope.yaml').read_text(encoding='utf-8'))
        self.assertTrue((ROOT / 'meta/quality/rules/org_role_assignment.yaml').exists())
        cap = type_for_category((schema.get('semantics') or {}).get('category'))
        self.assertEqual(cap.id, 'master_data')

    def test_generated_schema_and_migration(self):
        sql = (SCHEMAS / 'generated_schema.sql').read_text(encoding='utf-8')
        for table in ('position_hierarchy_edges', 'org_role_assignments'):
            self.assertIn('CREATE TABLE IF NOT EXISTS %s (' % table, sql)
        for index in ('idx_position_hierarchy_edge_unique',
                      'idx_position_hierarchy_edge_parent',
                      'idx_org_role_assignment_unique',
                      'idx_org_role_assignment_primary'):
            self.assertIn('INDEX IF NOT EXISTS %s' % index, sql)
        pg = (SCHEMAS / 'generated_schema_pg.sql').read_text(encoding='utf-8')
        for table in ('position_hierarchy_edges', 'org_role_assignments'):
            self.assertIn('CREATE TABLE IF NOT EXISTS %s' % table, pg)
        self.assertTrue(
            (ROOT / 'meta/migrations/v628__org_domain_role_position_hierarchy.py').exists())


if __name__ == '__main__':
    unittest.main()
