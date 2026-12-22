# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 权限边界测试用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P2 组织层级与权限边界测试（仅 security purpose 可授权；不 fail-open）。"""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meta.core.domain_error import DomainError
from meta.core import org_scope
from meta.migrations import v661__org_domain_hierarchy as v626
from meta.services.org_hierarchy_service import OrgHierarchyService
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
            'CREATE TABLE org_unit (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'org_type TEXT, parent_id INTEGER, tenant_id INTEGER DEFAULT 1)')
        conn.executemany(
            'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, '
            'parent_id) VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (1, 'a', 'A', 'legal_entity', 'company', 'company', None),
                (2, 'b', 'B', 'operating_unit', 'division', 'division', 1),
                (3, 'c', 'C', 'operating_unit', 'department', 'department', 2),
            ])
        conn.commit()
    finally:
        conn.close()


class OrgDomainPermissionBoundaryTest(unittest.TestCase):
    def test_only_security_purpose_can_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'perm.db'
            _build(db)
            v626.migrate(db)
            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            try:
                svc = OrgHierarchyService(conn)
                sec = svc._get_def('security_default')
                mgt = svc._get_def('hcm_management')
                self.assertTrue(svc.is_grantable(sec))
                self.assertFalse(svc.is_grantable(mgt))
                self.assertEqual(svc.assert_can_grant_permission(sec)['id'], sec['id'])
                with self.assertRaises(DomainError) as ctx:
                    svc.assert_can_grant_permission(mgt)
                self.assertEqual(ctx.exception.code, 'ORG_PURPOSE_GRANT_FORBIDDEN')
            finally:
                conn.close()

    def test_security_switch_fail_closed_when_hierarchy_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'perm.db'
            _build(db)
            # 未迁移（无层级表/定义）就切到 new ⇒ 必须报错，不得回落旧树放宽
            conn = sqlite3.connect(str(db))
            try:
                with patch.dict(os.environ, {
                        'ORG_HIERARCHY_SOURCE': 'legacy',
                        'ORG_HIERARCHY_SOURCE_SECURITY': 'new'}, clear=False):
                    with self.assertRaises(DomainError):
                        OrgScopeService(conn).expand_subtree([1])
                    with self.assertRaises(DomainError):
                        org_scope.descendant_org_ids(conn, 1)
            finally:
                conn.close()

    def test_scope_delegates_to_new_hierarchy_when_security_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'perm.db'
            _build(db)
            v626.migrate(db)
            conn = sqlite3.connect(str(db))
            try:
                with patch.dict(os.environ, {
                        'ORG_HIERARCHY_SOURCE': 'legacy',
                        'ORG_HIERARCHY_SOURCE_SECURITY': 'new'}, clear=False):
                    conn.execute('UPDATE orgs SET parent_id = NULL')
                    conn.execute("UPDATE orgs SET parent_id = 1 WHERE id = 2")
                    conn.execute("UPDATE orgs SET parent_id = 2 WHERE id = 3")
                    conn.commit()
                    # 即便旧 parent 被改为别的形状，切换后仍以新闭包为准
                    conn.execute('UPDATE orgs SET parent_id = NULL WHERE id = 3')
                    conn.commit()
                    self.assertEqual(OrgScopeService(conn).expand_subtree([1]),
                                     {1, 2, 3})
                    self.assertEqual(
                        set(org_scope.descendant_org_ids(conn, 1)), {2, 3})
                    self.assertEqual(org_scope.ancestor_org_ids(conn, 3), [2, 1])
            finally:
                conn.close()

    def test_org_members_and_auth_api_contract_unchanged(self):
        """权限读取仍以 org_members/security_org_id 为源；P2 不改 auth_api 直连 join。"""
        root = Path(__file__).resolve().parents[2]
        auth_api = root / 'meta' / 'api' / 'auth_api.py'
        self.assertTrue(auth_api.exists())
        text = auth_api.read_text(encoding='utf-8')
        self.assertIn('org_members', text)
        self.assertIn('org_permission_sets', text)
        # 新层级表不得出现在 auth_api 的授权 join 中（保持既有权限快照源不变）
        self.assertNotIn('org_hierarchy_node', text)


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
