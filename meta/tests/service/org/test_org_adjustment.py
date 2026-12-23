# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 组织调整服务测试用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P3 组织调整单 / 生效版本 / 版本化写守卫测试。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §4
唯一入口: python d:/filework/test.py --root <worktree> --file meta/tests/service/org/test_org_adjustment.py
"""
import json
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

from meta.core.domain_error import DomainError
from meta.migrations import v662__org_domain_adjustment as v627
from meta.services.org_adjustment_interceptor import (
    OrgAdjustmentWriteGuardInterceptor,
    OrgVersionedWriteForbidden,
)
from meta.services.org_adjustment_service import OrgAdjustmentService

ORG_ADJUSTMENT_STATE_INVALID = 'ORG_ADJUSTMENT_STATE_INVALID'
ORG_ADJUSTMENT_ITEM_INVALID = 'ORG_ADJUSTMENT_ITEM_INVALID'
ORG_ADJUSTMENT_NOT_EFFECTIVE = 'ORG_ADJUSTMENT_NOT_EFFECTIVE'
ORG_ADJUSTMENT_APPLY_FAILED = 'ORG_ADJUSTMENT_APPLY_FAILED'
ORG_VERSION_NOT_FOUND = 'ORG_VERSION_NOT_FOUND'

FIXTURE_DDL = (
    '''CREATE TABLE orgs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        code TEXT, name TEXT, org_kind TEXT, org_subtype TEXT, org_type TEXT,
        parent_id INTEGER, status TEXT DEFAULT 'active', manager_id INTEGER,
        description TEXT, created_at DATETIME, updated_at DATETIME,
        UNIQUE (tenant_id, code)
    )''',
    '''CREATE TABLE org_unit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        code TEXT, name TEXT, org_type TEXT, parent_id INTEGER,
        legal_entity_id INTEGER, manager_employee_id INTEGER,
        security_org_id INTEGER, status TEXT DEFAULT 'active',
        created_at DATETIME, UNIQUE (tenant_id, code)
    )''',
    'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT UNIQUE, name TEXT)',
)


def _seed_rows(conn):
    conn.execute(
        "INSERT INTO orgs (id, tenant_id, code, name, org_kind, org_subtype, "
        "org_type, parent_id, status, manager_id) VALUES "
        "(1, 1, 'HQ', '总部', 'legal_entity', 'company', 'company', NULL, "
        "'active', 100)")
    conn.execute(
        "INSERT INTO orgs (id, tenant_id, code, name, org_kind, org_subtype, "
        "org_type, parent_id, status, manager_id) VALUES "
        "(2, 1, 'DIV-A', '事业部A', 'operating_unit', 'division', 'division', "
        "1, 'active', 101)")
    conn.execute(
        "INSERT INTO orgs (id, tenant_id, code, name, org_kind, org_subtype, "
        "org_type, parent_id, status, manager_id) VALUES "
        "(3, 1, 'DEPT-1', '部门1', 'operating_unit', 'department', 'department', "
        "2, 'active', NULL)")
    conn.execute(
        "INSERT INTO orgs (id, tenant_id, code, name, org_kind, org_subtype, "
        "org_type, parent_id, status, manager_id) VALUES "
        "(4, 1, 'DUP', '已存在编码', 'operating_unit', 'department', 'department', "
        "2, 'active', NULL)")
    conn.execute(
        "INSERT INTO org_unit (id, tenant_id, code, name, org_type, parent_id, "
        "legal_entity_id, manager_employee_id, status) VALUES "
        "(1, 1, 'OU-1', '人事一部', 'department', NULL, 1, 200, 'active')")
    conn.execute(
        "INSERT INTO org_unit (id, tenant_id, code, name, org_type, parent_id, "
        "legal_entity_id, manager_employee_id, status) VALUES "
        "(2, 1, 'OU-2', '人事二部', 'department', 1, 1, NULL, 'active')")


class OrgAdjustmentTestBase(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        for ddl in FIXTURE_DDL:
            self.conn.execute(ddl)
        _seed_rows(self.conn)
        v627.migrate_conn(self.conn)
        self.conn.commit()
        self.svc = OrgAdjustmentService(self.conn)

    def tearDown(self):
        self.conn.close()

    def _draft(self, effective_date='2026-12-19', scope='org', **kwargs):
        return self.svc.create_draft(
            kwargs.pop('title', '组织调整'), effective_date,
            scope_entities=scope, **kwargs)

    def _draft_approved(self, items, effective_date='2026-12-19', scope='org'):
        adj = self._draft(effective_date=effective_date, scope=scope)
        for spec in items:
            self.svc.add_item(
                adj['id'], spec['item_type'], spec.get('target_entity', scope),
                target_id=spec.get('target_id'), payload=spec.get('payload'))
        self.svc.submit(adj['id'], actor=7)
        self.svc.approve(adj['id'], actor=8)
        return self.svc.get_adjustment(adj['id'])

    def _assert_domain_error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DomainError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code,
                         '期望 %s，实际 %s: %s' % (
                             code, ctx.exception.code, ctx.exception))
        return ctx.exception


class OrgAdjustmentMigrationTest(OrgAdjustmentTestBase):
    def test_migration_creates_tables_versions_and_permissions(self):
        tables = {row[0] for row in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('org_adjustments', 'org_adjustment_items',
                      'org_entity_versions'):
            self.assertIn(table, tables)
        org_versions = self.conn.execute(
            "SELECT org_id, version_no, effective_from, effective_to "
            "FROM org_entity_versions WHERE org_entity='org' ORDER BY org_id"
        ).fetchall()
        self.assertEqual([(r[0], r[1]) for r in org_versions],
                         [(1, 1), (2, 1), (3, 1), (4, 1)])
        self.assertTrue(all(r[2] == '1970-01-01' and r[3] is None
                            for r in org_versions))
        unit_versions = self.conn.execute(
            "SELECT org_id, version_no, org_kind, org_subtype "
            "FROM org_entity_versions WHERE org_entity='org_unit' ORDER BY org_id"
        ).fetchall()
        self.assertEqual([(r[0], r[1], r[2], r[3]) for r in unit_versions],
                         [(1, 1, 'hcm_org', 'department'),
                          (2, 1, 'hcm_org', 'department')])
        perms = {row[0] for row in self.conn.execute(
            'SELECT code FROM permissions')}
        self.assertTrue({'org_adjustment:submit', 'org_adjustment:approve',
                         'org_adjustment:publish', 'org_adjustment:cancel'}
                        <= perms)
        self.assertTrue(v627.verify_conn(self.conn))

    def test_migration_idempotent_and_rollback_preserves_current_tables(self):
        v627.migrate_conn(self.conn)
        count = self.conn.execute(
            'SELECT COUNT(*) FROM org_entity_versions').fetchone()[0]
        self.assertEqual(count, 6)
        self.assertTrue(v627.verify_conn(self.conn))
        self.assertTrue(v627.rollback_conn(self.conn))
        tables = {row[0] for row in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('org_adjustments', 'org_adjustment_items',
                      'org_entity_versions'):
            self.assertNotIn(table, tables)
        self.assertEqual(self.conn.execute(
            'SELECT COUNT(*) FROM orgs').fetchone()[0], 4)
        self.assertEqual(self.conn.execute(
            'SELECT COUNT(*) FROM org_unit').fetchone()[0], 2)
        self.assertFalse(v627.verify_conn(self.conn))


class OrgAdjustmentLifecycleTest(OrgAdjustmentTestBase):
    def test_submit_requires_items_and_valid_items(self):
        adj = self._draft()
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.submit, adj['id'])
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.approve, adj['id'])
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.publish, adj['id'])

    def test_full_lifecycle_and_state_guards(self):
        adj = self._draft(effective_date='2026-12-19')
        self.assertEqual(adj['status'], 'draft')
        self.assertTrue(adj['adjustment_no'].startswith('OA-20261219-'))
        item = self.svc.add_item(
            adj['id'], 'update_org', 'org', target_id=3,
            payload={'name': '部门1-改'})
        self.assertEqual(item['status'], 'pending')
        submitted = self.svc.submit(adj['id'], actor=11)
        self.assertEqual(submitted['status'], 'submitted')
        self.assertEqual(submitted['submitted_by'], 11)
        self.assertTrue(submitted['submitted_at'])
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.add_item,
            adj['id'], 'update_org', 'org', target_id=3, payload={'name': 'x'})
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.submit, adj['id'])
        approved = self.svc.approve(adj['id'], actor=12)
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['approved_by'], 12)
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.approve, adj['id'])
        published = self.svc.publish(adj['id'], actor=13, as_of='2026-12-19')
        self.assertEqual(published['status'], 'published')
        self.assertEqual(published['published_by'], 13)
        self.assertEqual(self.conn.execute(
            "SELECT name FROM orgs WHERE id=3").fetchone()[0], '部门1-改')
        applied_item = self.svc.list_items(adj['id'])[0]
        self.assertEqual(applied_item['status'], 'applied')
        self.assertTrue(applied_item['before_json'])
        self.assertTrue(applied_item['applied_at'])
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.cancel, adj['id'])

    def test_cancel_and_locked_after_cancel(self):
        adj = self._draft()
        self.svc.add_item(
            adj['id'], 'deactivate_org', 'org', target_id=3, payload={})
        cancelled = self.svc.cancel(adj['id'], actor=9, reason='不需要')
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertIn('取消原因: 不需要', cancelled['reason'])
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.submit, adj['id'])
        self._assert_domain_error(
            ORG_ADJUSTMENT_STATE_INVALID, self.svc.add_item,
            adj['id'], 'deactivate_org', 'org', target_id=3, payload={})

    def test_read_only_switch_blocks_writes(self):
        with mock.patch.dict(os.environ, {'ORG_ADJUSTMENT_READ_ONLY': '1'}):
            self._assert_domain_error(
                ORG_ADJUSTMENT_STATE_INVALID, self._draft)


class OrgAdjustmentValidationTest(OrgAdjustmentTestBase):
    def test_reject_duplicate_and_mutually_exclusive_items(self):
        adj = self._draft()
        self.svc.add_item(
            adj['id'], 'deactivate_org', 'org', target_id=3, payload={})
        self.svc.add_item(
            adj['id'], 'activate_org', 'org', target_id=3, payload={})
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.submit, adj['id'])
        adj2 = self._draft()
        self.svc.add_item(
            adj2['id'], 'change_manager', 'org', target_id=3,
            payload={'manager_ref': 5})
        self.svc.add_item(
            adj2['id'], 'change_manager', 'org', target_id=3,
            payload={'manager_ref': 6})
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.submit, adj2['id'])

    def test_scope_rejects_mismatched_entity(self):
        adj = self._draft(scope='org')
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.add_item,
            adj['id'], 'update_org', 'org_unit', target_id=1,
            payload={'name': 'x'})

    def test_invalid_payload_rejected(self):
        adj = self._draft()
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.add_item,
            adj['id'], 'update_org', 'org', target_id=3, payload={'foo': 'bar'})
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.add_item,
            adj['id'], 'change_manager', 'org', target_id=3,
            payload={'manager_ref': '张三'})
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.add_item,
            adj['id'], 'move_parent', 'org', target_id=3, payload={})
        self._assert_domain_error(
            'ORG_SUBTYPE_INVALID', self.svc.add_item,
            adj['id'], 'change_subtype', 'org', target_id=3,
            payload={'org_kind': 'operating_unit', 'org_subtype': 'warehouse'})

    def test_move_parent_cycle_and_self_detected(self):
        adj = self._draft()
        self.svc.add_item(
            adj['id'], 'move_parent', 'org', target_id=2,
            payload={'parent_id': 3})  # 事业部A 移到子部门下 → 成环
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.submit, adj['id'])
        adj2 = self._draft()
        self.svc.add_item(
            adj2['id'], 'move_parent', 'org', target_id=3,
            payload={'parent_id': 3})
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.submit, adj2['id'])

    def test_create_then_reference_with_parent_code(self):
        adj = self._draft(effective_date='2026-12-19', scope='org')
        self.svc.add_item(
            adj['id'], 'create_org', 'org', payload={
                'code': 'NEW-DIV', 'name': '新事业部',
                'org_kind': 'operating_unit', 'org_subtype': 'division',
                'parent_id': 1})
        self.svc.add_item(
            adj['id'], 'create_org', 'org', payload={
                'code': 'NEW-DEPT', 'name': '新部门',
                'org_kind': 'operating_unit', 'org_subtype': 'department',
                'parent_code': 'NEW-DIV'})
        self.svc.add_item(
            adj['id'], 'create_org', 'org', payload={
                'code': 'BAD-DEPT', 'name': '错误引用',
                'org_kind': 'operating_unit', 'org_subtype': 'department',
                'parent_code': 'NOT-CREATED'})
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.submit, adj['id'])
        # 去掉错误引用后可提交并生效
        items = self.svc.list_items(adj['id'])
        self.svc.delete_item(adj['id'], items[-1]['id'])
        self.svc.submit(adj['id'])
        self.svc.approve(adj['id'])
        self.svc.publish(adj['id'], as_of='2026-12-19')
        new_div = self.conn.execute(
            "SELECT id, parent_id, org_type FROM orgs WHERE code='NEW-DIV'").fetchone()
        new_dept = self.conn.execute(
            "SELECT id, parent_id, org_type FROM orgs WHERE code='NEW-DEPT'").fetchone()
        self.assertIsNotNone(new_div)
        self.assertIsNotNone(new_dept)
        self.assertEqual(new_div[1], 1)
        self.assertEqual(new_dept[1], new_div[0])
        self.assertEqual(new_dept[2], 'department')
        versions = self.conn.execute(
            'SELECT version_no, adjustment_id, code FROM org_entity_versions '
            "WHERE org_entity='org' AND org_id = ?", [new_dept[0]]).fetchone()
        self.assertEqual(versions[0], 1)
        self.assertEqual(versions[1], adj['id'])
        self.assertEqual(versions[2], 'NEW-DEPT')

    def test_legal_entity_reference_consistency_for_org_unit(self):
        adj = self._draft(scope='org_unit')
        self._assert_domain_error(
            ORG_ADJUSTMENT_ITEM_INVALID, self.svc.add_item,
            adj['id'], 'create_org', 'org_unit', payload={
                'code': 'OU-X', 'name': 'X', 'org_type': 'department',
                'legal_entity_id': 2})  # 2 不是 legal_entity


class OrgAdjustmentApplyTest(OrgAdjustmentTestBase):
    def test_not_effective_blocks_publish(self):
        adj = self._draft_approved(
            [{'item_type': 'update_org', 'target_id': 3,
              'payload': {'name': '未来改名'}}],
            effective_date='2099-01-01')
        self._assert_domain_error(
            ORG_ADJUSTMENT_NOT_EFFECTIVE, self.svc.publish,
            adj['id'], as_of='2026-12-19')
        summary = self.svc.apply_due_adjustments(as_of='2026-12-19')
        self.assertEqual(summary['due_count'], 0)
        self.assertEqual(summary['applied'], [])
        self.assertEqual(self.svc.get_adjustment(adj['id'])['status'], 'approved')

    def test_apply_due_job_writes_versions_half_open_and_idempotent(self):
        adj = self._draft_approved(
            [{'item_type': 'update_org', 'target_id': 2,
              'payload': {'name': '事业部A-新', 'manager_ref': 102}}],
            effective_date='2026-12-19')
        summary = self.svc.apply_due_adjustments(as_of='2026-12-19', actor=21)
        self.assertEqual(summary['due_count'], 1)
        self.assertEqual(summary['applied'], [adj['id']])
        self.assertEqual(summary['failed'], [])
        published = self.svc.get_adjustment(adj['id'])
        self.assertEqual(published['status'], 'published')
        self.assertEqual(published['retry_count'], 0)
        row = self.conn.execute(
            'SELECT name, manager_id FROM orgs WHERE id=2').fetchone()
        self.assertEqual(row, ('事业部A-新', 102))
        versions = self.svc.list_versions('org', 2)
        self.assertEqual([v['version_no'] for v in versions], [1, 2])
        self.assertEqual(versions[0]['effective_to'], '2026-12-19')
        self.assertEqual(versions[1]['effective_from'], '2026-12-19')
        self.assertIsNone(versions[1]['effective_to'])
        self.assertEqual(versions[1]['name'], '事业部A-新')
        self.assertEqual(versions[1]['manager_ref'], 102)
        self.assertEqual(versions[1]['adjustment_id'], adj['id'])
        # as_of 半开区间读取
        self.assertEqual(
            self.svc.get_version_as_of('org', 2, '2026-12-18')['name'], '事业部A')
        self.assertEqual(
            self.svc.get_version_as_of('org', 2, '2026-12-19')['name'], '事业部A-新')
        # 幂等：再次运行不重复应用、不重复写版本
        again = self.svc.apply_due_adjustments(as_of='2026-12-20')
        self.assertEqual(again['due_count'], 0)
        self.assertEqual(again['applied'], [])
        self.assertEqual(len(self.svc.list_versions('org', 2)), 2)
        self.assertEqual(v627.verify_conn(self.conn), True)

    def test_as_of_unknown_org_raises_version_not_found(self):
        self._assert_domain_error(
            ORG_VERSION_NOT_FOUND, self.svc.get_version_as_of,
            'org', 999, '2026-12-19')

    def test_failed_item_rolls_back_whole_adjustment_and_retry_succeeds(self):
        adj = self._draft_approved([
            {'item_type': 'update_org', 'target_id': 3,
             'payload': {'name': '回滚验证名'}},
            {'item_type': 'create_org', 'payload': {
                'code': 'DUP', 'name': '重复编码',
                'org_kind': 'operating_unit', 'org_subtype': 'department',
                'parent_id': 2}},
        ], effective_date='2026-12-19')
        before_versions = self.conn.execute(
            "SELECT COUNT(*) FROM org_entity_versions WHERE org_entity='org'"
        ).fetchone()[0]
        self._assert_domain_error(
            ORG_ADJUSTMENT_APPLY_FAILED, self.svc.publish,
            adj['id'], as_of='2026-12-19')
        # 整单回滚：第一条明细不落库
        self.assertEqual(self.conn.execute(
            'SELECT name FROM orgs WHERE id=3').fetchone()[0], '部门1')
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM org_entity_versions WHERE org_entity='org'"
        ).fetchone()[0], before_versions)
        failed = self.svc.get_adjustment(adj['id'])
        self.assertEqual(failed['status'], 'approved')
        self.assertEqual(failed['retry_count'], 1)
        self.assertTrue(failed['last_error'])
        self.assertTrue(failed['last_attempt_at'])
        items = self.svc.list_items(adj['id'])
        self.assertEqual([i['status'] for i in items], ['pending', 'failed'])
        self.assertTrue(items[1]['error_message'])
        # 修正失败明细后重试成功
        fixed_payload = dict(json.loads(items[1]['payload_json']))
        fixed_payload['code'] = 'DUP-FIXED'
        self.conn.execute(
            'UPDATE org_adjustment_items SET payload_json = ? WHERE id = ?',
            [json.dumps(fixed_payload), items[1]['id']])
        self.conn.commit()
        summary = self.svc.apply_due_adjustments(as_of='2026-12-19')
        self.assertEqual(summary['applied'], [adj['id']])
        self.assertEqual(self.svc.get_adjustment(adj['id'])['status'], 'published')
        self.assertEqual(self.conn.execute(
            'SELECT name FROM orgs WHERE id=3').fetchone()[0], '回滚验证名')
        self.assertIsNotNone(self.conn.execute(
            "SELECT id FROM orgs WHERE code='DUP-FIXED'").fetchone())
        self.assertEqual(
            [i['status'] for i in self.svc.list_items(adj['id'])],
            ['applied', 'applied'])

    def test_org_unit_adjustment_updates_projection_and_version(self):
        adj = self._draft_approved([
            {'item_type': 'update_org', 'target_entity': 'org_unit',
             'target_id': 1, 'payload': {'name': '人事一部-改'}},
            {'item_type': 'change_manager', 'target_entity': 'org_unit',
             'target_id': 1, 'payload': {'manager_ref': 201}},
        ], effective_date='2026-12-19', scope='org_unit')
        self.svc.publish(adj['id'], as_of='2026-12-19')
        row = self.conn.execute(
            'SELECT name, manager_employee_id FROM org_unit WHERE id=1').fetchone()
        self.assertEqual(row, ('人事一部-改', 201))
        versions = self.svc.list_versions('org_unit', 1)
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[1]['org_kind'], 'hcm_org')
        self.assertEqual(versions[1]['org_subtype'], 'department')
        self.assertEqual(versions[1]['manager_ref'], 201)

    def test_compensation_creates_new_draft_and_restores_as_of(self):
        source = self._draft_approved(
            [{'item_type': 'update_org', 'target_id': 2,
              'payload': {'name': '事业部A-调整'}}],
            effective_date='2026-12-10')
        self.svc.publish(source['id'], as_of='2026-12-10')
        self.assertEqual(self.conn.execute(
            'SELECT name FROM orgs WHERE id=2').fetchone()[0], '事业部A-调整')
        comp = self.svc.create_compensation(
            source['id'], effective_date='2026-12-20')
        self.assertEqual(comp['status'], 'draft')
        self.assertEqual(comp['compensates_adjustment_id'], source['id'])
        comp_items = self.svc.list_items(comp['id'])
        self.assertEqual(len(comp_items), 1)
        self.assertEqual(comp_items[0]['item_type'], 'update_org')
        self.assertEqual(json.loads(comp_items[0]['payload_json']),
                         {'name': '事业部A'})
        self.svc.submit(comp['id'])
        self.svc.approve(comp['id'])
        self.svc.publish(comp['id'], as_of='2026-12-20')
        self.assertEqual(self.conn.execute(
            'SELECT name FROM orgs WHERE id=2').fetchone()[0], '事业部A')
        self.assertEqual(
            self.svc.get_version_as_of('org', 2, '2026-12-09')['name'], '事业部A')
        self.assertEqual(
            self.svc.get_version_as_of('org', 2, '2026-12-15')['name'], '事业部A-调整')
        self.assertEqual(
            self.svc.get_version_as_of('org', 2, '2026-12-20')['name'], '事业部A')
        self.assertTrue(v627.verify_conn(self.conn))

    def test_reconciliation_report_exposes_direct_write_deviation(self):
        report = self.svc.reconciliation_report()
        self.assertTrue(report['ok'])
        self.conn.execute("UPDATE orgs SET name='直改偏差' WHERE id=3")
        report = self.svc.reconciliation_report()
        self.assertFalse(report['ok'])
        self.assertTrue(any(d['org_id'] == 3 and d['field'] == 'name'
                            for d in report['differences']))


class OrgAdjustmentWizardCreateTest(OrgAdjustmentTestBase):
    def test_create_draft_with_items_saves_header_and_items(self):
        result = self.svc.create_draft_with_items(
            '向导创建调整', '2026-12-20', scope_entities='org',
            reason='组织改名', items=[{
                'item_type': 'update_org', 'target_entity': 'org',
                'target_id': 3, 'payload': {'name': '部门1-新'},
            }], actor=7)
        self.assertEqual(result['adjustment']['status'], 'draft')
        self.assertEqual(result['adjustment']['title'], '向导创建调整')
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['item_type'], 'update_org')
        self.assertEqual(result['items'][0]['target_id'], 3)

    def test_create_draft_with_items_rejects_bad_item(self):
        with self.assertRaises(DomainError) as raised:
            self.svc.create_draft_with_items(
                '坏明细', '2026-12-20', items=[{
                    'item_type': 'update_org', 'target_entity': 'org',
                    'target_id': None, 'payload': {'name': 'x'},
                }])
        self.assertEqual(raised.exception.code, ORG_ADJUSTMENT_ITEM_INVALID)

    def test_create_draft_with_items_rejects_non_list_items(self):
        with self.assertRaises(DomainError) as raised:
            self.svc.create_draft_with_items(
                '非数组', '2026-12-20', items={'a': 1})
        self.assertEqual(raised.exception.code, ORG_ADJUSTMENT_ITEM_INVALID)


class OrgAdjustmentWriteGuardTest(unittest.TestCase):
    def setUp(self):
        self.guard = OrgAdjustmentWriteGuardInterceptor()

    def _ctx(self, object_id='org', action='crud_update', params=None,
             old_data=None):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id=object_id),
            action=action, params=params or {}, old_data=old_data or {})

    def test_enforced_blocks_versioned_field_direct_write(self):
        ctx = self._ctx(params={'name': '新名'}, old_data={'name': '旧名'})
        with mock.patch.dict(os.environ, {'ORG_ADJUSTMENT_ENFORCED': '1'}):
            self.assertTrue(self.guard.should_execute(ctx))
            with self.assertRaises(OrgVersionedWriteForbidden) as raised:
                self.guard.before_action(ctx)
            self.assertEqual(raised.exception.code, 'ORG_VERSIONED_WRITE_FORBIDDEN')

    def test_enforced_allows_non_versioned_field_and_unchanged_value(self):
        with mock.patch.dict(os.environ, {'ORG_ADJUSTMENT_ENFORCED': '1'}):
            self.guard.before_action(
                self._ctx(params={'description': 'x'}, old_data={}))
            self.guard.before_action(
                self._ctx(params={'name': '旧名'}, old_data={'name': '旧名'}))

    def test_enforced_blocks_all_creates_with_versioned_fields(self):
        ctx = self._ctx(action='crud_create', params={'code': 'X', 'name': 'Y'})
        with mock.patch.dict(os.environ, {'ORG_ADJUSTMENT_ENFORCED': '1'}):
            with self.assertRaises(OrgVersionedWriteForbidden):
                self.guard.before_action(ctx)

    def test_org_unit_alias_fields_blocked_when_enforced(self):
        ctx = self._ctx(object_id='org_unit', params={'org_type': 'team'},
                        old_data={'org_type': 'department'})
        with mock.patch.dict(os.environ, {'ORG_ADJUSTMENT_ENFORCED': '1'}):
            with self.assertRaises(OrgVersionedWriteForbidden):
                self.guard.before_action(ctx)

    def test_not_enforced_allows_with_warning_only(self):
        ctx = self._ctx(params={'name': '新名'}, old_data={'name': '旧名'})
        with mock.patch.dict(os.environ, {'ORG_ADJUSTMENT_ENFORCED': '0'}):
            self.guard.before_action(ctx)  # 不抛异常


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
