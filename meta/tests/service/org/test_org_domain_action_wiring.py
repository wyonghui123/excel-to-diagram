# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 组织域动作接线测试用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P2 / OD-P4 动作运行期声明接线测试。

覆盖:
  · org_hierarchy_def.create / activate / deactivate
  · org_hierarchy_version.create / validate / publish / archive
  · org_role_assignment.assign / deactivate / activate / end
  · position_hierarchy_edge.add / set_reports_to / end / end_primary

唯一入口: python d:/filework/test.py --root <worktree> --file meta/tests/service/org/test_org_domain_action_wiring.py
"""
import os
import sqlite3
import unittest
from unittest import mock

from meta.core.action_runtime_loader import load_declarations
from meta.core.service_action import make_handler
from meta.migrations import v661__org_domain_hierarchy as v626
from meta.migrations import v663__org_domain_role_position_hierarchy as v628
from meta.migrations import v664__org_domain_actions_permissions as v629
from meta.services.org_hierarchy_service import OrgHierarchyService

FIXTURE_DDL = (
    '''CREATE TABLE orgs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1, code TEXT, name TEXT,
        org_kind TEXT, org_subtype TEXT, org_type TEXT, parent_id INTEGER,
        status TEXT DEFAULT 'active', manager_id INTEGER,
        created_at DATETIME, updated_at DATETIME)''',
    '''CREATE TABLE org_unit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1, code TEXT, name TEXT, org_type TEXT,
        parent_id INTEGER, legal_entity_id INTEGER, manager_employee_id INTEGER,
        security_org_id INTEGER, status TEXT DEFAULT 'active',
        created_at DATETIME, updated_at DATETIME)''',
    '''CREATE TABLE org_functions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        org_id INTEGER, function_type TEXT, is_primary INTEGER DEFAULT 0)''',
    '''CREATE TABLE org_hierarchy (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ancestor_id INTEGER, descendant_id INTEGER, depth INTEGER,
        effective_start_date TEXT, effective_end_date TEXT,
        effective_sequence INTEGER DEFAULT 1, tenant_id INTEGER DEFAULT 1)''',
    '''CREATE TABLE position (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1, code TEXT, title TEXT, org_unit_id INTEGER,
        reports_to_position_id INTEGER, created_at DATETIME, status TEXT DEFAULT 'active')''',
    '''CREATE TABLE assignment (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1, employee_id INTEGER, employment_id INTEGER,
        position_id INTEGER, org_unit_id INTEGER, manager_employee_id INTEGER,
        is_primary INTEGER DEFAULT 0, status TEXT DEFAULT 'active',
        effective_start_date TEXT, effective_end_date TEXT)''',
    'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT UNIQUE, name TEXT)',
)


def _seed(conn):
    conn.executemany(
        'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
        'parent_id, manager_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', [
            (1, 'HQ', '总部', 'legal_entity', 'company', 'company', None, 100),
            (2, 'DIV', '事业部', 'operating_unit', 'division', 'division', 1, None),
            (3, 'DEPT', '部门', 'operating_unit', 'department', 'department', 2, None),
        ])
    conn.executemany(
        'INSERT INTO org_unit (id, code, name, org_type, parent_id, '
        'legal_entity_id, manager_employee_id, security_org_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)', [
            (10, 'OU-1', '人事一部', 'department', None, 1, 200, 1),
            (20, 'OU-2', '人事二部', 'department', 10, 1, None, 1),
        ])
    conn.executemany(
        'INSERT INTO position (id, code, title, reports_to_position_id, '
        'created_at) VALUES (?, ?, ?, ?, ?)', [
            (1, 'CEO', '总经理', None, '2020-01-01 09:00:00'),
            (2, 'VP', '副总', 1, '2026-01-15 09:00:00'),
            (3, 'MGR', '经理', None, '2026-02-01 00:00:00'),
        ])


class OrgDomainActionWiringBase(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        for ddl in FIXTURE_DDL:
            self.conn.execute(ddl)
        _seed(self.conn)
        v626.migrate_conn(self.conn)
        v628.migrate_conn(self.conn)
        v629.migrate_conn(self.conn)
        self.conn.commit()
        self.decls = {d.action_ref: d for d in load_declarations()}
        self._env = mock.patch.dict(os.environ, {
            'ORG_HIERARCHY_WRITE_MODE': 'new',
            'ORG_HIERARCHY_SOURCE': 'legacy',
            'ORG_HIERARCHY_SOURCE_SECURITY': '',
            'ORG_HIERARCHY_SOURCE_MANAGEMENT': '',
        }, clear=False)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self.conn.close()

    def invoke(self, action_ref, params, actor=7):
        decl = self.decls[action_ref]
        self.assertTrue(decl.is_service,
                        '%s 未走 service 动作声明' % action_ref)
        handler = make_handler(decl.object_type, decl.action_ref,
                               decl.service_spec())
        with mock.patch('meta.core.action_audit.resolve_action_data_source',
                        return_value=self.conn):
            return handler(dict(params), {'user': {'user_id': actor}})

    def assert_ok(self, result):
        self.assertTrue(result.get('success'),
                        '动作失败: %s' % result.get('message'))

    def assert_fail_code(self, result, code):
        self.assertFalse(result.get('success'),
                         '期望失败(%s)但成功: %s' % (code, result))
        self.assertEqual(result.get('code'), code)


class OrgHierarchyActionWiringTest(OrgDomainActionWiringBase):
    def test_hierarchy_def_actions_dispatch_to_service(self):
        created = self.invoke('org_hierarchy_def.create', {
            'code': 'reporting_default', 'name': '报表层级',
            'purpose': 'reporting', 'scope_entity': 'org',
            'is_default': True, 'description': '动作接线测试'})
        self.assert_ok(created)
        def_id = created['data']['id']
        self.assertEqual(created['data']['code'], 'reporting_default')
        self.assertEqual(created['data']['status'], 'active')
        self.assertTrue(created['data']['is_default'])

        # 同 purpose 第二个 active 默认层级被 service 拒绝
        conflict = self.invoke('org_hierarchy_def.create', {
            'code': 'reporting_second', 'name': '第二报表层级',
            'purpose': 'reporting', 'scope_entity': 'org',
            'is_default': True})
        self.assert_fail_code(conflict, 'ORG_HIERARCHY_DEFAULT_CONFLICT')

        deactivated = self.invoke(
            'org_hierarchy_def.deactivate', {'id': def_id})
        self.assert_ok(deactivated)
        self.assertEqual(deactivated['data']['status'], 'inactive')

        activated = self.invoke(
            'org_hierarchy_def.activate', {'id': def_id})
        self.assert_ok(activated)
        self.assertEqual(activated['data']['status'], 'active')

    def test_hierarchy_version_actions_dispatch_to_service(self):
        svc = OrgHierarchyService(self.conn)
        security = svc._get_def('security_default')
        versions = svc.list_versions(security)
        self.assertEqual(len(versions), 1)
        base_version = versions[0]

        created = self.invoke('org_hierarchy_version.create', {
            'hierarchy_id': security['id'],
            'effective_from': '2030-01-01',
            'copy_from_version': base_version['id'],
            'change_note': '动作接线测试'})
        self.assert_ok(created)
        version_id = created['data']['id']
        self.assertEqual(created['data']['status'], 'draft')

        validated = self.invoke(
            'org_hierarchy_version.validate', {'id': version_id})
        self.assert_ok(validated)
        self.assertTrue(validated['data'].get('node_count', 0) >= 1)

        published = self.invoke('org_hierarchy_version.publish', {
            'id': version_id, 'change_note': '发布测试'}, actor=11)
        self.assert_ok(published)
        self.assertEqual(published['data']['status'], 'published')
        self.assertEqual(published['data']['published_by'], 11)

        archived = self.invoke(
            'org_hierarchy_version.archive', {'id': version_id})
        self.assert_ok(archived)
        self.assertEqual(archived['data']['status'], 'archived')


class OrgRoleActionWiringTest(OrgDomainActionWiringBase):
    def test_role_assignment_actions_dispatch_to_service(self):
        assigned = self.invoke('org_role_assignment.assign', {
            'org_entity': 'org', 'org_id': 2, 'role_code': 'manager',
            'assignee_type': 'user', 'assignee_id': 55,
            'is_primary': True, 'effective_from': '2026-03-01',
            'effective_to': None})
        self.assert_ok(assigned)
        assignment_id = assigned['data']['id']
        self.assertEqual(
            self.conn.execute(
                'SELECT manager_id FROM orgs WHERE id=2').fetchone()[0], 55)

        deactivated = self.invoke(
            'org_role_assignment.deactivate', {'id': assignment_id})
        self.assert_ok(deactivated)
        self.assertEqual(deactivated['data']['status'], 'inactive')
        self.assertIsNone(self.conn.execute(
            'SELECT manager_id FROM orgs WHERE id=2').fetchone()[0])

        activated = self.invoke(
            'org_role_assignment.activate', {'id': assignment_id})
        self.assert_ok(activated)
        self.assertEqual(activated['data']['status'], 'active')

        ended = self.invoke('org_role_assignment.end', {
            'id': assignment_id, 'effective_to': '2026-09-01'})
        self.assert_ok(ended)
        self.assertEqual(str(ended['data']['effective_to'])[:10], '2026-09-01')


class PositionHierarchyActionWiringTest(OrgDomainActionWiringBase):
    def test_position_edge_actions_dispatch_to_service(self):
        added = self.invoke('position_hierarchy_edge.add', {
            'position_id': 3, 'reports_to_position_id': 2,
            'hierarchy_type_code': 'matrix', 'effective_from': '2026-03-01'})
        self.assert_ok(added)
        self.assertEqual(added['data']['hierarchy_type_code'], 'matrix')

        changed = self.invoke('position_hierarchy_edge.set_reports_to', {
            'position_id': 3, 'reports_to_position_id': 1,
            'effective_from': '2027-01-01'})
        self.assert_ok(changed)
        reports_edge = changed['data']
        self.assertEqual(reports_edge['reports_to_position_id'], 1)

        ended = self.invoke('position_hierarchy_edge.end', {
            'id': reports_edge['id'], 'effective_to': '2027-06-01'})
        self.assert_ok(ended)
        self.assertEqual(str(ended['data']['effective_to'])[:10], '2027-06-01')

        ended_primary = self.invoke(
            'position_hierarchy_edge.end_primary',
            {'position_id': 2, 'effective_to': '2026-02-01'})
        self.assert_ok(ended_primary)
        self.assertEqual(
            str(ended_primary['data']['effective_to'])[:10], '2026-02-01')


class OrgMasterDataWriteGuardTest(unittest.TestCase):
    def test_generic_crud_writes_blocked(self):
        from types import SimpleNamespace
        from meta.services.org_masterdata_write_guard_interceptor import (
            OrgMasterDataWriteForbidden, OrgMasterDataWriteGuardInterceptor)
        interceptor = OrgMasterDataWriteGuardInterceptor()
        for object_id in ('org_hierarchy_def', 'org_role_assignment'):
            for action in ('crud_create', 'crud_update', 'crud_delete'):
                ctx = SimpleNamespace(
                    meta_object=SimpleNamespace(id=object_id), action=action)
                self.assertTrue(interceptor.should_execute(ctx))
                with self.assertRaises(OrgMasterDataWriteForbidden) as caught:
                    interceptor.before_action(ctx)
                self.assertEqual(
                    caught.exception.code, 'ORG_MASTERDATA_WRITE_FORBIDDEN')
        self.assertFalse(interceptor.should_execute(SimpleNamespace(
            meta_object=SimpleNamespace(id='org_hierarchy_def'),
            action='org_hierarchy_def.activate')))
        self.assertFalse(interceptor.should_execute(SimpleNamespace(
            meta_object=SimpleNamespace(id='org'), action='crud_update')))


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
