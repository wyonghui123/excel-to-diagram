# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 权限作用域快照回归用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P2 组织层级切换前后权限作用域快照 0 diff 回归。"""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meta.core import org_scope
from meta.migrations import v661__org_domain_hierarchy as v626
from meta.services.org_scope_service import OrgScopeService


def _build(path):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code TEXT, name TEXT, org_kind TEXT, org_subtype TEXT, '
            "org_type TEXT, parent_id INTEGER, status TEXT DEFAULT 'active', "
            'tenant_id INTEGER DEFAULT 1)')
        conn.execute(
            'CREATE TABLE org_members (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'org_id INTEGER, user_id INTEGER, tenant_id INTEGER DEFAULT 1)')
        conn.executemany(
            'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
            'parent_id) VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (1, 'a', 'A', 'legal_entity', 'company', 'company', None),
                (2, 'b', 'B', 'operating_unit', 'division', 'division', 1),
                (3, 'c', 'C', 'operating_unit', 'department', 'department', 2),
                (4, 'd', 'D', 'operating_unit', 'department', 'department', 2),
                (5, 'e', 'E', 'operating_unit', 'department', 'department', 3),
            ])
        conn.executemany(
            'INSERT INTO org_members (org_id, user_id) VALUES (?, ?)',
            [(3, 101), (5, 102), (4, 103)])
        conn.commit()
    finally:
        conn.close()


def _env(source):
    return patch.dict(os.environ, {
        'ORG_HIERARCHY_SOURCE': source,
        'ORG_HIERARCHY_SOURCE_SECURITY': '',
        'ORG_HIERARCHY_SOURCE_MANAGEMENT': '',
        'ORG_HIERARCHY_WRITE_MODE': 'readonly',
    }, clear=False)


def _snapshot(conn):
    scope = OrgScopeService(conn)
    return {
        'expand': {org: sorted(scope.expand_subtree([org])) for org in range(1, 6)},
        'ancestors': {org: org_scope.ancestor_org_ids(conn, org)
                      for org in range(1, 6)},
        'descendants': {org: sorted(org_scope.descendant_org_ids(conn, org))
                        for org in range(1, 6)},
        'effective': {uid: org_scope.effective_org_ids(conn, uid)
                      for uid in (101, 102, 103)},
        'subtree_users': {org: sorted(org_scope.subtree_user_ids(conn, org))
                          for org in range(1, 6)},
    }


class OrgDomainPermissionRegressionTest(unittest.TestCase):
    def test_security_cutover_permission_scope_snapshot_zero_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'perm.db'
            _build(db)
            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            try:
                with _env('legacy'):
                    legacy_snapshot = _snapshot(conn)

                self.assertTrue(v626.migrate(db))

                with _env('new'):
                    new_snapshot = _snapshot(conn)
                self.assertEqual(legacy_snapshot, new_snapshot)

                # 证明切换后读取的是新层级（闭包）而非旧 parent_id：
                # 清空旧 parent_id 后新快照仍保持同一子树
                conn.execute('UPDATE orgs SET parent_id = NULL')
                conn.commit()
                with _env('new'):
                    detached_snapshot = _snapshot(conn)
                self.assertEqual(new_snapshot, detached_snapshot)
            finally:
                conn.close()

    def test_management_purpose_not_grantable_for_permissions(self):
        from meta.core import org_domain
        from meta.core.domain_error import DomainError
        self.assertTrue(org_domain.is_grantable_purpose('security'))
        self.assertFalse(org_domain.is_grantable_purpose('management'))
        with self.assertRaises(DomainError) as ctx:
            org_domain.assert_grantable_purpose('management')
        self.assertEqual(ctx.exception.code, 'ORG_PURPOSE_GRANT_FORBIDDEN')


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
