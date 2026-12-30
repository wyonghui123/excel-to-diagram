# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 分类服务单测用手工最小 orgs/org_functions 夹具表（不触碰 architecture.db）。
# -*- coding: utf-8 -*-
"""OD-P1 组织分型：校验/唯一写手/直写守卫测试。"""
import unittest
from types import SimpleNamespace

import pytest

from meta.core.domain_error import DomainError
from meta.tests.test_db_support import new_compat_conn
from meta.services.org_classification_service import OrgClassificationService
from meta.services.org_classification_interceptor import (
    OrgClassificationGuardInterceptor,
    OrgClassificationWriteForbidden,
)
from meta.services.org_function_service import OrgFunctionService


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)


def _make_db():
    conn = new_compat_conn('org_domain_typing.db')
    conn.execute(
        'CREATE TABLE orgs (id INTEGER PRIMARY KEY, '
        'code TEXT, name TEXT, org_kind TEXT, org_subtype TEXT, '
        "org_type TEXT, status TEXT DEFAULT 'active')")
    conn.execute(
        'CREATE TABLE org_functions (id INTEGER PRIMARY KEY, '
        'org_id INTEGER, function_type TEXT, is_primary INTEGER DEFAULT 0, '
        'UNIQUE(org_id, function_type))')
    conn.execute(
        "INSERT INTO orgs (id, code, name, org_kind, org_subtype, org_type, status) "
        "VALUES (1, 'dept', '部门', 'operating_unit', 'department', 'department', 'active')")
    conn.commit()
    return conn


class OrgClassificationServiceTest(unittest.TestCase):
    def setUp(self):
        self.conn = _make_db()
        self.addCleanup(self.conn.close)
        self.svc = OrgClassificationService(self.conn)

    def test_classify_derives_org_type_and_handles_projection(self):
        result = self.svc.classify(1, 'operating_unit', 'business_unit',
                                   sync_party=False)
        self.assertEqual(result['org_kind'], 'operating_unit')
        self.assertEqual(result['org_subtype'], 'business_unit')
        self.assertEqual(result['org_type'], 'division')
        self.assertEqual(result['functions'], [])

        result = self.svc.classify(1, 'legal_entity', 'company', sync_party=False)
        self.assertEqual(result['org_type'], 'company')
        self.assertEqual(result['functions'], ['legal_entity'])
        self.svc.assert_projection_parity(1)

        result = self.svc.classify(1, 'operating_unit', 'other', sync_party=False)
        self.assertEqual(result['org_type'], 'department')
        self.assertEqual(result['functions'], [])
        self.svc.assert_projection_parity(1)

    def test_invalid_org_kind_rejected(self):
        with self.assertRaises(DomainError) as ctx:
            self.svc.classify(1, 'ghost', 'company', sync_party=False)
        self.assertEqual(ctx.exception.code, 'ORG_KIND_INVALID')

    def test_hcm_only_kind_rejected_for_org_entity(self):
        with self.assertRaises(DomainError) as ctx:
            self.svc.classify(1, 'hcm_org', 'department', sync_party=False)
        self.assertEqual(ctx.exception.code, 'ORG_KIND_INVALID')

    def test_invalid_org_subtype_rejected(self):
        with self.assertRaises(DomainError) as ctx:
            self.svc.classify(1, 'legal_entity', 'division', sync_party=False)
        self.assertEqual(ctx.exception.code, 'ORG_SUBTYPE_INVALID')
        with self.assertRaises(DomainError) as ctx:
            self.svc.classify(1, 'operating_unit', 'cost_center', sync_party=False)
        self.assertEqual(ctx.exception.code, 'ORG_SUBTYPE_INVALID')

    def test_org_type_mismatch_rejected(self):
        with self.assertRaises(DomainError) as ctx:
            self.svc.classify(1, 'operating_unit', 'department',
                              org_type='team', sync_party=False)
        self.assertEqual(ctx.exception.code, 'ORG_SUBTYPE_MISMATCH')

    def test_missing_org_rejected(self):
        with self.assertRaises(DomainError) as ctx:
            self.svc.classify(999, 'team', 'team', sync_party=False)
        self.assertEqual(ctx.exception.code, 'NOT_FOUND')

    def test_set_legal_entity_toggle(self):
        self.svc.set_legal_entity(1, True)
        info = self.svc.get_classification(1)
        self.assertEqual((info['org_kind'], info['org_subtype'], info['org_type']),
                         ('legal_entity', 'company', 'company'))
        self.svc.set_legal_entity(1, False)
        info = self.svc.get_classification(1)
        self.assertEqual((info['org_kind'], info['org_subtype']),
                         ('operating_unit', 'other'))

    def test_sync_org_type_projection(self):
        self.conn.execute(
            "UPDATE orgs SET org_kind='operating_unit', org_subtype='business_unit', "
            "org_type='department' WHERE id=1")
        self.assertEqual(self.svc.sync_org_type_projection(1), 'division')
        row = self.conn.execute(
            'SELECT org_type FROM orgs WHERE id=1').fetchone()
        self.assertEqual(row['org_type'], 'division')


class OrgFunctionServiceDelegationTest(unittest.TestCase):
    def setUp(self):
        self.conn = _make_db()
        self.addCleanup(self.conn.close)
        self.svc = OrgFunctionService(self.conn)
        self.cls = OrgClassificationService(self.conn)

    def test_add_legal_entity_delegates_to_classification(self):
        self.svc.add_function(1, 'legal_entity', is_primary=True)
        info = self.cls.get_classification(1)
        self.assertEqual(info['org_kind'], 'legal_entity')
        self.assertEqual(info['org_subtype'], 'company')
        self.assertEqual(info['org_type'], 'company')
        self.assertIn('legal_entity', info['functions'])
        row = self.conn.execute(
            "SELECT is_primary FROM org_functions WHERE org_id=1 "
            "AND function_type='legal_entity'").fetchone()
        self.assertEqual(row['is_primary'], 1)

    def test_remove_legal_entity_downgrades_classification(self):
        self.svc.add_function(1, 'legal_entity')
        self.assertTrue(self.svc.remove_function(1, 'legal_entity'))
        info = self.cls.get_classification(1)
        self.assertEqual(info['org_kind'], 'operating_unit')
        self.assertNotIn('legal_entity', info['functions'])
        self.assertEqual(info['org_type'], 'department')

    def test_add_other_function_keeps_classification(self):
        self.svc.add_function(1, 'cost_center')
        info = self.cls.get_classification(1)
        self.assertEqual(info['org_kind'], 'operating_unit')
        self.assertEqual(info['functions'], ['cost_center'])


class OrgClassificationGuardTest(unittest.TestCase):
    def setUp(self):
        self.guard = OrgClassificationGuardInterceptor()

    def _ctx(self, action='crud_update', params=None, old_data=None):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id='org'),
            action=action,
            params=params or {},
            old_data=old_data or {},
            extra={},
        )

    def test_should_execute_only_org_mutations(self):
        self.assertTrue(self.guard.should_execute(self._ctx('crud_update')))
        self.assertTrue(self.guard.should_execute(self._ctx('crud_create')))
        self.assertFalse(self.guard.should_execute(self._ctx('read')))
        ctx = self._ctx('crud_update')
        ctx.meta_object = SimpleNamespace(id='party')
        self.assertFalse(self.guard.should_execute(ctx))

    def test_update_projection_org_type_direct_write_rejected(self):
        ctx = self._ctx('crud_update', {'org_type': 'team'},
                        {'org_type': 'department'})
        with self.assertRaises(OrgClassificationWriteForbidden) as raiser:
            self.guard.before_action(ctx)
        self.assertEqual(raiser.exception.code,
                         'ORG_CLASSIFICATION_WRITE_FORBIDDEN')

    def test_create_strips_classification_and_delegates_to_service(self):
        conn = _make_db()
        self.addCleanup(conn.close)
        conn.execute(
            "INSERT INTO orgs (id, code, name) VALUES (2, 'le', '法人')")
        ctx = SimpleNamespace(
            meta_object=SimpleNamespace(id='org'),
            action='crud_create',
            params={'code': 'le', 'name': '法人', 'org_kind': 'legal_entity',
                    'org_subtype': 'company', 'org_type': 'department'},
            old_data={},
            extra={},
            data_source=conn,
            result=SimpleNamespace(data={'id': 2}),
            object_id=2,
        )
        self.guard.before_action(ctx)
        self.assertNotIn('org_kind', ctx.params)
        self.assertNotIn('org_subtype', ctx.params)
        self.assertNotIn('org_type', ctx.params)
        self.guard.after_action(ctx)
        row = conn.execute(
            'SELECT org_kind, org_subtype, org_type FROM orgs WHERE id=2').fetchone()
        self.assertEqual((row['org_kind'], row['org_subtype'], row['org_type']),
                         ('legal_entity', 'company', 'company'))
        self.assertEqual(ctx.result.data['org_type'], 'company')

    def test_update_kind_only_infers_valid_subtype(self):
        conn = _make_db()
        self.addCleanup(conn.close)
        old = {'org_kind': 'operating_unit', 'org_subtype': 'department',
               'org_type': 'department'}
        ctx = SimpleNamespace(
            meta_object=SimpleNamespace(id='org'),
            action='crud_update',
            params={'org_kind': 'legal_entity', 'org_subtype': 'department'},
            old_data=old,
            extra={},
            data_source=conn,
            result=SimpleNamespace(data={'id': 1}),
            object_id=1,
        )
        self.guard.before_action(ctx)
        self.assertNotIn('org_kind', ctx.params)
        self.assertNotIn('org_subtype', ctx.params)
        self.guard.after_action(ctx)
        row = conn.execute(
            'SELECT org_kind, org_subtype, org_type FROM orgs WHERE id=1').fetchone()
        self.assertEqual((row['org_kind'], row['org_subtype'], row['org_type']),
                         ('legal_entity', 'company', 'company'))

    def test_create_legacy_org_type_inferred_and_delegated(self):
        ctx = self._ctx('crud_create', {'name': '小组', 'org_type': 'team'}, {})
        self.guard.before_action(ctx)
        self.assertNotIn('org_type', ctx.params)
        self.assertEqual(ctx.extra.get('org_classification_pending'),
                         {'kind': 'team', 'subtype': 'team'})

    def test_invalid_classification_pair_rejected_before_persist(self):
        ctx = self._ctx('crud_create',
                        {'org_kind': 'legal_entity', 'org_subtype': 'division'}, {})
        with self.assertRaises(Exception) as raiser:
            self.guard.before_action(ctx)
        self.assertEqual(getattr(raiser.exception, 'details', [{}])[0].get('rule'),
                         'ORG_SUBTYPE_INVALID')

    def test_unchanged_readonly_field_not_rejected_on_update(self):
        ctx = self._ctx('crud_update', {'org_type': 'department'},
                        {'org_type': 'department'})
        self.guard.before_action(ctx)

    def test_unrelated_params_pass(self):
        self.guard.before_action(self._ctx('crud_update', {'name': 'x'}, {}))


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
