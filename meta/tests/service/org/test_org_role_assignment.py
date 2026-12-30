# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 组织角色分派测试用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具通过 new_compat_conn 翻译 SQLite DDL 到 PG，双后端已验证
"""OD-P4 组织角色分派：角色闭集 / 主负责人唯一 / 区间不重叠 / 旧 manager 投影 / 语义隔离。"""
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from meta.core import org_security_mapping
from meta.core.domain_error import DomainError
from meta.migrations import v662__org_domain_adjustment as v627
from meta.migrations import v663__org_domain_role_position_hierarchy as v628
from meta.services.org_adjustment_service import OrgAdjustmentService
from meta.services.org_projection_guard_interceptor import (
    OrgProjectionGuardInterceptor,
    OrgProjectionWriteForbidden,
)
from meta.services.org_role_service import OrgRoleService
from meta.tests.test_db_support import new_compat_conn

ROLE_INVALID = 'ORG_ROLE_INVALID'
ROLE_CONFLICT = 'ORG_ROLE_ASSIGNMENT_CONFLICT'


class OrgRoleServiceTestBase(unittest.TestCase):
    def setUp(self):
        self.conn = new_compat_conn('org_role_assignment.db')
        self.conn.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'tenant_id INTEGER DEFAULT 1, code TEXT, name TEXT, '
            'org_kind TEXT, org_subtype TEXT, org_type TEXT, parent_id INTEGER, '
            'status TEXT DEFAULT \'active\', manager_id INTEGER, '
            'created_at DATETIME, updated_at DATETIME)')
        self.conn.execute(
            'CREATE TABLE org_unit (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'tenant_id INTEGER DEFAULT 1, code TEXT, name TEXT, org_type TEXT, '
            'parent_id INTEGER, legal_entity_id INTEGER, '
            'manager_employee_id INTEGER, security_org_id INTEGER, '
            'status TEXT DEFAULT \'active\')')
        self.conn.executemany(
            'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
            'manager_id) VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (1, 'HQ', '总部', 'legal_entity', 'company', 'company', 100),
                (2, 'DIV', '事业部', 'operating_unit', 'division', 'division', None),
            ])
        self.conn.executemany(
            'INSERT INTO org_unit (id, code, name, org_type, manager_employee_id, '
            'security_org_id) VALUES (?, ?, ?, ?, ?, ?)', [
                (1, 'OU-1', '人事一部', 'department', 200, 1),
                (2, 'OU-2', '人事二部', 'department', None, 2),
                (3, 'OU-3', '未映射部门', 'department', None, None),
            ])
        v628.migrate_conn(self.conn)
        self.conn.commit()
        self.svc = OrgRoleService(self.conn)

    def tearDown(self):
        self.conn.close()

    def _assert_error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DomainError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code,
                         '期望 %s 实际 %s: %s' % (code, ctx.exception.code, ctx.exception))
        return ctx.exception


class OrgRoleBackfillTest(OrgRoleServiceTestBase):
    def test_migration_backfills_legacy_managers_and_keeps_projection(self):
        rows = self.conn.execute(
            'SELECT org_entity, org_id, role_code, assignee_type, assignee_id, '
            'is_primary, substr(effective_from, 1, 10), status '
            'FROM org_role_assignments ORDER BY org_entity, org_id').fetchall()
        self.assertEqual(rows, [
            ('org', 1, 'manager', 'user', 100, 1, '1970-01-01', 'active'),
            ('org_unit', 1, 'manager', 'employee', 200, 1, '1970-01-01', 'active'),
        ])
        self.assertEqual(self.conn.execute(
            'SELECT manager_id FROM orgs WHERE id = 1').fetchone()[0], 100)
        self.assertEqual(self.conn.execute(
            'SELECT manager_employee_id FROM org_unit WHERE id = 1').fetchone()[0], 200)
        self.assertTrue(v628.verify_conn(self.conn))
        v628.migrate_conn(self.conn)
        self.assertEqual(self.conn.execute(
            'SELECT COUNT(*) FROM org_role_assignments').fetchone()[0], 2)
        self.assertTrue(v628.verify_conn(self.conn))

    def test_rollback_keeps_legacy_columns(self):
        self.assertTrue(v628.rollback_conn(self.conn))
        self.assertFalse(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='org_role_assignments'").fetchone())
        self.assertEqual(self.conn.execute(
            'SELECT manager_id FROM orgs WHERE id = 1').fetchone()[0], 100)


class OrgRoleWriteTest(OrgRoleServiceTestBase):
    def test_role_and_assignee_type_closed_sets(self):
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'org', 2, 'ceo', 'user', 5)
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'org', 2, 'manager', 'robot', 5)
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'region', 2, 'manager', 'user', 5)
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'org', 999, 'manager', 'user', 5)

    def test_manager_requires_primary_and_projection_assignee_type(self):
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'org', 2, 'manager', 'user', 5,
            is_primary=False)
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'org', 2, 'manager', 'employee', 5,
            is_primary=True)
        self._assert_error(
            ROLE_INVALID, self.svc.assign, 'org_unit', 2, 'manager', 'user', 5,
            is_primary=True)

    def test_primary_manager_projects_and_replacement_updates_projection(self):
        self.svc.assign('org', 2, 'manager', 'user', 300, is_primary=True,
                        effective_from='2026-12-01')
        self.assertEqual(self.conn.execute(
            'SELECT manager_id FROM orgs WHERE id = 2').fetchone()[0], 300)
        self.assertEqual(self.svc.primary_manager('org', 2, as_of='2026-12-19')
                         ['assignee_id'], 300)
        # 重叠区间主负责人冲突
        self._assert_error(
            ROLE_CONFLICT, self.svc.assign, 'org', 2, 'manager', 'user', 301,
            is_primary=True, effective_from='2026-12-10')
        current = self.svc.primary_manager('org', 2, as_of='2026-12-19')
        self.svc.end_assignment(current['id'], effective_to='2026-12-19')
        self.svc.assign('org', 2, 'manager', 'user', 301, is_primary=True,
                        effective_from='2026-12-19')
        self.assertEqual(self.conn.execute(
            'SELECT manager_id FROM orgs WHERE id = 2').fetchone()[0], 301)
        self.assertTrue(v628.verify_conn(self.conn))

    def test_org_unit_manager_projects_manager_employee_id(self):
        self.svc.assign('org_unit', 2, 'manager', 'employee', 400, is_primary=True,
                        effective_from='2026-12-19')
        self.assertEqual(self.conn.execute(
            'SELECT manager_employee_id FROM org_unit WHERE id = 2').fetchone()[0], 400)
        self.assertEqual(self.svc.primary_manager('org_unit', 2, as_of='2026-12-19')
                         ['assignee_id'], 400)
        self.assertTrue(v628.verify_conn(self.conn))

    def test_interval_overlap_and_inactive_reactivation_conflict(self):
        first = self.svc.assign(
            'org_unit', 2, 'manager', 'employee', 400, is_primary=True,
            effective_from='2026-12-01', effective_to='2026-12-31')
        self._assert_error(
            ROLE_CONFLICT, self.svc.assign, 'org_unit', 2, 'manager', 'employee', 401,
            is_primary=True, effective_from='2026-12-25', effective_to='2027-01-05')
        # 停用 first 后分配与其中段重叠的新分派，随后重新启用仍受区间冲突约束
        self.svc.deactivate_assignment(first['id'])
        self.assertEqual(self.conn.execute(
            'SELECT manager_employee_id FROM org_unit WHERE id = 2').fetchone()[0],
            None)
        second = self.svc.assign('org_unit', 2, 'manager', 'employee', 402,
                                 is_primary=True, effective_from='2026-12-19')
        self.assertEqual(self.conn.execute(
            'SELECT manager_employee_id FROM org_unit WHERE id = 2').fetchone()[0],
            402)
        self._assert_error(
            ROLE_CONFLICT, self.svc.activate_assignment, first['id'])
        self.assertEqual(second['status'], 'active')

    def test_role_assignment_does_not_touch_position_edges(self):
        # 语义隔离：组织负责人分配不写岗位汇报线（表存在时行数不变）
        before = 0
        if self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='position_hierarchy_edges'").fetchone():
            before = self.conn.execute(
                'SELECT COUNT(*) FROM position_hierarchy_edges').fetchone()[0]
        self.svc.assign('org', 2, 'manager', 'user', 500, is_primary=True,
                        effective_from='2026-12-19')
        after = 0
        if self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='position_hierarchy_edges'").fetchone():
            after = self.conn.execute(
                'SELECT COUNT(*) FROM position_hierarchy_edges').fetchone()[0]
        self.assertEqual(before, after)
        # 岗位汇报线也不得反写角色表
        roles_before = self.conn.execute(
            'SELECT COUNT(*) FROM org_role_assignments').fetchone()[0]
        self.assertEqual(roles_before, 3)


class OrgProjectionGuardTest(unittest.TestCase):
    def setUp(self):
        self.guard = OrgProjectionGuardInterceptor()

    def _ctx(self, object_id, action='crud_update', params=None, old_data=None):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id=object_id), action=action,
            params=params or {}, old_data=old_data or {})

    def test_enforced_blocks_legacy_projection_fields(self):
        cases = [
            ('position', 'reports_to_position_id', 2, 1),
            ('org', 'manager_id', 100, 99),
            ('org_unit', 'manager_employee_id', 200, 199),
            ('assignment', 'manager_employee_id', 300, 299),
        ]
        with mock.patch.dict(os.environ, {'ORG_PROJECTION_ENFORCED': '1'}):
            for object_id, field, old, new in cases:
                ctx = self._ctx(object_id, params={field: new},
                                old_data={field: old})
                self.assertTrue(self.guard.should_execute(ctx))
                with self.assertRaises(OrgProjectionWriteForbidden) as raised:
                    self.guard.before_action(ctx)
                self.assertEqual(raised.exception.code,
                                 'ORG_PROJECTION_WRITE_FORBIDDEN')

    def test_enforced_allows_unchanged_and_other_fields(self):
        with mock.patch.dict(os.environ, {'ORG_PROJECTION_ENFORCED': '1'}):
            self.guard.before_action(self._ctx(
                'org', params={'manager_id': 100}, old_data={'manager_id': 100}))
            self.guard.before_action(self._ctx(
                'org', params={'name': '新名'}, old_data={'name': '旧名'}))

    def test_not_enforced_only_warns(self):
        with mock.patch.dict(os.environ, {'ORG_PROJECTION_ENFORCED': '0'}):
            self.guard.before_action(self._ctx(
                'position', params={'reports_to_position_id': 2},
                old_data={'reports_to_position_id': 1}))


class OrgAdjustmentManagerRefSourceTest(OrgRoleServiceTestBase):
    """调整单 manager_ref 必须来自 org_role_assignment 主负责人，不得自由填值。"""

    def setUp(self):
        super().setUp()
        v627.migrate_conn(self.conn)
        self.conn.commit()
        self.adjuster = OrgAdjustmentService(self.conn)

    def _draft(self, scope, item_builder):
        adj = self.adjuster.create_draft(
            '负责人调整', '2026-12-19', scope_entities=scope)
        item_builder(adj['id'])
        return adj

    def test_manager_ref_must_match_primary_role_assignment(self):
        # org#2 尚无 manager 角色分派 → 调整单不可自由填 manager_ref
        adj = self._draft('org', lambda aid: None)
        with self.assertRaises(DomainError) as ctx:
            self.adjuster.add_item(adj['id'], 'change_manager', 'org',
                                   target_id=2, payload={'manager_ref': 300})
        self.assertEqual(ctx.exception.code, 'ORG_ADJUSTMENT_ITEM_INVALID')
        # 通过 OrgRoleService 分配主负责人后可引用
        self.svc.assign('org', 2, 'manager', 'user', 300, is_primary=True,
                        effective_from='2026-12-19')
        item = self.adjuster.add_item(
            adj['id'], 'change_manager', 'org', target_id=2,
            payload={'manager_ref': 300})
        self.assertEqual(item['item_type'], 'change_manager')
        # 与主负责人不一致的自由值仍被拒
        with self.assertRaises(DomainError) as ctx:
            self.adjuster.add_item(adj['id'], 'change_manager', 'org',
                                   target_id=2, payload={'manager_ref': 999})
        self.assertEqual(ctx.exception.code, 'ORG_ADJUSTMENT_ITEM_INVALID')
        # 回填产生的 manager（org#1=100, org_unit#1=200）可引用，错值被拒
        adj2 = self._draft('mixed', lambda aid: None)
        self.adjuster.add_item(adj2['id'], 'change_manager', 'org_unit',
                               target_id=1, payload={'manager_ref': 200})
        with self.assertRaises(DomainError):
            self.adjuster.add_item(adj2['id'], 'change_manager', 'org_unit',
                                   target_id=1, payload={'manager_ref': 201})
        # 新建组织不得随创建直填负责人
        adj3 = self._draft('org', lambda aid: None)
        with self.assertRaises(DomainError) as ctx:
            self.adjuster.add_item(
                adj3['id'], 'create_org', 'org', payload={
                    'code': 'NEW', 'name': '新组织',
                    'org_kind': 'operating_unit', 'org_subtype': 'department',
                    'manager_ref': 100})
        self.assertEqual(ctx.exception.code, 'ORG_ADJUSTMENT_ITEM_INVALID')

    def test_clearing_manager_requires_ending_role_assignment(self):
        adj = self._draft('org', lambda aid: None)
        with self.assertRaises(DomainError):
            self.adjuster.add_item(adj['id'], 'change_manager', 'org',
                                   target_id=1, payload={'manager_ref': None})
        current = self.svc.primary_manager('org', 1, as_of='2026-12-19')
        self.svc.end_assignment(current['id'], effective_to='2026-12-19')
        item = self.adjuster.add_item(
            adj['id'], 'change_manager', 'org', target_id=1,
            payload={'manager_ref': None})
        self.assertEqual(json.loads(item['payload_json']), {'manager_ref': None})


class OrgSecurityMappingHelperTest(OrgRoleServiceTestBase):
    def test_mapping_helper_and_missing_mapping_error(self):
        mapping = org_security_mapping.security_org_ids_for_org_units(
            self.conn, [1, 2, 3, 999])
        self.assertEqual(mapping, {1: 1, 2: 2, 3: None})
        self.assertEqual(
            org_security_mapping.unmapped_org_units(self.conn, [1, 2, 3]), [3])
        with self.assertRaises(DomainError) as ctx:
            org_security_mapping.assert_security_mappings(self.conn, [1, 3])
        self.assertEqual(ctx.exception.code, 'ORG_SECURITY_MAPPING_MISSING')
        self.assertEqual(
            org_security_mapping.assert_security_mappings(self.conn, [1, 2]),
            {1: 1, 2: 2})


if __name__ == '__main__':
    unittest.main()


# --- P2 PG 兼容（批 74）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
