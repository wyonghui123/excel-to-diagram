# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 岗位汇报线测试用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具通过 new_compat_conn 翻译 SQLite DDL 到 PG，双后端已验证
"""OD-P4 岗位报告线：边回填 / reports_to·matrix·project / 单父无环 / 直属经理推导。"""
import unittest

from meta.core.domain_error import DomainError
from meta.migrations import v663__org_domain_role_position_hierarchy as v628
from meta.services.position_hierarchy_service import PositionHierarchyService
from meta.tests.test_db_support import new_compat_conn

TYPE_INVALID = 'POSITION_HIERARCHY_TYPE_INVALID'
CYCLE_CODE = 'POSITION_HIERARCHY_CYCLE'


class PositionHierarchyTestBase(unittest.TestCase):
    def setUp(self):
        self.conn = new_compat_conn('position_hierarchy.db')
        self.conn.execute(
            'CREATE TABLE position (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'tenant_id INTEGER DEFAULT 1, code TEXT, title TEXT, '
            'org_unit_id INTEGER, reports_to_position_id INTEGER, '
            'created_at DATETIME, status TEXT DEFAULT \'active\')')
        self.conn.execute(
            'CREATE TABLE assignment (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'tenant_id INTEGER DEFAULT 1, employee_id INTEGER, employment_id INTEGER, '
            'position_id INTEGER, org_unit_id INTEGER, manager_employee_id INTEGER, '
            'is_primary INTEGER DEFAULT 0, status TEXT DEFAULT \'active\', '
            'effective_start_date TEXT, effective_end_date TEXT)')
        self.conn.executemany(
            'INSERT INTO position (id, code, title, reports_to_position_id, created_at) '
            'VALUES (?, ?, ?, ?, ?)', [
                (1, 'CEO', '总经理', None, '2020-01-01 09:00:00'),
                (2, 'VP', '副总', 1, '2026-01-15 09:00:00'),
                (3, 'MGR', '经理', 2, None),
                (4, 'ENG', '工程师', None, '2026-02-01 00:00:00'),
            ])
        v628.migrate_conn(self.conn)
        self.conn.commit()
        self.svc = PositionHierarchyService(self.conn)

    def tearDown(self):
        self.conn.close()

    def _assert_error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DomainError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code,
                         '期望 %s 实际 %s: %s' % (code, ctx.exception.code, ctx.exception))
        return ctx.exception


class PositionHierarchyBackfillTest(PositionHierarchyTestBase):
    def test_migration_backfills_edges_and_verifies(self):
        rows = self.conn.execute(
            'SELECT position_id, reports_to_position_id, hierarchy_type_code, '
            'substr(effective_from, 1, 10), effective_to FROM position_hierarchy_edges '
            'ORDER BY position_id').fetchall()
        self.assertEqual(rows, [
            (2, 1, 'reports_to', '2026-01-15', None),
            (3, 2, 'reports_to', '1970-01-01', None),
        ])
        self.assertTrue(v628.verify_conn(self.conn))
        # 幂等重跑不产生重复边
        v628.migrate_conn(self.conn)
        count = self.conn.execute(
            'SELECT COUNT(*) FROM position_hierarchy_edges').fetchone()[0]
        self.assertEqual(count, 2)
        self.assertTrue(v628.verify_conn(self.conn))

    def test_rollback_drops_tables_but_keeps_legacy_columns(self):
        self.assertTrue(v628.rollback_conn(self.conn))
        self.assertFalse(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='position_hierarchy_edges'").fetchone())
        self.assertEqual(self.conn.execute(
            'SELECT reports_to_position_id FROM position WHERE id = 2').fetchone()[0], 1)


class PositionHierarchyWriteTest(PositionHierarchyTestBase):
    def test_matrix_edge_does_not_touch_org_tree_or_reports_to_projection(self):
        edge = self.svc.add_edge(4, 1, 'matrix', effective_from='2026-12-19')
        self.assertEqual(edge['hierarchy_type_code'], 'matrix')
        self.assertIsNone(self.conn.execute(
            'SELECT reports_to_position_id FROM position WHERE id = 4').fetchone()[0])
        matrix = self.svc.reports_by_type(4, 'matrix', as_of='2026-12-20')
        self.assertEqual(len(matrix), 1)
        self.assertEqual(matrix[0]['reports_to_position_id'], 1)
        self.assertEqual(self.svc.reports_by_type(4, as_of='2026-12-20'), matrix)
        # 同一岗位可并行 reports_to + matrix，互不覆盖
        primary = self.svc.add_edge(4, 2, None, effective_from='2026-12-19')
        self.assertEqual(primary['hierarchy_type_code'], 'reports_to')
        self.assertEqual(self.conn.execute(
            'SELECT reports_to_position_id FROM position WHERE id = 4').fetchone()[0], 2)
        self.assertEqual(len(self.svc.reports_by_type(4, as_of='2026-12-20')), 2)

    def test_single_parent_overlap_self_and_cycle_rejected(self):
        self.svc.add_edge(4, 1, 'reports_to', effective_from='2026-12-19')
        self._assert_error(
            TYPE_INVALID, self.svc.add_edge, 4, 2, 'reports_to',
            effective_from='2026-12-20')
        self._assert_error(
            CYCLE_CODE, self.svc.add_edge, 1, 4, 'reports_to',
            effective_from='2026-12-19')
        self._assert_error(
            CYCLE_CODE, self.svc.add_edge, 3, 3, 'project',
            effective_from='2026-12-19')
        self._assert_error(
            TYPE_INVALID, self.svc.add_edge, 4, 1, 'unknown_type',
            effective_from='2026-12-19')
        self._assert_error(
            TYPE_INVALID, self.svc.add_edge, 4, 999, 'project',
            effective_from='2026-12-19')

    def test_set_reports_to_projects_and_closes_half_open_interval(self):
        # position 3 既有 reports_to 2 开放边（1970 起）
        new_edge = self.svc.set_reports_to(3, 1, effective_from='2026-12-19')
        self.assertEqual(new_edge['reports_to_position_id'], 1)
        self.assertEqual(self.conn.execute(
            'SELECT reports_to_position_id FROM position WHERE id = 3').fetchone()[0], 1)
        rows = self.conn.execute(
            'SELECT reports_to_position_id, substr(effective_from, 1, 10), '
            'effective_to FROM position_hierarchy_edges WHERE position_id = 3 '
            'AND hierarchy_type_code = \'reports_to\' ORDER BY effective_from').fetchall()
        self.assertEqual(rows[0][0], 2)
        self.assertEqual(rows[0][2], '2026-12-19')
        self.assertEqual(rows[1], (1, '2026-12-19', None))
        # as_of 读取旧边
        old = self.svc.reports_to(3, as_of='2026-12-18')
        self.assertEqual(old['reports_to_position_id'], 2)
        # end_primary 后投影清空
        self.svc.end_primary(3, effective_to='2026-12-25')
        self.assertIsNone(self.conn.execute(
            'SELECT reports_to_position_id FROM position WHERE id = 3').fetchone()[0])
        self.assertTrue(v628.verify_conn(self.conn))

    def test_change_reports_to_same_date_merges_single_edge(self):
        opened = self.svc.set_reports_to(4, 2, effective_from='2026-12-19')
        merged = self.svc.set_reports_to(4, 1, effective_from='2026-12-19')
        self.assertEqual(merged['id'], opened['id'])
        self.assertEqual(merged['reports_to_position_id'], 1)
        rows = self.conn.execute(
            'SELECT reports_to_position_id FROM position_hierarchy_edges '
            "WHERE position_id = 4 AND hierarchy_type_code = 'reports_to'").fetchall()
        self.assertEqual(rows, [(1,)])


class PositionHierarchyManagerTest(PositionHierarchyTestBase):
    def _assign(self, assignment_id, position_id, employee_id, primary,
                status='active', start='2026-01-01', end=None,
                manager_employee_id=None):
        self.conn.execute(
            'INSERT INTO assignment (id, employee_id, position_id, is_primary, status, '
            'effective_start_date, effective_end_date, manager_employee_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [assignment_id, employee_id, position_id, primary, status, start, end,
             manager_employee_id])

    def test_manager_derived_from_parent_position_active_primary(self):
        self._assign(1, 1, 500, 1)
        self._assign(2, 1, 501, 0)
        result = self.svc.manager_of_position(2, as_of='2026-12-19')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['employee_id'], 500)
        self.assertEqual(result['manager_position_id'], 1)

    def test_manager_conflict_returns_empty_not_row_order(self):
        self._assign(1, 1, 500, 0)
        self._assign(2, 1, 501, 0)
        result = self.svc.manager_of_position(2, as_of='2026-12-19')
        self.assertEqual(result['status'], 'ambiguous')
        self.assertIsNone(result['employee_id'])

    def test_no_primary_and_single_active_uses_it(self):
        self._assign(1, 1, 500, 0)
        result = self.svc.manager_of_position(2, as_of='2026-12-19')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['employee_id'], 500)

    def test_no_assignment_and_no_edge_statuses(self):
        result = self.svc.manager_of_position(2, as_of='2026-12-19')
        self.assertEqual(result['status'], 'no_assignment')
        root = self.svc.manager_of_position(1, as_of='2026-12-19')
        self.assertEqual(root['status'], 'no_edge')

    def test_inactive_assignment_snapshot_does_not_affect_derivation(self):
        self._assign(1, 1, 500, 1)
        # 2 号岗位占用者的旧快照 manager_employee_id 不同，不得参与推导
        self._assign(9, 2, 777, 1, manager_employee_id=999)
        result = self.svc.manager_of_position(2, as_of='2026-12-19')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['employee_id'], 500)
        # 未来才生效的占用不参与当前推导
        self._assign(3, 1, 888, 1, start='2027-01-01')
        result = self.svc.manager_of_position(2, as_of='2026-12-19')
        self.assertEqual(result['employee_id'], 500)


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
