# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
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

    def test_hierarchy_def_actions_and_write_restrictions(self):
        schema = _load('org_hierarchy_def')
        # 通用 CRUD 只读：写入口仅 service 动作，禁止通用 CRUD 直写绕过唯一写手
        self.assertEqual(schema.get('generic_api_mode'), 'read_only')
        self.assertFalse(schema.get('skip_generic_api'))
        action_ids = {a.get('id') for a in schema.get('actions') or ()}
        self.assertEqual(action_ids, {
            'org_hierarchy_def_read', 'org_hierarchy_def_list',
            'org_hierarchy_def_create', 'org_hierarchy_def_activate',
            'org_hierarchy_def_deactivate',
        })
        runtime = {r.get('action_ref') for r in schema.get('action_runtime') or ()}
        self.assertEqual(runtime, {
            'org_hierarchy_def.create', 'org_hierarchy_def.activate',
            'org_hierarchy_def.deactivate',
        })
        ui_actions = schema.get('ui_actions') or {}
        self.assertEqual(set(ui_actions), {'activate', 'deactivate'})
        seeds = set((schema.get('seeds') or {}).get('permissions') or ())
        used = {a.get('permission') for a in schema.get('actions') or ()}
        used.update((v or {}).get('permission') for v in ui_actions.values())
        used.update((r or {}).get('permission')
                    for r in schema.get('action_runtime') or ())
        used.discard(None)
        self.assertTrue(used)
        self.assertTrue(used <= seeds, '未登记权限码: %s' % sorted(used - seeds))
        auth = (schema.get('authorization') or {}).get('permissions') or {}
        self.assertEqual(auth.get('read'), 'org_hierarchy:read')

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
        # OD-P2-6：发布/归档/校验动作与权限码登记，动作经 service 暴露
        action_ids = {a.get('id') for a in schema.get('actions') or ()}
        self.assertTrue({
            'org_hierarchy_version_list', 'org_hierarchy_version_read',
            'org_hierarchy_version_create', 'org_hierarchy_version_validate',
            'org_hierarchy_version_publish', 'org_hierarchy_version_archive',
        } <= action_ids)
        runtime = {r.get('action_ref') for r in schema.get('action_runtime') or ()}
        self.assertEqual(runtime, {
            'org_hierarchy_version.create', 'org_hierarchy_version.validate',
            'org_hierarchy_version.publish', 'org_hierarchy_version.archive',
        })
        ui_actions = schema.get('ui_actions') or {}
        self.assertEqual(set(ui_actions), {'validate', 'publish', 'archive'})
        seeds = set((schema.get('seeds') or {}).get('permissions') or ())
        used = {a.get('permission') for a in schema.get('actions') or ()}
        used.update((v or {}).get('permission') for v in ui_actions.values())
        used.update((r or {}).get('permission')
                    for r in schema.get('action_runtime') or ())
        used.discard(None)
        self.assertTrue(used <= seeds, '未登记权限码: %s' % sorted(used - seeds))
        for item in schema.get('ui_actions') or {}:
            self.assertTrue(
                (schema['ui_actions'][item] or {}).get('action'),
                'ui_actions.%s 缺少 action 绑定' % item)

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
        self.assertTrue((ROOT / 'meta/migrations/v661__org_domain_hierarchy.py').exists())

    def test_migration_v629_seeds_action_permissions(self):
        from meta.migrations import v664__org_domain_actions_permissions as v629
        import sqlite3
        conn = sqlite3.connect(':memory:')
        try:
            conn.execute(
                'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                'code TEXT UNIQUE, name TEXT)')
            v629.migrate_conn(conn)
            codes = {row[0] for row in conn.execute('SELECT code FROM permissions')}
            self.assertTrue({
                'org_hierarchy:read', 'org_hierarchy:create',
                'org_hierarchy:activate', 'org_hierarchy:deactivate',
                'org_hierarchy:version_create', 'org_hierarchy:validate',
                'org_hierarchy:publish', 'org_hierarchy:archive',
                'org_role:read', 'org_role:assign', 'org_role:end',
                'org_role:activate', 'org_role:deactivate',
                'position_hierarchy:read', 'position_hierarchy:write',
            } <= codes)
            self.assertTrue(v629.verify_conn(conn))
            v629.migrate_conn(conn)  # 幂等
            self.assertTrue(v629.verify_conn(conn))
            self.assertTrue(v629.rollback_conn(conn))
            self.assertFalse(v629.verify_conn(conn))
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
