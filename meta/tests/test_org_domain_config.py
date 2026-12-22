# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 枚举注册表夹具需直接建最小 enum_types/enum_values 表，不触碰共享 architecture.db。
# -*- coding: utf-8 -*-
"""OD-P0 组织域配置/枚举/策略门禁测试。"""
import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path

from meta.core import org_domain, org_function
from meta.core.domain_error import DomainError
from meta.core.org_domain_enums import ENUMS, enum_codes
from meta.migrations import v658__org_domain_enums as v623


class OrgDomainConfigTest(unittest.TestCase):
    def _good_config(self):
        return copy.deepcopy(org_domain.load_config(force_reload=True))

    def _assert_invalid(self, cfg, fragment=None):
        with self.assertRaises(DomainError) as ctx:
            org_domain.validate_config(cfg, enum_map=enum_codes())
        self.assertEqual(ctx.exception.code, 'ORG_DOMAIN_CONFIG_INVALID')
        if fragment:
            self.assertIn(fragment, ctx.exception.message)

    def test_default_config_loads(self):
        cfg = org_domain.get_config()
        self.assertEqual(cfg['version'], 1)
        self.assertEqual(set(cfg['org_kind_policy']), set(enum_codes()['org_kind']))
        self.assertEqual(set(cfg['hierarchy_purpose_policy']),
                         set(enum_codes()['org_hierarchy_purpose']))

    def test_policy_only_has_no_labels(self):
        cfg = self._good_config()
        text = Path(org_domain.CONFIG_PATH).read_text(encoding='utf-8')
        self.assertNotIn('label:', text)
        for kind, item in cfg['org_kind_policy'].items():
            self.assertNotIn('label', item, kind)

    def test_missing_top_key_rejected(self):
        cfg = self._good_config()
        cfg.pop('party_mirror_policy')
        self._assert_invalid(cfg, 'party_mirror_policy')

    def test_unknown_top_key_rejected(self):
        cfg = self._good_config()
        cfg['extra_unknown'] = {}
        self._assert_invalid(cfg, 'extra_unknown')

    def test_orphan_kind_policy_key_rejected(self):
        cfg = self._good_config()
        cfg['org_kind_policy']['phantom'] = {'entity_store': 'org', 'party_mirror': False}
        self._assert_invalid(cfg, 'org_kind_policy')

    def test_missing_kind_policy_key_rejected(self):
        cfg = self._good_config()
        cfg['org_kind_policy'].pop('team')
        self._assert_invalid(cfg, 'org_kind_policy')

    def test_subtype_includes_function_code_rejected(self):
        cfg = self._good_config()
        cfg['subtypes_by_kind']['operating_unit'].append('cost_center')
        self._assert_invalid(cfg, 'subtypes_by_kind')

    def test_unknown_subtype_rejected(self):
        cfg = self._good_config()
        cfg['subtypes_by_kind']['team'].append('ghost')
        self._assert_invalid(cfg, 'subtype')

    def test_purpose_unknown_code_rejected(self):
        cfg = self._good_config()
        cfg['hierarchy_purpose_policy']['ghost'] = copy.deepcopy(
            cfg['hierarchy_purpose_policy']['reporting'])
        self._assert_invalid(cfg, 'hierarchy_purpose_policy')

    def test_purpose_requires_grantable_org_purpose(self):
        cfg = self._good_config()
        for item in cfg['hierarchy_purpose_policy'].values():
            item['can_grant_permission'] = False
        self._assert_invalid(cfg, 'can_grant_permission')

    def test_purpose_scope_and_kind_conflict_rejected(self):
        cfg = self._good_config()
        cfg['hierarchy_purpose_policy']['security']['allowed_kinds'] = ['hcm_org']
        self._assert_invalid(cfg, 'scope_entities')

    def test_position_primary_code_invalid_rejected(self):
        cfg = self._good_config()
        cfg['position_hierarchy_policy']['primary_code'] = 'ghost'
        self._assert_invalid(cfg, 'primary_code')

    def test_role_manager_code_invalid_rejected(self):
        cfg = self._good_config()
        cfg['org_role_policy']['manager_code'] = 'ghost'
        self._assert_invalid(cfg, 'manager_code')

    def test_mirror_function_unknown_rejected(self):
        cfg = self._good_config()
        cfg['party_mirror_policy']['mirror_functions'].append('ghost')
        self._assert_invalid(cfg, 'mirror_functions')

    def test_mirror_subtype_conflict_rejected(self):
        cfg = self._good_config()
        cfg['party_mirror_policy']['mirror_subtypes'].append('department')
        self._assert_invalid(cfg, 'never_mirror_subtypes')

    def test_legacy_map_missing_type_rejected(self):
        cfg = self._good_config()
        cfg['legacy_org_type_map'].pop('company')
        self._assert_invalid(cfg, 'legacy_org_type_map')

    def test_compat_map_missing_combo_rejected(self):
        cfg = self._good_config()
        cfg['compat_org_type_by_subtype'].pop('team/team')
        self._assert_invalid(cfg, 'compat_org_type_by_subtype')

    def test_org_function_parity_drift_rejected(self):
        enum_map = dict(enum_codes())
        enum_map['org_function_type'] = tuple(
            code for code in enum_map['org_function_type'] if code != 'storage')
        with self.assertRaises(DomainError) as ctx:
            org_domain.validate_config(self._good_config(), enum_map=enum_map)
        self.assertEqual(ctx.exception.code, 'ORG_DOMAIN_CONFIG_INVALID')
        self.assertIn('org_function', ctx.exception.message)

    def test_org_function_all_matches_seed_enum(self):
        self.assertEqual(set(org_function.ALL), set(enum_codes()['org_function_type']))

    def test_validate_classification(self):
        result = org_domain.validate_org_classification(
            'operating_unit', 'business_unit', org_type='division')
        self.assertEqual(result, {
            'kind': 'operating_unit', 'subtype': 'business_unit',
            'org_type': 'division'})
        with self.assertRaises(DomainError) as ctx:
            org_domain.validate_org_classification('ghost', 'company')
        self.assertEqual(ctx.exception.code, 'ORG_KIND_INVALID')
        with self.assertRaises(DomainError) as ctx:
            org_domain.validate_org_classification('legal_entity', 'division')
        self.assertEqual(ctx.exception.code, 'ORG_SUBTYPE_INVALID')
        with self.assertRaises(DomainError) as ctx:
            org_domain.validate_org_classification(
                'operating_unit', 'department', org_type='team')
        self.assertEqual(ctx.exception.code, 'ORG_SUBTYPE_MISMATCH')

    def test_classification_infers_subtype_from_legacy_type(self):
        result = org_domain.validate_org_classification(
            'operating_unit', org_type='department')
        self.assertEqual(result['subtype'], 'department')

    def test_should_mirror_org_policy(self):
        self.assertTrue(org_domain.should_mirror_org(kind='legal_entity', subtype='company'))
        self.assertTrue(org_domain.should_mirror_org(
            kind='operating_unit', subtype='business_unit'))
        self.assertTrue(org_domain.should_mirror_org(
            kind='operating_unit', subtype='department', functions=['management_unit']))
        self.assertTrue(org_domain.should_mirror_org(
            kind=None, subtype=None, functions=['legal_entity']))
        self.assertFalse(org_domain.should_mirror_org(
            kind='operating_unit', subtype='department', functions=['administrative']))
        self.assertFalse(org_domain.should_mirror_org(kind='team', subtype='team'))

    def test_purpose_grantable_guard(self):
        self.assertTrue(org_domain.is_grantable_purpose('security'))
        self.assertFalse(org_domain.is_grantable_purpose('management'))
        with self.assertRaises(DomainError) as ctx:
            org_domain.assert_grantable_purpose('management')
        self.assertEqual(ctx.exception.code, 'ORG_PURPOSE_GRANT_FORBIDDEN')

    def test_initial_classification_rules(self):
        kind, subtype, conflict = org_domain.resolve_initial_classification(
            'company', has_legal_entity_function=True)
        self.assertEqual((kind, subtype), ('legal_entity', 'company'))
        self.assertIsNone(conflict)
        kind, subtype, conflict = org_domain.resolve_initial_classification(
            'team', has_legal_entity_function=True)
        self.assertEqual((kind, subtype), ('legal_entity', 'company'))
        self.assertIsNotNone(conflict)
        kind, subtype, conflict = org_domain.resolve_initial_classification('unknown_type')
        self.assertEqual(kind, 'operating_unit')
        self.assertIsNotNone(conflict)

    def test_tool_check_passes(self):
        from meta.tools import org_domain as tool
        self.assertEqual(tool.run_check(), [])


class OrgDomainEnumSeedTest(unittest.TestCase):
    def _build_db(self, tmpdir):
        db = Path(tmpdir) / 'meta.db'
        conn = sqlite3.connect(str(db))
        try:
            conn.execute(
                'CREATE TABLE enum_types ('
                'created_by VARCHAR(200), updated_by VARCHAR(200), '
                'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
                'category VARCHAR(200) NOT NULL, mutability VARCHAR(200) NOT NULL, '
                'dimension_schema TEXT, description TEXT, created_at DATETIME, '
                'updated_at DATETIME, dimension_count INTEGER, value_count INTEGER)')
            conn.execute(
                'CREATE TABLE enum_values ('
                'created_by VARCHAR(200), updated_by VARCHAR(200), '
                'id INTEGER PRIMARY KEY AUTOINCREMENT, '
                'enum_type_id VARCHAR(200) NOT NULL, code VARCHAR(200) NOT NULL, '
                'name VARCHAR(200) NOT NULL, name_en VARCHAR(200), dimensions TEXT, '
                'sort_order INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1, '
                'is_system INTEGER DEFAULT 0, parent_code VARCHAR(200), '
                'metadata TEXT, created_at DATETIME, updated_at DATETIME, '
                'enum_type_name VARCHAR(200))')
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability) "
                "VALUES ('legacy_type', '存量字典', 'business', 'extensible')")
            conn.commit()
        finally:
            conn.close()
        return db

    def test_migrate_idempotent_verify_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = self._build_db(tmp)
            self.assertTrue(v623.migrate(db))
            self.assertTrue(v623.migrate(db))
            self.assertTrue(v623.verify(db))
            conn = sqlite3.connect(str(db))
            try:
                for enum_type_id, _, values in ENUMS:
                    rows = conn.execute(
                        'SELECT code FROM enum_values WHERE enum_type_id=? '
                        'ORDER BY sort_order', (enum_type_id,)).fetchall()
                    self.assertEqual([r[0] for r in rows], [v[0] for v in values])
                meta = conn.execute(
                    "SELECT metadata FROM enum_values WHERE enum_type_id='position_hierarchy_type' "
                    "AND code='reports_to'").fetchone()[0]
                self.assertIn('is_primary', meta or '')
            finally:
                conn.close()
            self.assertTrue(v623.rollback(db))
            conn = sqlite3.connect(str(db))
            try:
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM enum_types WHERE id='legacy_type'").fetchone()[0], 1)
                for enum_type_id in v623.ENUM_TYPE_IDS:
                    self.assertEqual(conn.execute(
                        'SELECT COUNT(*) FROM enum_types WHERE id=?',
                        (enum_type_id,)).fetchone()[0], 0)
            finally:
                conn.close()
            self.assertFalse(v623.verify(db))

    def test_datasource_enum_provider_matches_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = self._build_db(tmp)
            v623.migrate(db)
            conn = sqlite3.connect(str(db))
            try:
                provider = {}
                for enum_type_id, _, _ in ENUMS:
                    rows = conn.execute(
                        'SELECT code FROM enum_values WHERE enum_type_id=? '
                        'AND is_active=1 ORDER BY sort_order', (enum_type_id,)).fetchall()
                    provider[enum_type_id] = tuple(r[0] for r in rows)
            finally:
                conn.close()
            self.assertEqual(provider, enum_codes())
            org_domain.validate_config(
                org_domain.get_config(), enum_map=provider)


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
