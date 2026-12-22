# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# -*- coding: utf-8 -*-
"""[EM-P0-3] 首批 MDM 采用：10 个 CDE 对象 + mastered_by + DQ 规则文件。

依据：docs/specs/spec-masterdata-enterprise-followup-2026-12-18 §2.5 / EM-P0-2/3。
"""
from __future__ import annotations

import unittest
from pathlib import Path

from meta.core import yaml_compat as yaml
from meta.core.data_quality import load_rules
from meta.core.masterdata_registry import cde_fields, profile_of
from meta.core.yaml_loader import load_yaml_directory, parse_meta_object

SCHEMAS_DIR = Path(__file__).resolve().parents[1] / 'schemas'
RULES_DIR = Path(__file__).resolve().parents[1] / 'quality' / 'rules'

CDE_OBJECTS = {
    'party': ['code', 'name'],
    'item': ['code', 'name', 'base_uom'],
    'location': ['code', 'name', 'location_class_id'],
    'org': ['code', 'name'],
    'org_unit': ['code', 'name', 'security_org_id'],
    'employee': ['employee_no', 'name', 'org_id', 'position_id'],
    'equipment': ['equipment_no', 'name', 'resource_id'],
    'resource': ['code', 'name', 'resource_kind'],
    'work_definition': ['code', 'name', 'revision'],
    'reason_code': ['scope', 'code', 'name'],
    'org_hierarchy_def': ['code', 'name'],
    'org_role_assignment': ['org_id', 'role_code'],
}
TIMESTAMP_OBJECTS = {'employee', 'resource', 'work_definition', 'reason_code',
                     'org_hierarchy_def', 'org_role_assignment'}
NO_TIMESTAMP_OBJECTS = set(CDE_OBJECTS) - TIMESTAMP_OBJECTS
FILE_BY_ID = {
    'party': 'party', 'item': 'items', 'location': 'location', 'org': 'org',
    'org_unit': 'org_unit', 'employee': 'employee', 'equipment': 'equipment',
    'resource': 'resource', 'work_definition': 'work_definition',
    'reason_code': 'reason_code',
}


class MasterDataMdmFirstBatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = load_yaml_directory(str(SCHEMAS_DIR))
        cls.by_id = {obj.id: obj for obj in cls.objects}
        cls.rules = load_rules(registry_get=lambda oid: cls.by_id.get(oid))

    def test_exactly_ten_cde_objects_declared(self):
        governed = {
            obj.id for obj in self.objects
            if obj.is_masterdata_governed() and cde_fields(obj)
        }
        self.assertEqual(governed, set(CDE_OBJECTS))

    def test_each_cde_object_has_mastered_by_on_cde_fields(self):
        for oid, expected_fields in CDE_OBJECTS.items():
            obj = self.by_id[oid]
            cde = cde_fields(obj)
            self.assertEqual(sorted(cde), sorted(expected_fields), oid)
            self.assertIn('kind', profile_of(obj), oid)
            self.assertTrue(obj.mastered_by, oid)
            fields = {item.get('field') for item in obj.mastered_by}
            self.assertTrue(fields, oid)
            self.assertTrue(fields.issubset(set(cde)), oid)
            for item in obj.mastered_by:
                self.assertTrue(item.get('compose'), (oid, item))
                self.assertIn(item.get('on_conflict'),
                              ('reject', 'accept_with_flag', 'manual'))

    @staticmethod
    def _timestamp_field_ids(obj):
        """持久化时间戳字段（排除 audit_aspect 注入的 virtual updated_at）。"""
        result = set()
        for field in obj.fields:
            storage = getattr(field, 'storage', None)
            storage_value = getattr(storage, 'value', storage)
            if storage_value == 'virtual':
                continue
            if field.id in ('updated_at', 'modified_at', 'version'):
                result.add(field.id)
        return result

    def test_compose_executability_matches_timestamps(self):
        for oid in NO_TIMESTAMP_OBJECTS:
            obj = self.by_id[oid]
            field_ids = self._timestamp_field_ids(obj)
            self.assertFalse(field_ids, oid)
            for item in obj.mastered_by:
                self.assertEqual(item['compose'], ['tiebreaker_keep_local'],
                                 (oid, item))
                self.assertNotIn('most_recent', item['compose'])
        for oid in TIMESTAMP_OBJECTS:
            obj = self.by_id[oid]
            field_ids = self._timestamp_field_ids(obj)
            self.assertTrue(field_ids, oid)
            for item in obj.mastered_by:
                self.assertEqual(item['compose'],
                                 ['most_recent', 'tiebreaker_keep_local'],
                                 (oid, item))

    def test_dq_rule_file_per_cde_object_and_total(self):
        files = sorted(RULES_DIR.glob('*.yaml'))
        self.assertEqual(len(files), 19)
        for oid in CDE_OBJECTS:
            path = RULES_DIR / '{0}.yaml'.format(oid)
            self.assertTrue(path.is_file(), oid)
            payload = yaml.safe_load(path.read_text(encoding='utf-8'))
            self.assertEqual(payload.get('version'), 1)
            rule_objects = {rule.get('object') for rule in payload.get('rules') or []}
            self.assertEqual(rule_objects, {oid})

    def test_rules_are_loadable_and_complete(self):
        expected_total = 0
        for path in RULES_DIR.glob('*.yaml'):
            payload = yaml.safe_load(path.read_text(encoding='utf-8'))
            expected_total += len(payload.get('rules') or [])
        self.assertGreaterEqual(expected_total, 19)
        self.assertEqual(len(self.rules), expected_total)
        by_object = {}
        for rule in self.rules:
            by_object.setdefault(rule.object, []).append(rule)
            self.assertIn(rule.severity, ('error', 'warning'))

        for oid in CDE_OBJECTS:
            if oid == 'party':
                continue  # party.yaml 为既有规则文件，可能含闭集内其他只读检查
            payload = yaml.safe_load(
                (RULES_DIR / '{0}.yaml'.format(oid)).read_text(encoding='utf-8'))
            for rule in payload.get('rules') or []:
                self.assertEqual(rule.get('severity'), 'error', oid)
                self.assertIn(rule.get('check'), ('required', 'unique'), oid)

        item_rules = {rule.field for rule in by_object['item']}
        self.assertTrue({'code', 'name', 'base_uom'}.issubset(item_rules))
        reason_rules = [r for r in by_object['reason_code'] if r.check == 'unique']
        self.assertEqual(len(reason_rules), 1)
        self.assertEqual(reason_rules[0].params.get('group'), ['scope', 'code'])

    def test_parse_meta_object_rejects_invalid_profile(self):
        raw = yaml.safe_load(
            (SCHEMAS_DIR / 'party.yaml').read_text(encoding='utf-8'))
        bad = dict(raw)
        bad['master_data_profile'] = dict(raw['master_data_profile'])
        bad['master_data_profile']['kind'] = 'not-a-kind'
        with self.assertRaises(ValueError):
            parse_meta_object(bad, 'party.yaml')

        bad2 = dict(raw)
        bad2['master_data_profile'] = 'core'
        with self.assertRaises(ValueError):
            parse_meta_object(bad2, 'party.yaml')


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
