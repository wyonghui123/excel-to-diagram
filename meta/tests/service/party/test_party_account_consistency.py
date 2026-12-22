# -*- coding: utf-8 -*-
"""FR-005 客商档案 relation_id 一致性测试。

覆盖：
- ``PartyAccountService.assert_relation_role``：合法 / 缺失 / 不存在 / 角色不符；
- ``find_orphans``：手工删关系后报 missing、角色不对报 role_mismatch；
- ``PartyAccountOrphanCheckHandler``：作业返回结构与 success 语义；
- ``PartyAccountGuardInterceptor``：写入前拦住失效 relation_id。

种子 DML 集中在 ``meta/tests/factories/party_account_fixture.py``。
"""

import unittest
from types import SimpleNamespace

from meta.core.action_context import ActionContext
from meta.core.exceptions import ValidationFailedError
from meta.services.party_account_guard_interceptor import (
    PartyAccountGuardInterceptor,
)
from meta.services.party_account_service import (
    PartyAccountOrphanCheckHandler,
    PartyAccountService,
    RelationReferenceError,
)
from meta.tests.factories.party_account_fixture import (
    attach_account,
    delete_relation,
    seed_party_accounts,
)
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path
import pytest

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

class _DS:
    """最小数据源适配器（sqlite3 内存库）。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cur


class PartyAccountConsistencyTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        self.conn.executescript(
            """
            CREATE TABLE party_relations (
                id INTEGER PRIMARY KEY,
                party1_id INTEGER NOT NULL,
                party2_id INTEGER NOT NULL,
                role VARCHAR(20) NOT NULL,
                le_org_id INTEGER,
                status VARCHAR(20) DEFAULT 'active',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE customer_accounts (
                id INTEGER PRIMARY KEY,
                relation_id INTEGER NOT NULL UNIQUE,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE vendor_accounts (
                id INTEGER PRIMARY KEY,
                relation_id INTEGER NOT NULL UNIQUE,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        self.ds = _DS(self.conn)
        seed_party_accounts(self.conn)

    def tearDown(self):
        self.conn.close()

    # ── 关系校验 ────────────────────────────────────────────────────────
    def test_assert_relation_role_ok(self):
        row = PartyAccountService(self.ds).assert_relation_role(11, 'customer')
        self.assertEqual(row['role'], 'customer')
        self.assertEqual(row['party2_id'], 1)

    def test_assert_relation_role_rejects_missing_value(self):
        with self.assertRaises(RelationReferenceError):
            PartyAccountService(self.ds).assert_relation_role(None, 'customer')

    def test_assert_relation_role_rejects_unknown_relation(self):
        with self.assertRaises(RelationReferenceError):
            PartyAccountService(self.ds).assert_relation_role(999, 'customer')

    def test_assert_relation_role_rejects_mismatch(self):
        with self.assertRaises(RelationReferenceError) as ctx:
            PartyAccountService(self.ds).assert_relation_role(11, 'vendor')
        self.assertIn('customer', str(ctx.exception))

    # ── 孤儿检测 ────────────────────────────────────────────────────────
    def test_find_orphans_clean(self):
        self.assertEqual(PartyAccountService(self.ds).find_orphans(), [])

    def test_find_orphans_reports_missing_after_delete(self):
        delete_relation(self.conn, 11)
        orphans = PartyAccountService(self.ds).find_orphans()
        self.assertEqual(len(orphans), 1)
        self.assertEqual(orphans[0]['table'], 'customer_accounts')
        self.assertEqual(orphans[0]['id'], 101)
        self.assertEqual(orphans[0]['reason'], 'missing')

    def test_find_orphans_reports_role_mismatch(self):
        # vendor_accounts 指向 customer 关系 11 → 角色不符
        attach_account(self.conn, 'vendor_accounts', 201, 11)
        orphans = PartyAccountService(self.ds).find_orphans()
        self.assertEqual(len(orphans), 1)
        self.assertEqual(orphans[0]['table'], 'vendor_accounts')
        self.assertEqual(orphans[0]['reason'], 'role_mismatch')

    # ── 定时作业 ────────────────────────────────────────────────────────
    def test_handler_success_when_clean(self):
        result = PartyAccountOrphanCheckHandler(data_source=self.ds).execute()
        self.assertTrue(result['success'])
        self.assertEqual(result['orphan_count'], 0)

    def test_handler_reports_orphans(self):
        delete_relation(self.conn, 12)
        result = PartyAccountOrphanCheckHandler(data_source=self.ds).execute()
        self.assertFalse(result['success'])
        self.assertEqual(result['orphan_count'], 1)
        self.assertEqual(result['orphans'][0]['relation_id'], 12)

    # ── 写入守卫拦截器 ──────────────────────────────────────────────────
    def _ctx(self, action='crud_create', params=None, old_data=None,
             object_id='customer_account'):
        return ActionContext(
            meta_object=SimpleNamespace(id=object_id),
            action=action,
            params=params or {},
            data_source=self.ds,
            old_data=old_data,
        )

    def test_guard_should_execute_scope(self):
        guard = PartyAccountGuardInterceptor()
        self.assertTrue(guard.should_execute(self._ctx()))
        self.assertFalse(guard.should_execute(
            self._ctx(object_id='party')))
        self.assertFalse(guard.should_execute(
            self._ctx(action='crud_query')))

    def test_guard_blocks_unknown_relation(self):
        guard = PartyAccountGuardInterceptor()
        ctx = self._ctx(params={'relation_id': 999})
        with self.assertRaises(ValidationFailedError) as raised:
            guard.before_action(ctx)
        self.assertIn('relation_id', str(raised.exception))

    def test_guard_blocks_role_mismatch(self):
        guard = PartyAccountGuardInterceptor()
        # customer 关系 11 挂到 vendor_account → 角色不符
        ctx = self._ctx(params={'relation_id': 11},
                        object_id='vendor_account')
        with self.assertRaises(ValidationFailedError):
            guard.before_action(ctx)

    def test_guard_update_merges_old_relation_id(self):
        guard = PartyAccountGuardInterceptor()
        ctx = self._ctx(action='crud_update', params={'credit_limit': 100},
                        old_data={'id': 101, 'relation_id': 11})
        guard.before_action(ctx)  # 未改 relation_id，沿用旧值，通过

    def test_guard_allows_valid_relation(self):
        guard = PartyAccountGuardInterceptor()
        guard.before_action(self._ctx(params={'relation_id': 21}))


if __name__ == '__main__':
    unittest.main()

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
