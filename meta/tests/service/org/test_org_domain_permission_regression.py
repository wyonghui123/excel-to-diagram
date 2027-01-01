# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 权限作用域快照回归用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P2 组织层级切换前后权限作用域快照 0 diff 回归。"""
import os
import unittest
from unittest.mock import patch

import pytest

from meta.core import org_scope
from meta.migrations import v661__org_domain_hierarchy as v626
from meta.services.org_scope_service import OrgScopeService
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


def _build(conn):
    conn.execute(
        'CREATE TABLE orgs (id INTEGER PRIMARY KEY, '
        'code TEXT, name TEXT, org_kind TEXT, org_subtype TEXT, '
        "org_type TEXT, parent_id INTEGER, status TEXT DEFAULT 'active', "
        'tenant_id INTEGER DEFAULT 1)')
    conn.execute(
        'CREATE TABLE org_members (id INTEGER PRIMARY KEY, '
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
        conn = new_compat_conn('perm.db')
        _build(conn)
        with _env('legacy'):
            legacy_snapshot = _snapshot(conn)

        self.assertTrue(v626.migrate_conn(conn))
        conn.commit()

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
