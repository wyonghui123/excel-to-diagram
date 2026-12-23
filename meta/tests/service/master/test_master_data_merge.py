# -*- coding: utf-8 -*-
"""MDM-P1 FR-7 整单合并 / 拆分测试。

覆盖：
- 预览零写入；
- 合并：被合并方物理 inactive / 语义 retired、uid_alias 反查、历史单据零改写；
- 自身合并 / 非 active / 已别名 / 目标为别名 → 拒绝；
- 别名冲突不覆盖；一层解析（A→B→C 无效）；
- 审批 approve 生效、reject 零业务写入；
- 拆分恢复 active、别名 retired。

种子 DML 集中在 ``meta/tests/factories/master_data_merge_fixture.py``。
"""

import unittest
from types import SimpleNamespace

from meta.core import collab_identity as ci
from meta.core.master_data_merge import (
    MergeError,
    execute_merge,
    execute_unmerge,
    preview_merge,
    record_rejection,
    validate_merge,
)
from meta.services.master_data_merge_actions import (
    master_data_merge_approve_handler,
    master_data_merge_reject_handler,
)
from meta.tests.factories.master_data_merge_fixture import (
    clear_party_tenant,
    delete_party_relation,
    ensure_audit_logs_tenant_column,
    move_all_tenants,
    seed_account_for_relation,
    seed_extra_party,
    seed_parties,
    seed_party_references,
    seed_person_references,
    seed_sales_order,
    seed_target_identification,
    seed_target_person_profile,
    set_party_status,
)
from meta.tests.shared.db_schema import create_audit_logs
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path
import pytest

def _party_profile():
    """party.yaml 的 master_data_profile（含 merge 声明，B1-0b）。"""
    import yaml
    path = Path(__file__).resolve().parents[3] / 'schemas' / 'party.yaml'
    with open(path, encoding='utf-8') as fh:
        data = yaml.safe_load(fh) or {}
    return dict(data.get('master_data_profile') or {})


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


class MasterDataMergeTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        self.conn.executescript(
            """
            CREATE TABLE parties (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid VARCHAR(40),
                name VARCHAR(200),
                party_type VARCHAR(20),
                merged_into_party_id INTEGER,
                status VARCHAR(20) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive')),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE collab_identity_alias (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alias_type VARCHAR(20) NOT NULL,
                scope VARCHAR(64) NOT NULL DEFAULT 'local',
                alias_value VARCHAR(200) NOT NULL,
                alias_normalized VARCHAR(200) NOT NULL,
                uid VARCHAR(40),
                object_type VARCHAR(64),
                status VARCHAR(20) NOT NULL DEFAULT 'active',
                reason VARCHAR(200),
                created_at DATETIME NOT NULL,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE sales_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                party_id INTEGER,
                amount REAL
            );
            CREATE TABLE party_relations (
                id INTEGER PRIMARY KEY,
                party_id INTEGER NOT NULL,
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
            CREATE TABLE party_addresses (
                id INTEGER PRIMARY KEY,
                party_id INTEGER NOT NULL,
                address_id INTEGER,
                role VARCHAR(20),
                is_default INTEGER DEFAULT 0,
                status VARCHAR(20) DEFAULT 'active',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE party_tax_registrations (
                id INTEGER PRIMARY KEY,
                party_id INTEGER NOT NULL,
                country_id VARCHAR(10),
                tax_type VARCHAR(20),
                registration_number VARCHAR(50),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_profiles (
                id INTEGER PRIMARY KEY,
                party_id INTEGER NOT NULL UNIQUE,
                email VARCHAR(200),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_contacts (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                contact_type VARCHAR(20),
                value VARCHAR(200),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_identifications (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                id_type VARCHAR(20),
                id_number_hash VARCHAR(200),
                issuing_country VARCHAR(10),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_bank_accounts (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                account_no_hash VARCHAR(200),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE person_documents (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                document_type_code VARCHAR(50),
                document_no VARCHAR(100),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE dependents (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                dependent_person_id INTEGER,
                full_name VARCHAR(200),
                birth_date TEXT,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE qualification_holdings (
                id INTEGER PRIMARY KEY,
                holder_party_id INTEGER NOT NULL,
                qualification_code VARCHAR(50),
                issue_date TEXT,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE do_not_rehires (
                id INTEGER PRIMARY KEY,
                person_id INTEGER,
                external_worker_id INTEGER,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE external_workers (
                id INTEGER PRIMARY KEY,
                person_id INTEGER NOT NULL,
                supplier_party_id INTEGER,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE employees (
                id INTEGER PRIMARY KEY,
                person_profile_id INTEGER,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        create_audit_logs(self.conn)
        self.ds = _DS(self.conn)
        self.meta = SimpleNamespace(table_name='parties', id='party',
                                    master_data_profile=_party_profile())
        seed_parties(self.conn)
        seed_sales_order(self.conn, 1)
        seed_party_references(self.conn)
        seed_person_references(self.conn)

    def tearDown(self):
        self.conn.close()

    def _row(self, uid):
        return self.ds.query(
            'SELECT * FROM parties WHERE uid = ?', [uid])[0]

    def _plan(self, source_id=1, target_id=2):
        return validate_merge('party', source_id, target_id,
                              data_source=self.ds, meta_obj=self.meta)

    def _ctx(self):
        return {'actor': 'tester', 'data_source': self.ds,
                'meta_obj': self.meta}

    # ── 预览 ────────────────────────────────────────────────────────────
    def test_preview_is_read_only(self):
        before = self.conn.execute(
            'SELECT COUNT(*) FROM parties').fetchone()[0]
        result = preview_merge('party', 1, 2, data_source=self.ds,
                               meta_obj=self.meta)
        after = self.conn.execute(
            'SELECT COUNT(*) FROM parties').fetchone()[0]
        self.assertEqual(before, after)
        self.assertEqual(result['plan']['source_uid'], 'uid-A')
        self.assertEqual(result['plan']['target_uid'], 'uid-B')
        self.assertFalse(result['references']['history_rewrite'])
        self.assertEqual(self._row('uid-A')['status'], 'active')

    # ── 合并 ────────────────────────────────────────────────────────────
    def test_merge_retires_and_writes_alias(self):
        order_before = self.ds.query('SELECT * FROM sales_orders')[0]
        result = execute_merge(self._plan(), actor='tester',
                               data_source=self.ds, meta_obj=self.meta)

        self.assertEqual(result['new_status'], 'retired')
        self.assertEqual(result['physical_status'], 'inactive')
        source = self._row('uid-A')
        self.assertEqual(source['status'], 'inactive')
        self.assertEqual(source['name'], 'A')  # 业务字段不动
        self.assertEqual(ci.resolve_uid_alias(self.ds, 'uid-A'), 'uid-B')

        alias = self.ds.query(
            "SELECT * FROM collab_identity_alias WHERE alias_type='uid_alias'")
        self.assertEqual(len(alias), 1)
        self.assertEqual(alias[0]['alias_normalized'], 'uid-a')
        self.assertEqual(alias[0]['uid'], 'uid-B')
        self.assertEqual(alias[0]['status'], 'active')

        # 历史单据零改写
        self.assertEqual(self.ds.query('SELECT * FROM sales_orders')[0],
                         order_before)
        # 审计留痕
        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action='MERGE'")
        self.assertEqual(len(audit), 1)
        self.assertEqual(str(audit[0]['object_id']), '1')

    def test_merge_rejects_self(self):
        with self.assertRaises(MergeError) as ctx:
            self._plan(1, 1)
        self.assertEqual(ctx.exception.code, 'MERGE_SELF_REFERENCE')

    def test_merge_rejects_non_active_source(self):
        set_party_status(self.conn, 3, 'inactive')
        with self.assertRaises(MergeError) as ctx:
            self._plan(3, 2)
        self.assertEqual(ctx.exception.code, 'MERGE_SOURCE_STATUS_INVALID')

    def test_merge_rejects_already_aliased_source(self):
        execute_merge(self._plan(1, 2), actor='tester',
                      data_source=self.ds, meta_obj=self.meta)
        with self.assertRaises(MergeError) as ctx:
            self._plan(1, 3)
        self.assertEqual(ctx.exception.code, 'MERGE_SOURCE_ALREADY_ALIASED')

    def test_merge_rejects_target_that_is_alias(self):
        execute_merge(self._plan(1, 2), actor='tester',
                      data_source=self.ds, meta_obj=self.meta)
        with self.assertRaises(MergeError) as ctx:
            self._plan(3, 1)
        self.assertIn(ctx.exception.code,
                      ('MERGE_TARGET_STATUS_INVALID', 'MERGE_TARGET_IS_ALIAS'))

    def test_alias_conflict_not_overwritten(self):
        ci.write_uid_alias(self.ds, alias_uid='uid-A',
                           canonical_uid='uid-B', object_type='party')
        with self.assertRaises(ci.IdentityAliasConflict):
            ci.write_uid_alias(self.ds, alias_uid='uid-A',
                               canonical_uid='uid-C', object_type='party')
        row = self.ds.query(
            "SELECT uid FROM collab_identity_alias "
            "WHERE alias_normalized='uid-a'")[0]
        self.assertEqual(row['uid'], 'uid-B')

    def test_alias_resolve_is_single_hop(self):
        ci.write_uid_alias(self.ds, alias_uid='uid-A',
                           canonical_uid='uid-B', object_type='party')
        ci.write_uid_alias(self.ds, alias_uid='uid-B',
                           canonical_uid='uid-C', object_type='party')
        self.assertIsNone(ci.resolve_uid_alias(self.ds, 'uid-A'))

    # ── 拆分 ────────────────────────────────────────────────────────────
    def test_unmerge_restores_and_retires_alias(self):
        execute_merge(self._plan(), actor='tester',
                      data_source=self.ds, meta_obj=self.meta)
        result = execute_unmerge('party', 1, 2, actor='tester',
                                 data_source=self.ds, meta_obj=self.meta)
        self.assertEqual(result['new_status'], 'active')
        self.assertEqual(self._row('uid-A')['status'], 'active')
        self.assertIsNone(ci.resolve_uid_alias(self.ds, 'uid-A'))
        alias = self.ds.query(
            "SELECT * FROM collab_identity_alias "
            "WHERE alias_normalized='uid-a'")
        self.assertEqual(alias[0]['status'], 'retired')
        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action='UNMERGE'")
        self.assertEqual(len(audit), 1)

    # ── 审批 ────────────────────────────────────────────────────────────
    def test_approve_handler_merges(self):
        out = master_data_merge_approve_handler(self._plan(), self._ctx())
        self.assertTrue(out['success'])
        self.assertEqual(out['data']['new_status'], 'retired')
        self.assertEqual(self._row('uid-A')['status'], 'inactive')

    def test_reject_handler_writes_nothing(self):
        plan = self._plan()
        parties_before = self.ds.query('SELECT * FROM parties')
        out = master_data_merge_reject_handler(plan, self._ctx())
        self.assertTrue(out['success'])
        self.assertEqual(out['data']['new_status'], 'rejected')
        self.assertEqual(self.ds.query('SELECT * FROM parties'), parties_before)
        self.assertIsNone(ci.resolve_uid_alias(self.ds, 'uid-A'))
        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action='MERGE_REJECT'")
        self.assertEqual(len(audit), 1)

    def test_record_rejection_is_audit_only(self):
        plan = self._plan()
        out = record_rejection(plan, actor='tester', reason='不合并',
                               data_source=self.ds)
        self.assertEqual(out['new_status'], 'rejected')
        self.assertEqual(self._row('uid-A')['status'], 'active')

    # ── FR-005：party 主数据子集引用迁移 ────────────────────────────────
    def test_preview_reports_party_reference_migration(self):
        result = preview_merge('party', 1, 2, data_source=self.ds,
                               meta_obj=self.meta)
        plan = result['references']['party_reference_migration']
        self.assertEqual(plan['total_rows'], 4)
        self.assertEqual(plan['conflicts'], [])
        for table in ('customer_accounts', 'vendor_accounts',
                      'party_addresses', 'party_tax_registrations'):
            self.assertEqual(plan['tables'][table]['count'], 1)
            self.assertEqual(plan['tables'][table]['disposition'],
                             'migrate_to_target')

    def test_merge_migrates_party_references(self):
        result = execute_merge(self._plan(), actor='tester',
                               data_source=self.ds, meta_obj=self.meta)

        migration = result['reference_migration']
        self.assertEqual(migration['migrated_rows'], 4)
        self.assertEqual(migration['skipped_rows'], 0)
        self.assertEqual(
            self.ds.query('SELECT relation_id FROM customer_accounts '
                          'WHERE id = 101')[0]['relation_id'], 21)
        self.assertEqual(
            self.ds.query('SELECT relation_id FROM vendor_accounts '
                          'WHERE id = 102')[0]['relation_id'], 22)
        self.assertEqual(
            self.ds.query('SELECT party_id FROM party_addresses '
                          'WHERE id = 201')[0]['party_id'], 2)
        self.assertEqual(
            self.ds.query('SELECT party_id FROM party_tax_registrations '
                          'WHERE id = 301')[0]['party_id'], 2)

        consistency = result['consistency']
        self.assertTrue(consistency['ok'])
        self.assertTrue(consistency['checks']['relation_unique']['ok'])
        self.assertTrue(consistency['checks']['audit_trail']['ok'])

    def test_merge_keeps_account_when_target_relation_taken(self):
        seed_account_for_relation(self.conn, 'customer_accounts', 909, 21)

        result = execute_merge(self._plan(), actor='tester',
                               data_source=self.ds, meta_obj=self.meta)

        migration = result['reference_migration']
        self.assertEqual(migration['skipped_rows'], 1)
        self.assertEqual(
            self.ds.query('SELECT relation_id FROM customer_accounts '
                          'WHERE id = 101')[0]['relation_id'], 11)
        reasons = [c['reason'] for c in migration['conflicts']]
        self.assertIn('target_account_exists', reasons)
        # 源记录仍按合并语义退休
        self.assertEqual(self._row('uid-A')['status'], 'inactive')

    def test_preview_reports_missing_target_relation(self):
        delete_party_relation(self.conn, 22)  # 目标 party 无 vendor 关系

        result = preview_merge('party', 1, 2, data_source=self.ds,
                               meta_obj=self.meta)
        plan = result['references']['party_reference_migration']
        conflicts = {(c['table'], c['reason']) for c in plan['conflicts']}
        self.assertIn(('vendor_accounts', 'target_relation_missing'),
                      conflicts)

    # ── MergePerson：人员域引用迁移（spec §15.5） ───────────────────────
    def test_preview_reports_person_reference_migration(self):
        result = preview_merge('party', 1, 2, data_source=self.ds,
                               meta_obj=self.meta)
        plan = result['references']['person_reference_migration']
        self.assertEqual(plan['conflicts'], [])
        self.assertEqual(plan['tables']['person_profiles']['disposition'],
                         'move_profile')
        for table in ('person_contacts', 'person_identifications',
                      'person_bank_accounts', 'person_documents',
                      'dependents', 'qualification_holdings',
                      'do_not_rehires', 'external_workers'):
            self.assertEqual(plan['tables'][table]['count'], 1)
            self.assertEqual(plan['tables'][table]['disposition'],
                             'migrate_to_target')

    def test_merge_migrates_person_references(self):
        result = execute_merge(self._plan(), actor='tester',
                               data_source=self.ds, meta_obj=self.meta)

        migration = result['person_reference_migration']
        self.assertEqual(migration['skipped_rows'], 0)
        self.assertEqual(
            self.ds.query('SELECT party_id FROM person_profiles '
                          'WHERE id = 51')[0]['party_id'], 2)
        for table, column in (('person_contacts', 'person_id'),
                              ('person_identifications', 'person_id'),
                              ('person_bank_accounts', 'person_id'),
                              ('person_documents', 'person_id'),
                              ('dependents', 'person_id'),
                              ('qualification_holdings', 'holder_party_id'),
                              ('do_not_rehires', 'person_id'),
                              ('external_workers', 'person_id')):
            self.assertEqual(
                self.ds.query('SELECT {0} FROM {1}'.format(column, table))[0][column],
                2, table)
        # employee 随档案一起归到目标 party（档案搬迁）
        self.assertEqual(
            self.ds.query('SELECT person_profile_id FROM employees '
                          'WHERE id = 99')[0]['person_profile_id'], 51)
        # [B1-3d] 归并关系唯一载体 = uid_alias；不再写 merged_into_party_id
        self.assertFalse(result['merged_into_recorded'])
        self.assertIsNone(self._row('uid-A')['merged_into_party_id'])
        self.assertTrue(result['consistency']['checks']
                        ['person_profile_unique']['ok'])

    def test_merge_keeps_source_profile_when_target_has_one(self):
        seed_target_person_profile(self.conn)

        result = execute_merge(self._plan(), actor='tester',
                               data_source=self.ds, meta_obj=self.meta)

        migration = result['person_reference_migration']
        profile_plan = migration['tables']['person_profiles']
        self.assertEqual(profile_plan['disposition'], 'target_profile_exists')
        self.assertEqual(profile_plan['employees_repointed'], 1)
        # 源档案保留在原 party（不拆 1:1），employee 改挂目标档案
        self.assertEqual(
            self.ds.query('SELECT party_id FROM person_profiles '
                          'WHERE id = 51')[0]['party_id'], 1)
        self.assertEqual(
            self.ds.query('SELECT person_profile_id FROM employees '
                          'WHERE id = 99')[0]['person_profile_id'], 52)

    def test_merge_skips_duplicate_identification(self):
        seed_target_identification(self.conn, 72, 2)

        result = execute_merge(self._plan(), actor='tester',
                               data_source=self.ds, meta_obj=self.meta)

        migration = result['person_reference_migration']
        self.assertEqual(
            self.ds.query('SELECT person_id FROM person_identifications '
                          'WHERE id = 71')[0]['person_id'], 1)
        reasons = [c['reason'] for c in migration['conflicts']]
        self.assertIn('duplicate_identification', reasons)

    def test_direct_employee_merge_rejected(self):
        meta = SimpleNamespace(table_name='employees', id='employee')
        with self.assertRaises(MergeError) as ctx:
            validate_merge('employee', 1, 2, data_source=self.ds,
                           meta_obj=meta)
        self.assertEqual(ctx.exception.code, 'MERGE_PERSON_LEVEL_REQUIRED')

    def test_direct_external_worker_merge_rejected(self):
        meta = SimpleNamespace(table_name='external_workers', id='external_worker')
        with self.assertRaises(MergeError) as ctx:
            validate_merge('external_worker', 97, 98, data_source=self.ds,
                           meta_obj=meta)
        self.assertEqual(ctx.exception.code, 'MERGE_PERSON_LEVEL_REQUIRED')

    # ── [B1-3 2026-12-23] fail-closed / 声明驱动 ─────────────────────────

    def test_item_merge_rejected_unsupported(self):
        meta = SimpleNamespace(table_name='items', id='item')
        with self.assertRaises(MergeError) as ctx:
            validate_merge('item', 1, 2, data_source=self.ds, meta_obj=meta)
        self.assertEqual(ctx.exception.code, 'MERGE_OBJECT_UNSUPPORTED')
        self.assertEqual(ctx.exception.status_code, 409)

    def test_merge_enabled_false_declaration_rejected(self):
        profile = _party_profile()
        profile['merge'] = dict(profile.get('merge') or {})
        profile['merge']['enabled'] = False
        meta = SimpleNamespace(table_name='parties', id='party',
                               master_data_profile=profile)
        with self.assertRaises(MergeError) as ctx:
            validate_merge('party', 1, 2, data_source=self.ds, meta_obj=meta)
        self.assertEqual(ctx.exception.code, 'MERGE_OBJECT_UNSUPPORTED')

    def test_tenant_unresolved_rejected_when_column_exists(self):
        from meta.core.master_data_merge import _ensure_same_tenant
        with self.assertRaises(MergeError) as ctx:
            _ensure_same_tenant(self.ds, 'parties',
                                {'tenant_id': None}, {'tenant_id': 1})
        self.assertEqual(ctx.exception.code, 'MERGE_TENANT_UNRESOLVED')
        self.assertEqual(ctx.exception.status_code, 409)
        # 非租户表（无 tenant 列）行为不变：不阻断
        _ensure_same_tenant(self.ds, 'audit_logs',
                            {'tenant_id': None}, {'tenant_id': 1})

    def test_cross_tenant_party_merge_not_found(self):
        seed_extra_party(self.conn, 99, 'uid-X', tenant_id=2)
        with self.assertRaises(MergeError) as ctx:
            self._plan(1, 99)
        self.assertEqual(ctx.exception.code, 'MERGE_TARGET_NOT_FOUND')

    def test_tenant_scoped_error_propagates(self):
        from unittest.mock import patch
        with patch('meta.core.tenant_sql_guard.apply_tenant_scope',
                   side_effect=RuntimeError('tenant guard down')):
            with self.assertRaises(RuntimeError):
                self._plan()

    def test_tenant_2_merge_audit_tenant_and_consistency(self):
        from meta.core.tenant_context import tenant_scope
        ensure_audit_logs_tenant_column(self.conn)
        move_all_tenants(self.conn, 2)
        with tenant_scope(2):
            plan = validate_merge('party', 1, 2, data_source=self.ds,
                                  meta_obj=self.meta)
            result = execute_merge(plan, actor='tester', data_source=self.ds,
                                   meta_obj=self.meta)
        audit = self.ds.query(
            "SELECT tenant_id FROM audit_logs WHERE action='MERGE'")
        self.assertTrue(audit)
        self.assertEqual(int(audit[0]['tenant_id']), 2)
        self.assertTrue(result['consistency']['checks']['audit_trail']['ok'])

    def test_reference_migration_reads_declaration(self):
        profile = _party_profile()
        profile['merge'] = dict(profile.get('merge') or {})
        profile['merge']['references'] = [
            item for item in profile['merge']['references']
            if item.get('table') != 'party_tax_registrations'
        ]
        meta = SimpleNamespace(table_name='parties', id='party',
                               master_data_profile=profile)
        plan = validate_merge('party', 1, 2, data_source=self.ds, meta_obj=meta)
        result = execute_merge(plan, actor='tester', data_source=self.ds,
                               meta_obj=meta)
        # 声明中移除的表不迁移（证明运行时读声明而非代码常量）
        self.assertNotIn('party_tax_registrations',
                         result['reference_migration']['tables'])
        self.assertEqual(
            self.ds.query('SELECT party_id FROM party_tax_registrations')[0]
            ['party_id'], 1)
        # 声明中保留的表照常迁移
        self.assertEqual(
            self.ds.query('SELECT party_id FROM party_addresses')[0]
            ['party_id'], 2)


if __name__ == '__main__':
    unittest.main()

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
