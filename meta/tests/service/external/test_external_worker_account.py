# -*- coding: utf-8 -*-
"""P0-5 ProvisionWorkerAccount 测试。

覆盖（spec §5 / §15.1 / SS23 / R3）：
- 开通：建 user 并绑定 party(person)、回写 external_workers.user_id；
- 角色只来自 external_worker 权限集，禁止员工/经理/薪酬角色；
- 幂等：已开通直接返回，不重复建号；
- 守卫：worker 不存在 / party 不存在 / 非 person / party 已停用（合并后）；
- 不写 employee / employment（外部劳动力域只读 party）；
- 失败回滚：角色授予失败时撤销账号。

种子 DML 集中于 ``meta/tests/factories/external_worker_account_fixture.py``。
"""

import sqlite3
import unittest
from unittest import mock

from meta.core.event_outbox import OUTBOX_DDL
from meta.services import external_worker_account_service as svc
from meta.services.auth_provider import _verify_password
from meta.services.permission_service import PermissionService
from meta.tests.factories.external_worker_account_fixture import (
    clear_parties,
    clear_person_contacts,
    clear_person_profiles,
    seed_external_worker,
    seed_party,
    seed_permission_set,
    seed_person_contact,
    seed_person_profile,
    seed_security_access,
    seed_timesheet,
    seed_user,
    seed_work_order,
    seed_worker_asset,
    set_party_status,
    set_party_type,
    set_timesheet_status,
    set_worker_category,
)
from meta.tests import test_db_support as _tds
import pytest


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class _DS:
    """最小数据源适配器（sqlite3 内存库）。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, list(params or ()))
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        cursor = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cursor


class ProvisionWorkerAccountTest(unittest.TestCase):
    def setUp(self):
        self.conn = _tds.new_compat_conn()
        self.conn.executescript(
            """
            CREATE TABLE parties (
                id INTEGER PRIMARY KEY,
                code VARCHAR(40) NOT NULL,
                name VARCHAR(200),
                party_type VARCHAR(20),
                status VARCHAR(20) NOT NULL DEFAULT 'active',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE external_workers (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                external_worker_no VARCHAR(40) NOT NULL,
                worker_category VARCHAR(20) NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'active',
                user_id INTEGER,
                end_date DATETIME,
                updated_at DATETIME,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE external_worker_assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_worker_id INTEGER NOT NULL,
                equipment_id INTEGER,
                issued_at DATETIME,
                returned_at DATETIME,
                status VARCHAR(16) NOT NULL DEFAULT 'assigned',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE security_accesses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                access_no VARCHAR(64) NOT NULL,
                external_worker_id INTEGER NOT NULL,
                access_type VARCHAR(16),
                granted_at DATETIME,
                revoked_at DATETIME,
                status VARCHAR(16) NOT NULL DEFAULT 'pending',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE external_work_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                engagement_id INTEGER,
                work_order_no VARCHAR(64),
                external_worker_id INTEGER NOT NULL,
                status VARCHAR(16) NOT NULL DEFAULT 'open',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE timesheets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timesheet_no VARCHAR(64),
                external_work_order_id INTEGER NOT NULL,
                period_start DATETIME,
                period_end DATETIME,
                status VARCHAR(16) NOT NULL DEFAULT 'draft',
                total_hours REAL,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_profiles (
                id INTEGER PRIMARY KEY,
                party_id INTEGER NOT NULL,
                email VARCHAR(200),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_contacts (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                contact_type VARCHAR(32) NOT NULL,
                value VARCHAR(512) NOT NULL,
                is_primary INTEGER DEFAULT 0,
                effective_start_date DATETIME NOT NULL,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username VARCHAR(64) NOT NULL,
                email VARCHAR(200) NOT NULL,
                display_name VARCHAR(200) NOT NULL,
                party_id INTEGER,
                password_hash VARCHAR(255),
                status VARCHAR(20) NOT NULL DEFAULT 'active',
                must_change_password INTEGER NOT NULL DEFAULT 0,
                token_version INTEGER NOT NULL DEFAULT 0,
                tenant_id INTEGER NOT NULL DEFAULT 1,
                UNIQUE (tenant_id, username)
            );
            CREATE TABLE permission_sets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code VARCHAR(64) NOT NULL UNIQUE,
                name VARCHAR(100) NOT NULL,
                description VARCHAR(255),
                is_system INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE orgs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code VARCHAR(100) NOT NULL UNIQUE,
                name VARCHAR(100) NOT NULL,
                description VARCHAR(255),
                created_at DATETIME,
                updated_at DATETIME,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE org_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                joined_at DATETIME
            );
            CREATE TABLE org_permission_sets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL,
                permission_set_id INTEGER NOT NULL,
                UNIQUE (org_id, permission_set_id)
            );
            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_category VARCHAR(20),
                log_level VARCHAR(20),
                object_type VARCHAR(64) NOT NULL,
                object_id VARCHAR(64) NOT NULL,
                action VARCHAR(64) NOT NULL,
                field_name VARCHAR(64),
                old_value TEXT,
                new_value TEXT,
                user_id INTEGER,
                user_name VARCHAR(64),
                created_at DATETIME,
                reason_code VARCHAR(64),
                extra_data TEXT
            );
            CREATE TABLE employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_profile_id INTEGER,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE employments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        self.conn.executescript(OUTBOX_DDL)
        self.ds = _DS(self.conn)
        seed_party(self.conn)
        seed_person_profile(self.conn, email='legacy@example.com')
        seed_person_contact(self.conn, value='worker@example.com')
        seed_external_worker(self.conn)

    def tearDown(self):
        self.conn.close()

    def _provision(self, **kwargs):
        kwargs.setdefault('data_source', self.ds)
        kwargs.setdefault('actor', 'tester')
        return svc.provision_worker_account(**kwargs)

    def _count(self, table):
        return self.conn.execute(
            'SELECT COUNT(*) FROM %s' % table).fetchone()[0]

    def _roles(self, user_id):
        return [row['code'] for row in self.ds.query(
            'SELECT DISTINCT p.code FROM permission_sets p '
            'JOIN org_permission_sets ops ON p.id = ops.permission_set_id '
            'JOIN org_members m ON m.org_id = ops.org_id '
            'WHERE m.user_id = ? ORDER BY p.code', [user_id])]

    # ── 开通成功 ────────────────────────────────────────────────────────
    def test_provision_creates_user_and_binds_party(self):
        result = self._provision(external_worker_id=31)

        self.assertTrue(result['created'])
        self.assertFalse(result['reused'])
        user = self.ds.query('SELECT * FROM users WHERE id = ?',
                             [result['user_id']])[0]
        self.assertEqual(user['party_id'], 11)
        self.assertEqual(user['username'], 'EW-0001')
        self.assertEqual(user['email'], 'worker@example.com')
        self.assertEqual(user['status'], 'active')
        self.assertEqual(user['must_change_password'], 1)
        self.assertNotEqual(user['password_hash'], result['initial_password'])
        self.assertTrue(_verify_password(result['initial_password'],
                                         user['password_hash']))

        worker = self.ds.query('SELECT * FROM external_workers WHERE id = 31')[0]
        self.assertEqual(worker['user_id'], result['user_id'])

        # SS23：只授予 external_worker 权限集，不含员工/经理/薪酬角色
        self.assertEqual(result['role_codes'], ['external_worker'])
        self.assertEqual(self._roles(result['user_id']), ['external_worker'])
        self.assertFalse(
            set(self._roles(result['user_id'])) & svc.FORBIDDEN_ROLE_CODES)

        # R3：外部劳动力域不得写 employee / employment
        self.assertEqual(self._count('employees'), 0)
        self.assertEqual(self._count('employments'), 0)

        # 事件 + 审计
        events = self.ds.query('SELECT * FROM event_outbox')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['event_name'],
                         'external_worker.account_provisioned')
        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action = 'PROVISION_WORKER_ACCOUNT'")
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['object_id'], '31')

    def test_provision_is_idempotent(self):
        first = self._provision(external_worker_id=31)
        second = self._provision(external_worker_id=31)

        self.assertTrue(first['created'])
        self.assertFalse(second['created'])
        self.assertTrue(second['reused'])
        self.assertEqual(first['user_id'], second['user_id'])
        self.assertEqual(self._count('users'), 1)
        self.assertEqual(len(self.ds.query('SELECT * FROM event_outbox')), 1)

    def test_unknown_worker_category_falls_back(self):
        set_worker_category(self.conn, worker_category='gig')
        result = self._provision(external_worker_id=31)
        self.assertEqual(result['role_codes'], ['external_worker'])

    def test_email_reads_person_contact_not_legacy_profile(self):
        # 旧列 person_profiles.email 已停读：即使保留 legacy@example.com，
        # 也以 person_contacts 主邮箱为准（D-SS-2）。
        result = self._provision(external_worker_id=31)
        user = self.ds.query('SELECT * FROM users WHERE id = ?',
                             [result['user_id']])[0]
        self.assertEqual(user['email'], 'worker@example.com')

    # ── 守卫 ────────────────────────────────────────────────────────────
    def test_worker_not_found(self):
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._provision(external_worker_id=999)
        self.assertEqual(ctx.exception.code, 'WORKER_ACCOUNT_WORKER_NOT_FOUND')
        self.assertEqual(self._count('users'), 0)

    def test_party_not_found(self):
        clear_parties(self.conn)
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code, 'WORKER_ACCOUNT_PARTY_NOT_FOUND')

    def test_non_person_party_rejected(self):
        set_party_type(self.conn, party_type='organization')
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code,
                         'WORKER_ACCOUNT_PARTY_NOT_PERSON')
        self.assertEqual(self._count('users'), 0)

    def test_merged_party_rejected(self):
        set_party_status(self.conn, status='inactive')
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code, 'WORKER_ACCOUNT_PARTY_INACTIVE')

    def test_username_taken(self):
        seed_user(self.conn, username='EW-0001')
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code, 'WORKER_ACCOUNT_USERNAME_TAKEN')
        self.assertEqual(self._count('users'), 1)

    def test_email_required(self):
        # 清空唯一真源 person_contacts；旧列 person_profiles.email 仍在也不接受
        clear_person_contacts(self.conn)
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code, 'WORKER_ACCOUNT_EMAIL_REQUIRED')
        self.assertEqual(self._count('users'), 0)

    def test_forbidden_role_mapping_rejected(self):
        with mock.patch.dict(svc.WORKER_TYPE_ROLE_SETS,
                             {'contractor': ('external_worker', 'payroll')}):
            with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
                self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code, 'WORKER_ACCOUNT_ROLE_NOT_ALLOWED')
        self.assertEqual(self._count('users'), 0)
        self.assertEqual(self._count('permission_sets'), 0)

    # ── 失败回滚 ────────────────────────────────────────────────────────
    def test_role_assignment_failure_rolls_back_user(self):
        with mock.patch.object(PermissionService, 'assign_permission_set',
                               return_value=False):
            with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
                self._provision(external_worker_id=31)
        self.assertEqual(ctx.exception.code,
                         'WORKER_ACCOUNT_ROLE_ASSIGN_FAILED')
        self.assertEqual(self._count('users'), 0)
        worker = self.ds.query('SELECT * FROM external_workers WHERE id = 31')[0]
        self.assertIsNone(worker['user_id'])

    def test_existing_permission_set_is_reused(self):
        seed_permission_set(self.conn, permission_set_id=81,
                            code='external_worker')
        result = self._provision(external_worker_id=31)
        self.assertEqual(result['permission_set_ids'], [81])
        self.assertEqual(self._count('permission_sets'), 1)

    # ── 离场（OffboardExternalWorker） ──────────────────────────────────
    def _offboard(self, **kwargs):
        kwargs.setdefault('data_source', self.ds)
        kwargs.setdefault('actor', 'tester')
        return svc.offboard_worker_account(**kwargs)

    def test_offboard_requires_assets_returned(self):
        seed_worker_asset(self.conn)
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._offboard(external_worker_id=31)
        self.assertEqual(ctx.exception.code,
                         'WORKER_OFFBOARD_ASSETS_OUTSTANDING')
        worker = self.ds.query('SELECT * FROM external_workers WHERE id = 31')[0]
        self.assertEqual(worker['status'], 'active')
        self.assertEqual(self._count('audit_logs'), 0)

    def test_offboard_allows_returned_asset(self):
        seed_worker_asset(self.conn, status='returned',
                          returned_at='2026-01-05')
        result = self._offboard(external_worker_id=31)
        self.assertTrue(result['offboarded'])

    def test_offboard_requires_access_revoked(self):
        seed_security_access(self.conn)
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._offboard(external_worker_id=31)
        self.assertEqual(ctx.exception.code,
                         'WORKER_OFFBOARD_ACCESS_NOT_REVOKED')

    def test_offboard_requires_timesheet_settled(self):
        seed_work_order(self.conn)
        seed_timesheet(self.conn)
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._offboard(external_worker_id=31)
        self.assertEqual(ctx.exception.code,
                         'WORKER_OFFBOARD_TIMESHEET_UNSETTLED')

        # approved 即视为已封账，允许离场
        set_timesheet_status(self.conn, status='approved')
        result = self._offboard(external_worker_id=31)
        self.assertTrue(result['offboarded'])

    def test_offboard_suspends_user_and_keeps_person(self):
        provisioned = self._provision(external_worker_id=31)
        user_id = provisioned['user_id']

        result = self._offboard(external_worker_id=31)

        self.assertTrue(result['offboarded'])
        self.assertFalse(result['reused'])
        self.assertTrue(result['user_suspended'])
        self.assertEqual(result['previous_status'], 'active')
        self.assertEqual(result['status'], 'inactive')

        user = self.ds.query('SELECT * FROM users WHERE id = ?', [user_id])[0]
        self.assertEqual(user['status'], 'inactive')
        self.assertEqual(user['party_id'], 11)

        worker = self.ds.query('SELECT * FROM external_workers WHERE id = 31')[0]
        self.assertEqual(worker['status'], 'inactive')
        self.assertEqual(worker['user_id'], user_id)
        self.assertEqual(worker['person_id'], 11)
        self.assertIsNotNone(worker['end_date'])

        # SS23：离场保留 person 与历史角色，不删除账号
        self.assertEqual(self._count('users'), 1)
        self.assertEqual(self._count('parties'), 1)
        self.assertEqual(self._roles(user_id), ['external_worker'])

        # R3：外部劳动力域不得写 employee / employment
        self.assertEqual(self._count('employees'), 0)
        self.assertEqual(self._count('employments'), 0)

        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action = 'OFFBOARD_WORKER_ACCOUNT'")
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['old_value'], 'active')
        self.assertEqual(audit[0]['new_value'], 'inactive')

        events = [row['event_name'] for row in self.ds.query(
            'SELECT event_name FROM event_outbox ORDER BY id')]
        self.assertIn('external_worker.offboarded', events)
        self.assertIn('external_worker.account_suspended', events)

    def test_offboard_without_user_only_emits_offboarded(self):
        result = self._offboard(external_worker_id=31)
        self.assertTrue(result['offboarded'])
        self.assertFalse(result['user_suspended'])
        self.assertEqual(result['event_names'], ['external_worker.offboarded'])
        events = [row['event_name'] for row in self.ds.query(
            'SELECT event_name FROM event_outbox')]
        self.assertEqual(events, ['external_worker.offboarded'])

    def test_offboard_is_idempotent(self):
        first = self._offboard(external_worker_id=31)
        second = self._offboard(external_worker_id=31)

        self.assertTrue(first['offboarded'])
        self.assertFalse(second['offboarded'])
        self.assertTrue(second['reused'])
        self.assertEqual(self._count('audit_logs'), 1)
        self.assertEqual(len(self.ds.query('SELECT * FROM event_outbox')), 1)

    def test_offboard_by_person_id(self):
        result = self._offboard(person_id=11)
        self.assertTrue(result['offboarded'])
        self.assertEqual(result['external_worker_id'], 31)

    def test_offboard_worker_not_found(self):
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._offboard(external_worker_id=999)
        self.assertEqual(ctx.exception.code, 'WORKER_OFFBOARD_WORKER_NOT_FOUND')

    def test_offboard_argument_missing(self):
        with self.assertRaises(svc.ExternalWorkerAccountError) as ctx:
            self._offboard()
        self.assertEqual(ctx.exception.code, 'WORKER_OFFBOARD_ARGUMENT_MISSING')


if __name__ == '__main__':
    unittest.main()