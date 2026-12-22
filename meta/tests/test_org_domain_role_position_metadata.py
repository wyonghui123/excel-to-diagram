# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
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
        action_ids = {a.get('id') for a in schema.get('actions') or ()}
        self.assertTrue({
            'position_hierarchy_edge_read', 'position_hierarchy_edge_list',
            'position_hierarchy_edge_add', 'position_hierarchy_edge_set_reports_to',
            'position_hierarchy_edge_end', 'position_hierarchy_edge_end_primary',
        } <= action_ids)
        runtime = {r.get('action_ref') for r in schema.get('action_runtime') or ()}
        self.assertEqual(runtime, {
            'position_hierarchy_edge.add',
            'position_hierarchy_edge.set_reports_to',
            'position_hierarchy_edge.end',
            'position_hierarchy_edge.end_primary',
        })
        seeds = set((schema.get('seeds') or {}).get('permissions') or ())
        used = {a.get('permission') for a in schema.get('actions') or ()}
        used.update((r or {}).get('permission')
                    for r in schema.get('action_runtime') or ())
        used.discard(None)
        self.assertTrue(used <= seeds, '未登记权限码: %s' % sorted(used - seeds))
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
        # OD-P4：通用 CRUD 只读；角色分派写入口仅 service 动作
        self.assertEqual(schema.get('generic_api_mode'), 'read_only')
        action_ids = {a.get('id') for a in schema.get('actions') or ()}
        self.assertTrue({
            'org_role_assignment_read', 'org_role_assignment_list',
            'org_role_assignment_assign', 'org_role_assignment_end',
            'org_role_assignment_activate', 'org_role_assignment_deactivate',
        } <= action_ids)
        runtime = {r.get('action_ref') for r in schema.get('action_runtime') or ()}
        self.assertEqual(runtime, {
            'org_role_assignment.assign', 'org_role_assignment.end',
            'org_role_assignment.activate', 'org_role_assignment.deactivate',
        })
        ui_actions = schema.get('ui_actions') or {}
        # [OM-UI-P0 2026-12-19] 新增 end 动作入参（effective_to，date，required）
        self.assertEqual(set(ui_actions), {'activate', 'deactivate', 'end'})
        self.assertEqual(ui_actions['end'].get('action'), 'org_role_assignment.end')
        self.assertTrue(ui_actions['end'].get('input_fields'))
        seeds = set((schema.get('seeds') or {}).get('permissions') or ())
        used = {a.get('permission') for a in schema.get('actions') or ()}
        used.update((v or {}).get('permission') for v in ui_actions.values())
        used.update((r or {}).get('permission')
                    for r in schema.get('action_runtime') or ())
        used.discard(None)
        self.assertTrue(used <= seeds, '未登记权限码: %s' % sorted(used - seeds))
        auth = (schema.get('authorization') or {}).get('permissions') or {}
        self.assertEqual(auth.get('read'), 'org_role:read')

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
            (ROOT / 'meta/migrations/v663__org_domain_role_position_hierarchy.py').exists())
        self.assertTrue(
            (ROOT / 'meta/migrations/v664__org_domain_actions_permissions.py').exists())


if __name__ == '__main__':
    unittest.main()


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
