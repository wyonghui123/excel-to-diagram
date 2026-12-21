# -*- coding: utf-8 -*-
"""成员投影服务测试（Q11 M2-1b）。

覆盖:
  · hire 派生行 / 幂等重算 / position_id 刷新
  · 同法人与跨法人 transfer 交接期（preview → activate）
  · terminate 撤销
  · 例外行同步（未过期 / 已过期）
  · employees.user_id 为空跳过计数
  · G3：事务失败回滚后无残留行
  · 禁止调用 org_service.add_member（唯一写者约束）
"""
from __future__ import annotations

import unittest
from unittest import mock

from meta.services import org_membership_projection_service as projection
from meta.tests.factories import _hcm_helpers as hcm


class _FailOnSql:
    """在指定 SQL 片段上抛错，用于回滚注入（模拟事务中途失败）。"""

    def __init__(self, conn, needle: str):
        self._conn = conn
        self._needle = needle

    def __getattr__(self, name):
        # 透传底层连接能力（如 PG 兼容连接的 transaction 上下文）
        return getattr(self._conn, name)

    def execute(self, sql, params=()):
        if self._needle in sql:
            raise RuntimeError('injected failure')
        return self._conn.execute(sql, params)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


class MembershipProjectionTest(unittest.TestCase):
    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_membership_projection_schema(self.conn)
        hcm.seed(self.conn, 'orgs', [
            {'id': 100, 'code': 'SEC-A', 'name': '安全组织A'},
            {'id': 200, 'code': 'SEC-B', 'name': '安全组织B'},
            {'id': 300, 'code': 'SEC-X', 'name': '例外组织'},
        ])
        hcm.seed(self.conn, 'org_unit', [
            {'id': 10, 'code': 'OU-A', 'name': '人事A', 'security_org_id': 100},
            {'id': 20, 'code': 'OU-B', 'name': '人事B', 'security_org_id': 200},
        ])
        hcm.seed(self.conn, 'employees', [
            {'id': 1, 'user_id': 501, 'org_id': 10, 'position_id': None,
             'status': 'active'},
        ])
        hcm.seed(self.conn, 'employment', [
            {'id': 11, 'person_id': 1, 'employee_id': 1, 'legal_entity_id': 1,
             'employment_type': 'full_time', 'service_start_date': '2026-01-01',
             'status': 'active'},
        ])
        hcm.seed(self.conn, 'assignment', [
            {'id': 21, 'employment_id': 11, 'position_id': 900, 'org_unit_id': 10,
             'is_primary': 1, 'status': 'active',
             'effective_start_date': '2026-01-01', 'effective_end_date': None},
        ])
        self.conn.commit()
        self.addCleanup(hcm.close, self.conn)

    # ------------------------------------------------------------------ 工具
    def _member_rows(self, source=None):
        sql = ('SELECT id, user_id, org_id, source, source_assignment_id, '
               'effective_from, effective_to, access_mode FROM org_members')
        params = ()
        if source is not None:
            sql += ' WHERE source = ?'
            params = (source,)
        sql += ' ORDER BY org_id'
        return self.conn.execute(sql, params).fetchall()

    def _position_id(self, employee_id=1):
        row = self.conn.execute(
            'SELECT position_id FROM employees WHERE id = ?', (employee_id,)
        ).fetchone()
        return row[0]

    # ------------------------------------------------------------------ 用例
    def test_hire_creates_derived_row_and_refreshes_position(self):
        result = projection.rebuild_user(self.conn, 501, as_of='2026-06-01')

        self.assertEqual(result['created'], 1)
        self.assertEqual(result['skipped_no_user'], 0)
        rows = self._member_rows()
        self.assertEqual(len(rows), 1)
        _id, user_id, org_id, source, assignment_id, eff_from, eff_to, mode = rows[0]
        self.assertEqual((user_id, org_id, source), (501, 100, 'derived'))
        self.assertEqual(assignment_id, 21)
        self.assertEqual(eff_from, '2026-01-01')
        self.assertIsNone(eff_to)
        self.assertEqual(mode, 'write')
        self.assertEqual(self._position_id(), 900)

    def test_rebuild_is_idempotent(self):
        projection.rebuild_user(self.conn, 501, as_of='2026-06-01')
        again = projection.rebuild_user(self.conn, 501, as_of='2026-06-01')

        self.assertEqual(again['created'], 0)
        self.assertEqual(again['unchanged'], 1)
        self.assertEqual(len(self._member_rows('derived')), 1)

    def test_exception_rows_synced_and_expired_excluded(self):
        hcm.seed(self.conn, 'security_member_exception', [
            {'id': 1, 'user_id': 501, 'org_id': 300, 'reason': '审计',
             'expires_at': '2099-01-01 00:00:00'},
            {'id': 2, 'user_id': 501, 'org_id': 200, 'reason': '已过期',
             'expires_at': '2000-01-01 00:00:00'},
        ])
        result = projection.rebuild_user(self.conn, 501, as_of='2026-06-01')

        self.assertEqual(result['exceptions'], 1)
        rows = self._member_rows('exception')
        self.assertEqual(len(rows), 1)
        _id, _uid, org_id, _src, assignment_id, _eff_from, eff_to, _mode = rows[0]
        self.assertEqual(org_id, 300)
        self.assertIsNone(assignment_id)
        self.assertEqual(eff_to, '2099-01-01')

    def test_transfer_preview_and_activate_same_legal_entity(self):
        projection.rebuild_user(self.conn, 501, as_of='2026-06-01')
        hcm.seed(self.conn, 'assignment', [
            {'id': 22, 'employment_id': 11, 'position_id': 910, 'org_unit_id': 20,
             'is_primary': 1, 'status': 'active',
             'effective_start_date': '2026-07-01', 'effective_end_date': None},
        ])

        preview = projection.apply_transfer_preview(
            self.conn, 22, effective_date='2026-07-01')
        self.assertEqual(preview['handover_days'], 7)
        self.assertEqual(preview['effective_from'], '2026-06-24')
        rows = {r[2]: r for r in self._member_rows('derived')}
        self.assertEqual(rows[100][6], '2026-07-02')  # 旧组织保留到生效日次日
        self.assertEqual(rows[200][5], '2026-06-24')  # 新组织提前 N 天可读
        self.assertEqual(rows[200][7], 'read')

        activated = projection.activate_transfer(
            self.conn, 22, effective_date='2026-07-01')
        self.assertEqual(activated['access_mode'], 'write')
        rows = {r[2]: r for r in self._member_rows('derived')}
        self.assertEqual(rows[200][5], '2026-07-01')
        self.assertEqual(rows[200][7], 'write')
        self.assertEqual(rows[200][4], 22)

    def test_transfer_preview_cross_legal_entity(self):
        hcm.seed(self.conn, 'employment', [
            {'id': 12, 'person_id': 1, 'employee_id': 1, 'legal_entity_id': 2,
             'employment_type': 'full_time', 'service_start_date': '2026-08-01',
             'status': 'active'},
        ])
        hcm.seed(self.conn, 'assignment', [
            {'id': 23, 'employment_id': 12, 'position_id': 920, 'org_unit_id': 20,
             'is_primary': 1, 'status': 'active',
             'effective_start_date': '2026-08-01', 'effective_end_date': None},
        ])
        projection.rebuild_user(self.conn, 501, as_of='2026-06-01')

        projection.apply_transfer_preview(self.conn, 23, effective_date='2026-08-01')
        rows = {r[2]: r for r in self._member_rows('derived')}
        self.assertEqual(rows[200][7], 'read')
        self.assertEqual(rows[200][5], '2026-07-25')
        self.assertEqual(rows[100][6], '2026-08-02')

    def test_terminate_revokes_membership(self):
        projection.rebuild_user(self.conn, 501, as_of='2026-06-01')
        hcm.update_row(self.conn, 'assignment',
                       {'effective_end_date': '2026-06-30'}, {'id': 21})
        self.conn.commit()

        result = projection.apply_assignment_change(
            self.conn, 21, change_type='terminate')

        self.assertEqual(result['deleted'], 1)
        self.assertEqual(self._member_rows('derived'), [])
        self.assertIsNone(self._position_id())

    def test_employment_end_revokes_membership(self):
        projection.rebuild_user(self.conn, 501, as_of='2026-06-01')
        result = projection.apply_employment_end(
            self.conn, 11, effective_date='2026-06-30')

        self.assertEqual(result['affected'], 1)
        self.assertEqual(result['skipped_no_user'], 0)
        self.assertEqual(self._member_rows('derived'), [])

    def test_employee_without_user_is_skipped(self):
        hcm.update_row(self.conn, 'employees', {'user_id': None}, {'id': 1})
        self.conn.commit()

        result = projection.apply_assignment_change(
            self.conn, 21, change_type='hire')

        self.assertEqual(result['skipped_no_user'], 1)
        self.assertIsNone(result['user_id'])
        self.assertEqual(self._member_rows(), [])

    def test_unmapped_org_unit_raises(self):
        hcm.update_row(self.conn, 'org_unit',
                       {'security_org_id': None}, {'id': 10})
        self.conn.commit()

        with self.assertRaises(projection.MembershipProjectionError) as ctx:
            projection.rebuild_user(self.conn, 501, as_of='2026-06-01')
        self.assertEqual(ctx.exception.code, 'org_unit_unmapped')
        self.assertEqual(self._member_rows(), [])

    def test_failure_rollback_leaves_no_residual_rows(self):
        failing = _FailOnSql(self.conn, 'SET position_id')

        with self.assertRaises(RuntimeError):
            projection.rebuild_user(failing, 501, as_of='2026-06-01')

        self.assertEqual(self._member_rows(), [])
        self.assertIsNone(self._position_id())

    def test_never_calls_org_service_add_member(self):
        with mock.patch(
            'meta.services.org_service.OrgService.add_member',
            side_effect=AssertionError('投影服务不得调用 org_service.add_member'),
        ):
            projection.rebuild_user(self.conn, 501, as_of='2026-06-01')
        self.assertEqual(len(self._member_rows('derived')), 1)


class MembershipProjectionTenantTest(unittest.TestCase):
    """租户列存在时读写必须带 tenant_id。"""

    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_membership_projection_schema(self.conn, with_tenant=True)
        hcm.seed(self.conn, 'orgs', [
            {'id': 100, 'code': 'SEC-A', 'name': '安全组织A'},
        ])
        hcm.seed(self.conn, 'org_unit', [
            {'id': 10, 'code': 'OU-A', 'name': '人事A',
             'security_org_id': 100, 'tenant_id': 1},
        ])
        hcm.seed(self.conn, 'employees', [
            {'id': 1, 'user_id': 501, 'org_id': 10, 'position_id': None,
             'status': 'active', 'tenant_id': 1},
        ])
        hcm.seed(self.conn, 'employment', [
            {'id': 11, 'person_id': 1, 'employee_id': 1, 'legal_entity_id': 1,
             'employment_type': 'full_time', 'service_start_date': '2026-01-01',
             'status': 'active', 'tenant_id': 1},
        ])
        hcm.seed(self.conn, 'assignment', [
            {'id': 21, 'employment_id': 11, 'position_id': 900, 'org_unit_id': 10,
             'is_primary': 1, 'status': 'active',
             'effective_start_date': '2026-01-01', 'effective_end_date': None,
             'tenant_id': 1},
        ])
        self.conn.commit()
        self.addCleanup(hcm.close, self.conn)

    def test_projection_writes_current_tenant(self):
        result = projection.rebuild_user(self.conn, 501, as_of='2026-06-01')

        self.assertEqual(result['created'], 1)
        row = self.conn.execute(
            'SELECT tenant_id, org_id FROM org_members WHERE user_id = 501'
        ).fetchone()
        self.assertEqual(tuple(row), (1, 100))


if __name__ == '__main__':
    unittest.main()


# --- P2 PG 兼容（批 62）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
