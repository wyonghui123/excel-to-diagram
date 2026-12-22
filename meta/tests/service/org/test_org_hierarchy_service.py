# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 多用途组织层级迁移/服务测试用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P2 多用途组织层级：迁移回填/parity/服务写契约/切换投影测试。"""
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from meta.core import org_domain, org_hierarchy_scope, org_scope
from meta.core.domain_error import DomainError
from meta.migrations import v661__org_domain_hierarchy as v626
from meta.services.org_hierarchy_service import OrgHierarchyService
from meta.services.org_scope_service import OrgScopeService


def _build_db(path, with_team=False):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code TEXT, name TEXT, org_kind TEXT, org_subtype TEXT, '
            "org_type TEXT, parent_id INTEGER, status TEXT DEFAULT 'active', "
            'tenant_id INTEGER DEFAULT 1)')
        conn.execute(
            'CREATE TABLE org_functions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'org_id INTEGER, function_type TEXT, is_primary INTEGER DEFAULT 0)')
        conn.execute(
            'CREATE TABLE org_unit (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code TEXT, name TEXT, org_type TEXT, parent_id INTEGER, '
            'legal_entity_id INTEGER, security_org_id INTEGER, '
            'status TEXT DEFAULT \'active\', tenant_id INTEGER DEFAULT 1)')
        conn.execute(
            'CREATE TABLE org_hierarchy (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'ancestor_id INTEGER, descendant_id INTEGER, depth INTEGER, '
            'effective_start_date TEXT, effective_end_date TEXT, '
            'effective_sequence INTEGER DEFAULT 1, tenant_id INTEGER DEFAULT 1)')
        conn.executemany(
            'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
            'parent_id) VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (1, 'le', '法人', 'legal_entity', 'company', 'company', None),
                (2, 'div', '事业部', 'operating_unit', 'division', 'division', 1),
                (3, 'dept', '部门', 'operating_unit', 'department', 'department', 2),
                (4, 'dept2', '子部门', 'operating_unit', 'department', 'department', 3),
            ])
        if with_team:
            conn.execute(
                'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
                "parent_id) VALUES (5, 'team', '团队', 'team', 'team', 'team', 3)")
        conn.executemany(
            'INSERT INTO org_unit (id, code, name, org_type, parent_id, '
            'legal_entity_id, security_org_id) VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (10, 'u_company', '公司', 'company', None, 1, 1),
                (20, 'u_bu', '业务单元', 'business_unit', 10, 1, 1),
                (30, 'u_dept', '部门', 'department', 20, 1, 1),
                (40, 'u_team', '团队', 'team', 30, 1, 1),
            ])
        conn.commit()
    finally:
        conn.close()


def _env(**kwargs):
    base = {
        'ORG_HIERARCHY_WRITE_MODE': 'readonly',
        'ORG_HIERARCHY_SOURCE': 'legacy',
        'ORG_HIERARCHY_SOURCE_SECURITY': '',
        'ORG_HIERARCHY_SOURCE_MANAGEMENT': '',
    }
    base.update(kwargs)
    return patch.dict(os.environ, base, clear=False)


class HierarchyMigrationTest(unittest.TestCase):
    def test_migrate_backfill_parity_idempotent_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path_(tmp) / 'org.db'
            _build_db(db, with_team=True)
            self.assertTrue(v626.migrate(db))
            self.assertTrue(v626.verify(db))

            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            try:
                defs = {r['code']: dict(r) for r in conn.execute(
                    'SELECT * FROM org_hierarchy_defs')}
                self.assertEqual(set(defs), {'security_default', 'hcm_management'})
                self.assertEqual(defs['security_default']['purpose'], 'security')
                self.assertEqual(defs['security_default']['scope_entity'], 'org')
                self.assertEqual(defs['hcm_management']['purpose'], 'management')
                self.assertEqual(defs['hcm_management']['scope_entity'], 'org_unit')

                sec_id = defs['security_default']['id']
                sec_nodes = {
                    r['org_id']: r['parent_org_id'] for r in conn.execute(
                        'SELECT org_id, parent_org_id FROM org_hierarchy_nodes '
                        'WHERE hierarchy_id = ?', (sec_id,))
                }
                # team(5) 不参与 security 层级（org_kind_policy.team.in_hierarchy=false）
                self.assertEqual(sec_nodes, {1: None, 2: 1, 3: 2, 4: 3})

                mgt_id = defs['hcm_management']['id']
                mgt_nodes = {
                    r['org_id']: r['parent_org_id'] for r in conn.execute(
                        'SELECT org_id, parent_org_id FROM org_hierarchy_nodes '
                        'WHERE hierarchy_id = ?', (mgt_id,))
                }
                self.assertEqual(mgt_nodes, {10: None, 20: 10, 30: 20, 40: 30})

                service = OrgHierarchyService(conn)
                self.assertTrue(service.parity_report()['ok'])
                sec_tree = service.as_of_tree('security_default')
                self.assertEqual(sec_tree[0]['org_id'], 1)
                self.assertEqual(sec_tree[0]['children'][0]['org_id'], 2)
                self.assertNotIn(5, service.descendants('security_default', 1))
            finally:
                conn.close()

            # 幂等：重复 migrate 不重复建定义/版本/节点
            self.assertTrue(v626.migrate(db))
            conn = sqlite3.connect(str(db))
            try:
                self.assertEqual(conn.execute(
                    'SELECT COUNT(*) FROM org_hierarchy_defs').fetchone()[0], 2)
                self.assertEqual(conn.execute(
                    'SELECT COUNT(*) FROM org_hierarchy_versions').fetchone()[0], 2)
                self.assertEqual(conn.execute(
                    'SELECT COUNT(*) FROM org_hierarchy_nodes').fetchone()[0], 8)
            finally:
                conn.close()
            self.assertTrue(v626.verify(db))

            self.assertTrue(v626.rollback(db))
            conn = sqlite3.connect(str(db))
            try:
                for table in ('org_hierarchy_defs', 'org_hierarchy_versions',
                              'org_hierarchy_nodes', 'org_hierarchy_closures'):
                    self.assertFalse(v626._table_exists(conn, table), table)
                # 旧表与旧数据不因回滚被改写
                self.assertEqual(conn.execute(
                    'SELECT parent_id FROM orgs WHERE id=4').fetchone()[0], 3)
            finally:
                conn.close()

    def test_verify_detects_closure_drift_and_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path_(tmp) / 'org.db'
            _build_db(db)
            v626.migrate(db)
            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    'DELETE FROM org_hierarchy_closures WHERE depth = 0 AND ancestor_id = 4')
                conn.commit()
            finally:
                conn.close()
            self.assertFalse(v626.verify(db))


def Path_(tmp):
    from pathlib import Path
    return Path(tmp)


class HierarchyServiceWriteTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        from pathlib import Path
        self.db = Path(self._tmp.name) / 'org.db'
        _build_db(self.db)
        v626.migrate(self.db)
        self.conn = sqlite3.connect(str(self.db))
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.svc = OrgHierarchyService(self.conn)

    def _active_version(self, code='security_default', as_of=None):
        return self.svc.get_active_version(code, as_of=as_of)

    def test_readonly_write_rejected(self):
        with _env(ORG_HIERARCHY_WRITE_MODE='readonly'):
            with self.assertRaises(DomainError) as ctx:
                self.svc.create_draft_version(
                    self.svc._get_def('security_default')['id'], '2026-06-01')
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_READ_ONLY')

    def test_default_hierarchy_unique_and_grantable_guard(self):
        with self.assertRaises(DomainError) as ctx:
            self.svc.get_default_hierarchy('nonexistent')
        self.assertIn(ctx.exception.code, ('ORG_PURPOSE_GRANT_FORBIDDEN', 'NOT_FOUND'))
        self.assertTrue(self.svc.is_grantable('security_default'))
        self.assertFalse(self.svc.is_grantable('hcm_management'))
        with self.assertRaises(DomainError) as ctx:
            self.svc.assert_can_grant_permission('hcm_management')
        self.assertEqual(ctx.exception.code, 'ORG_PURPOSE_GRANT_FORBIDDEN')

    def test_draft_validation_errors(self):
        defn = self.svc._get_def('security_default')
        with _env(ORG_HIERARCHY_WRITE_MODE='new'):
            draft = self.svc.create_draft_version(defn['id'], '2026-06-01')
            vid = draft['id']
            # 缺父节点
            self.svc.replace_draft_nodes(vid, [(1, None), (2, 99)])
            with self.assertRaises(DomainError) as ctx:
                self.svc.validate_draft(vid)
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_PARENT_INVALID')
            # 成环
            self.svc.replace_draft_nodes(vid, [
                {'org_id': 1, 'parent_org_id': 2, 'is_root': False},
                {'org_id': 2, 'parent_org_id': 1, 'is_root': False},
            ])
            with self.assertRaises(DomainError) as ctx:
                self.svc.validate_draft(vid)
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_CYCLE')
            # 多根
            self.svc.replace_draft_nodes(vid, [(1, None), (2, None)])
            with self.assertRaises(DomainError) as ctx:
                self.svc.validate_draft(vid)
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_PARENT_INVALID')
            # 子类型矩阵（department 不允许 legal_entity? 用 department 节点在 security 合法；
            # 插入非法节点 org#999 不存在）
            self.svc.replace_draft_nodes(vid, [(1, None), (999, 1)])
            with self.assertRaises(DomainError) as ctx:
                self.svc.validate_draft(vid)
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_PARENT_INVALID')
            # 深度 > 10
            self.conn.executemany(
                'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
                'parent_id) VALUES (?, ?, ?, ?, ?, ?, ?)', [
                    (100 + i, 'd%d' % i, 'D%d' % i, 'operating_unit',
                     'department', 'department', None) for i in range(11)
                ])
            nodes = [(1, None)] + [(100 + i, 1 if i == 0 else 99 + i)
                                   for i in range(11)]
            self.svc.replace_draft_nodes(vid, nodes)
            with self.assertRaises(DomainError) as ctx:
                self.svc.validate_draft(vid)
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_PARENT_INVALID')

    def test_publish_switches_version_and_rebuilds_closure(self):
        defn = self.svc._get_def('security_default')
        with _env(ORG_HIERARCHY_WRITE_MODE='new'):
            v1 = self._active_version()
            draft = self.svc.create_draft_version(
                defn['id'], '2026-01-01', copy_from_version=v1['id'],
                change_note='移动 4 到 2')
            vid = draft['id']
            self.svc.replace_draft_nodes(vid, [
                {'org_id': 1, 'parent_org_id': None},
                {'org_id': 2, 'parent_org_id': 1},
                {'org_id': 3, 'parent_org_id': 2},
                {'org_id': 4, 'parent_org_id': 2},
            ])
            report = self.svc.validate_draft(vid)
            self.assertTrue(report['valid'])
            self.assertEqual(report['depth_max'], 2)

            published = self.svc.publish_version(vid, effective_from='2026-01-01')
            self.assertEqual(published['status'], 'published')
            old = self.svc._get_version(v1['id'])
            self.assertEqual(str(old['effective_to'])[:10], '2026-01-01')
            self.assertEqual(self._active_version(as_of='2025-12-31')['id'], v1['id'])
            self.assertEqual(self._active_version(as_of='2026-12-19')['id'], vid)

            self.assertEqual(self.svc.ancestors('security_default', 4), [1, 2, 4])
            self.assertEqual(self.svc.ancestors(
                'security_default', 4, include_self=False), [1, 2])
            self.assertEqual(self.svc.descendants('security_default', 2), [2, 3, 4])
            self.assertEqual(self.svc.descendants(
                'security_default', 2, include_self=False), [3, 4])
            tree = self.svc.as_of_tree('security_default')
            self.assertEqual(tree[0]['org_id'], 1)
            self.assertEqual(tree[0]['children'][0]['org_id'], 2)
            self.assertEqual(
                sorted(c['org_id'] for c in tree[0]['children'][0]['children']),
                [3, 4])

            # 已发布版本不能再发布
            with self.assertRaises(DomainError) as ctx:
                self.svc.publish_version(vid)
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_VERSION_INVALID')

            # 归档
            archived = self.svc.archive_version(vid)
            self.assertEqual(archived['status'], 'archived')

    def test_publish_order_and_overlap_rejected(self):
        defn = self.svc._get_def('security_default')
        with _env(ORG_HIERARCHY_WRITE_MODE='new'):
            v1 = self._active_version()
            d1 = self.svc.create_draft_version(
                defn['id'], '2026-06-01', copy_from_version=v1['id'])
            self.svc.publish_version(d1['id'], effective_from='2026-06-01')
            # 同 effective_from 创建即冲突
            with self.assertRaises(DomainError) as ctx:
                self.svc.create_draft_version(
                    defn['id'], '2026-06-01', copy_from_version=v1['id'])
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_VERSION_INVALID')
            # 早于最新已发布版本生效日
            d2 = self.svc.create_draft_version(
                defn['id'], '2026-03-01', copy_from_version=v1['id'])
            with self.assertRaises(DomainError) as ctx:
                self.svc.publish_version(d2['id'])
            self.assertEqual(ctx.exception.code, 'ORG_HIERARCHY_VERSION_INVALID')

    def test_management_and_security_cutover_projection(self):
        defn = self.svc._get_def('security_default')
        mgt = self.svc._get_def('hcm_management')
        with _env(ORG_HIERARCHY_WRITE_MODE='new',
                  ORG_HIERARCHY_SOURCE='legacy',
                  ORG_HIERARCHY_SOURCE_SECURITY='new',
                  ORG_HIERARCHY_SOURCE_MANAGEMENT='new'):
            # security 新版本：4 从 3 移到 2
            sv1 = self._active_version('security_default')
            sd = self.svc.create_draft_version(
                defn['id'], '2026-01-01', copy_from_version=sv1['id'])
            self.svc.replace_draft_nodes(sd['id'], [
                (1, None), (2, 1), (3, 2), (4, 2)])
            self.svc.publish_version(sd['id'], effective_from='2026-01-01')
            self.assertEqual(self.conn.execute(
                'SELECT parent_id FROM orgs WHERE id=4').fetchone()[0], 2)

            scope = OrgScopeService(self.conn)
            self.assertEqual(scope.expand_subtree([1]), {1, 2, 3, 4})
            with _env(ORG_HIERARCHY_SOURCE='legacy'):
                legacy_scope = OrgScopeService(self.conn).expand_subtree([1])
            # 旧树已在发布时投影为一致，因此对比的是投影后旧树；新闭包结果与旧 CTE 一致
            self.assertEqual(scope.expand_subtree([1]), legacy_scope)
            self.assertEqual(org_scope.descendant_org_ids(self.conn, 2), [3, 4])
            self.assertEqual(org_scope.ancestor_org_ids(self.conn, 4), [2, 1])

            # hcm management 新版本：40 从 30 移到 20
            mv1 = self._active_version('hcm_management')
            md = self.svc.create_draft_version(
                mgt['id'], '2026-01-01', copy_from_version=mv1['id'])
            self.svc.replace_draft_nodes(md['id'], [
                (10, None), (20, 10), (30, 20), (40, 20)])
            self.svc.publish_version(md['id'], effective_from='2026-01-01')
            self.assertEqual(self.conn.execute(
                'SELECT parent_id FROM org_unit WHERE id=40').fetchone()[0], 20)

            # 回滚重建旧 org_hierarchy（按旧 parent_id 投影）
            count = self.svc.rebuild_legacy_closure(as_of='2026-12-19')
            self.assertGreater(count, 0)
            rows = self.conn.execute(
                'SELECT ancestor_id, descendant_id, depth FROM org_hierarchy '
                "WHERE effective_start_date = '2026-12-19' ORDER BY ancestor_id, descendant_id"
            ).fetchall()
            pairs = {(r[0], r[1], r[2]) for r in rows}
            self.assertIn((10, 40, 2), pairs)
            self.assertIn((20, 40, 1), pairs)
            self.assertIn((40, 40, 0), pairs)

    def test_future_version_does_not_project_legacy_parent_early(self):
        defn = self.svc._get_def('security_default')
        with _env(ORG_HIERARCHY_WRITE_MODE='new',
                  ORG_HIERARCHY_SOURCE_SECURITY='new'):
            sv1 = self._active_version('security_default')
            sd = self.svc.create_draft_version(
                defn['id'], '2027-01-01', copy_from_version=sv1['id'])
            self.svc.replace_draft_nodes(sd['id'], [
                (1, None), (2, 1), (3, 2), (4, 2)])
            self.svc.publish_version(sd['id'], effective_from='2027-01-01')
            # 生效前的旧 parent 投影保持旧树
            self.assertEqual(self.conn.execute(
                'SELECT parent_id FROM orgs WHERE id=4').fetchone()[0], 3)

    def test_parity_report_detects_parent_drift(self):
        self.conn.execute('UPDATE orgs SET parent_id = 1 WHERE id = 4')
        self.conn.commit()
        report = self.svc.parity_report('security_default')
        self.assertFalse(report['ok'])
        self.assertTrue(any(d['type'] == 'parent' for d in report['differences']))


if __name__ == '__main__':
    unittest.main()


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
