# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 迁移/镜像单测用手工最小夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P1 法人/雇佣投影与 Party 镜像策略测试。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from meta.core import org_domain
from meta.migrations import (
    v659__org_domain_org_classification as v624,
    v660__org_domain_employee_org_projection as v625,
)


def _build_org_db(path):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code TEXT, name TEXT, '
            "org_type TEXT DEFAULT 'department', status TEXT DEFAULT 'active')")
        conn.execute(
            'CREATE TABLE org_functions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'org_id INTEGER, function_type TEXT, is_primary INTEGER DEFAULT 0, '
            'UNIQUE(org_id, function_type))')
        conn.execute(
            'CREATE TABLE org_unit (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            "org_type TEXT, legal_entity_id INTEGER, security_org_id INTEGER)")
        conn.commit()
    finally:
        conn.close()


class OrgClassificationMigrationTest(unittest.TestCase):
    def test_backfill_rules_and_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'org.db'
            _build_org_db(db)
            conn = sqlite3.connect(str(db))
            try:
                conn.executemany(
                    'INSERT INTO orgs (id, code, name, org_type, status) '
                    'VALUES (?, ?, ?, ?, ?)', [
                        (1, 'le', '法人', 'company', 'active'),
                        (2, 'dept', '部门', 'department', 'active'),
                        (3, 'team', '团队', 'team', 'active'),
                        (4, 'div', '事业部', 'division', 'active'),
                    ])
                # 1: org_type=company 但有 legal_entity 职能 ⇒ legal_entity/company（无冲突）
                # 2: 无职能 ⇒ operating_unit/department
                # 3: team ⇒ team/team
                # 4: 有 legal_entity 职能但 org_type=division ⇒ 冲突报告
                conn.executemany(
                    'INSERT INTO org_functions (org_id, function_type) VALUES (?, ?)', [
                        (1, 'legal_entity'),
                        (4, 'legal_entity'),
                    ])
                conn.commit()
            finally:
                conn.close()

            self.assertTrue(v624.migrate(db))
            conn = sqlite3.connect(str(db))
            try:
                rows = {
                    r[0]: (r[1], r[2], r[3])
                    for r in conn.execute(
                        'SELECT id, org_kind, org_subtype, org_type FROM orgs').fetchall()
                }
                self.assertEqual(rows[1], ('legal_entity', 'company', 'company'))
                self.assertEqual(rows[2], ('operating_unit', 'department', 'department'))
                self.assertEqual(rows[3], ('team', 'team', 'team'))
                self.assertEqual(rows[4], ('legal_entity', 'company', 'company'))
                conflicts = conn.execute(
                    'SELECT org_id, reason FROM org_kind_backfill_conflicts').fetchall()
                self.assertEqual([c[0] for c in conflicts], [4])
                self.assertIn('legal_entity', conflicts[0][1])
                funcs = {
                    r[0] for r in conn.execute(
                        "SELECT org_id FROM org_functions "
                        "WHERE function_type='legal_entity'").fetchall()
                }
                self.assertEqual(funcs, {1, 4})
            finally:
                conn.close()

            # 冲突未评审 ⇒ verify 阻断
            self.assertFalse(v624.verify(db))

            # 评审冲突后 verify 通过
            conn = sqlite3.connect(str(db))
            try:
                conn.execute('UPDATE org_kind_backfill_conflicts SET resolved = 1')
                conn.commit()
            finally:
                conn.close()
            self.assertTrue(v624.verify(db))

            # 幂等：已通过分类服务调整的 business_unit 不被二次回填覆盖
            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    "UPDATE orgs SET org_kind='operating_unit', "
                    "org_subtype='business_unit', org_type='division' WHERE id=2")
                conn.commit()
            finally:
                conn.close()
            self.assertTrue(v624.migrate(db))
            conn = sqlite3.connect(str(db))
            try:
                row = conn.execute(
                    'SELECT org_kind, org_subtype, org_type FROM orgs WHERE id=2').fetchone()
                self.assertEqual(tuple(row), ('operating_unit', 'business_unit', 'division'))
            finally:
                conn.close()

            self.assertTrue(v624.rollback(db))
            conn = sqlite3.connect(str(db))
            try:
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                    "AND name='org_kind_backfill_conflicts'").fetchone()[0], 0)
                # 回滚保留列与旧 org_type
                cols = {r[1] for r in conn.execute('PRAGMA table_info(orgs)')}
                self.assertIn('org_kind', cols)
                self.assertIn('org_type', cols)
            finally:
                conn.close()

    def test_unknown_org_type_conflict_no_silent_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'org.db'
            _build_org_db(db)
            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    "INSERT INTO orgs (id, code, name, org_type, status) "
                    "VALUES (9, 'x', '未知', 'matrix', 'active')")
                conn.commit()
            finally:
                conn.close()
            self.assertTrue(v624.migrate(db))
            self.assertFalse(v624.verify(db))
            conn = sqlite3.connect(str(db))
            try:
                row = conn.execute(
                    'SELECT org_kind, org_subtype, org_type FROM orgs WHERE id=9').fetchone()
                self.assertEqual(tuple(row), ('operating_unit', 'other', 'department'))
                self.assertEqual(conn.execute(
                    'SELECT COUNT(*) FROM org_kind_backfill_conflicts').fetchone()[0], 1)
            finally:
                conn.close()

    def test_verify_rejects_illegal_projection_and_org_unit_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'org.db'
            _build_org_db(db)
            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    "INSERT INTO orgs (id, code, name, org_type, status) "
                    "VALUES (1, 'x', 'X', 'department', 'active')")
                conn.execute(
                    "INSERT INTO org_unit (id, org_type) VALUES (1, 'warehouse')")
                conn.commit()
            finally:
                conn.close()
            v624.migrate(db)
            self.assertFalse(v624.verify(db))

    def test_migrate_conn_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'org.db'
            _build_org_db(db)
            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    "INSERT INTO orgs (id, code, name, org_type, status) "
                    "VALUES (1, 'x', 'X', 'company', 'active')")
                conn.commit()
                self.assertTrue(v624.migrate_conn(conn))
                self.assertTrue(v624.migrate_conn(conn))
                self.assertTrue(v624.verify_conn(conn))
            finally:
                conn.close()


class EmployeeOrgProjectionMigrationTest(unittest.TestCase):
    def _build(self, path):
        _build_org_db(path)
        conn = sqlite3.connect(str(path))
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info(orgs)')}
            if 'org_kind' not in cols:
                conn.execute('ALTER TABLE orgs ADD COLUMN org_kind TEXT')
            if 'org_subtype' not in cols:
                conn.execute('ALTER TABLE orgs ADD COLUMN org_subtype TEXT')
            conn.execute(
                'CREATE TABLE employees (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                "org_id INTEGER, status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1)")
            conn.execute(
                'CREATE TABLE employment (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                "person_id INTEGER, employee_id INTEGER, legal_entity_id INTEGER, "
                "service_start_date TEXT, status TEXT DEFAULT 'active', "
                "tenant_id INTEGER DEFAULT 1)")
            conn.execute(
                'CREATE TABLE assignment (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                "employment_id INTEGER, is_primary INTEGER DEFAULT 0, "
                "status TEXT DEFAULT 'active')")
            conn.executemany(
                'INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, status) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)', [
                    (10, 'le1', '法人1', 'legal_entity', 'company', 'company', 'active'),
                    (20, 'ou1', '运营1', 'operating_unit', 'department', 'department', 'active'),
                ])
            conn.commit()
        finally:
            conn.close()

    def test_backfill_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'emp.db'
            self._build(db)
            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    "INSERT INTO employees (id, org_id) VALUES (1, 99), (2, 99), (3, 99)")
                # emp1: 单 active employment legal=10（合法）
                conn.execute(
                    "INSERT INTO employment (id, person_id, employee_id, legal_entity_id, "
                    "service_start_date) VALUES (1, 1, 1, 10, '2026-01-01')")
                conn.execute(
                    "INSERT INTO assignment (id, employment_id, is_primary, status) "
                    "VALUES (1, 1, 1, 'active')")
                # emp2: primary employment legal=20（非 legal_entity ⇒ 冲突）
                conn.execute(
                    "INSERT INTO employment (id, person_id, employee_id, legal_entity_id, "
                    "service_start_date) VALUES (2, 2, 2, 20, '2026-01-01')")
                conn.execute(
                    "INSERT INTO assignment (id, employment_id, is_primary, status) "
                    "VALUES (2, 2, 1, 'active')")
                # emp3: 两条 active employment，is_primary=1 的承担者优先
                conn.execute(
                    "INSERT INTO employment (id, person_id, employee_id, legal_entity_id, "
                    "service_start_date) VALUES (3, 3, 3, 20, '2025-01-01'), "
                    "(4, 3, 3, 10, '2026-01-01')")
                conn.execute(
                    "INSERT INTO assignment (id, employment_id, is_primary, status) "
                    "VALUES (3, 3, 0, 'active'), (4, 4, 1, 'active')")
                conn.commit()
            finally:
                conn.close()

            self.assertTrue(v625.migrate(db))
            conn = sqlite3.connect(str(db))
            try:
                self.assertEqual(
                    conn.execute('SELECT org_id FROM employees WHERE id=1').fetchone()[0], 10)
                self.assertEqual(
                    conn.execute('SELECT org_id FROM employees WHERE id=2').fetchone()[0], 99)
                self.assertEqual(
                    conn.execute('SELECT org_id FROM employees WHERE id=3').fetchone()[0], 10)
                conflict_emp = [
                    r[0] for r in conn.execute(
                        'SELECT employee_id FROM employee_org_projection_conflicts').fetchall()
                ]
                self.assertEqual(conflict_emp, [2])
            finally:
                conn.close()
            self.assertFalse(v625.verify(db))

            conn = sqlite3.connect(str(db))
            try:
                conn.execute(
                    'UPDATE employee_org_projection_conflicts SET resolved = 1')
                conn.execute('DELETE FROM employees WHERE id = 2')
                conn.commit()
            finally:
                conn.close()
            self.assertTrue(v625.verify(db))
            self.assertTrue(v625.rollback(db))


class PartyMirrorPolicyTest(unittest.TestCase):
    def test_policy_matrix(self):
        cases = [
            ({'kind': 'legal_entity', 'subtype': 'company', 'functions': []}, True),
            ({'kind': 'legal_entity', 'subtype': 'company',
              'functions': ['legal_entity']}, True),
            ({'kind': 'operating_unit', 'subtype': 'business_unit',
              'functions': []}, True),
            ({'kind': 'operating_unit', 'subtype': 'department',
              'functions': ['management_unit']}, True),
            ({'kind': None, 'subtype': None,
              'functions': ['legal_entity']}, True),
            ({'kind': 'operating_unit', 'subtype': 'department',
              'functions': ['administrative', 'cost_center']}, False),
            ({'kind': 'team', 'subtype': 'team', 'functions': []}, False),
        ]
        for payload, expected in cases:
            self.assertEqual(
                org_domain.should_mirror_org(
                    kind=payload['kind'], subtype=payload['subtype'],
                    functions=payload['functions']),
                expected, payload)

    def test_subject_codes_derived_from_policy(self):
        self.assertEqual(org_domain.get_subject_function_codes(),
                         ('legal_entity', 'management_unit'))

    def test_mirror_service_uses_kind_canonical_with_legacy_fallback(self):
        from meta.services.org_party_mirror_service import OrgPartyMirrorService
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute(
            'CREATE TABLE orgs (id INTEGER PRIMARY KEY, org_kind TEXT, '
            'org_subtype TEXT, name TEXT, code TEXT, status TEXT)')
        conn.execute(
            'CREATE TABLE org_functions (org_id INTEGER, function_type TEXT, '
            'is_primary INTEGER DEFAULT 0)')
        conn.execute(
            "INSERT INTO orgs VALUES (1, 'legal_entity', 'company', 'LE', 'le', 'active')")
        conn.execute(
            "INSERT INTO orgs VALUES (2, 'operating_unit', 'department', 'D', 'd', 'active')")
        conn.execute(
            "INSERT INTO orgs VALUES (3, 'operating_unit', 'business_unit', 'BU', 'bu', 'active')")
        conn.commit()
        svc = OrgPartyMirrorService(conn)
        self.assertTrue(svc.is_legal_entity(1))
        self.assertFalse(svc.is_legal_entity(2))
        self.assertTrue(svc.is_subject_org(1))
        self.assertFalse(svc.is_subject_org(2))
        self.assertTrue(svc.is_subject_org(3))
        conn.close()

        # 旧库无 org_kind/org_subtype 列 ⇒ 回退职能投影判据
        legacy = sqlite3.connect(':memory:')
        legacy.row_factory = sqlite3.Row
        legacy.execute('CREATE TABLE orgs (id INTEGER PRIMARY KEY, name TEXT, code TEXT, status TEXT)')
        legacy.execute(
            'CREATE TABLE org_functions (org_id INTEGER, function_type TEXT, '
            'is_primary INTEGER DEFAULT 0)')
        legacy.execute("INSERT INTO orgs VALUES (1, 'LE', 'le', 'active')")
        legacy.execute("INSERT INTO org_functions VALUES (1, 'legal_entity', 0)")
        legacy.commit()
        svc = OrgPartyMirrorService(legacy)
        self.assertTrue(svc.is_legal_entity(1))
        self.assertTrue(svc.is_subject_org(1))
        legacy.close()


if __name__ == '__main__':
    unittest.main()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
