# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 内存 SQLite 夹具验证主数据硬/弱键校验入口，不触碰真实库
# ALLOW_SQLITE_SYNTAX: 夹具通过 new_compat_conn 翻译 SQLite DDL 到 PG，双后端已验证
# -*- coding: utf-8 -*-
"""[EM-P1-6] 保存/导入校验入口统一：硬键拒绝、弱键仅提示不阻断。

依据：docs/specs/spec-masterdata-enterprise-followup-2026-12-18 §3.2 EM-P1-6。
"""
from __future__ import annotations

import unittest
from pathlib import Path

import pytest

from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)

from meta.core import yaml_compat as yaml
from meta.core.master_data import check_duplicates
from meta.core.metadata_driven_validator import MetadataDrivenValidator
from meta.core.yaml_loader import parse_meta_object

ROOT = Path(__file__).resolve().parents[2]

_RAW = {
    'id': 'item',
    'name': '物料',
    'table_name': 'items',
    'fields': [
        {'id': 'id', 'name': 'ID', 'type': 'integer', 'db_column': 'id',
         'primary_key': True},
        {'id': 'code', 'name': '编码', 'type': 'string', 'db_column': 'code',
         'required': True, 'unique': True,
         'semantics': {'business_key': True, 'cde': True}},
        {'id': 'name', 'name': '名称', 'type': 'string', 'db_column': 'name',
         'required': True, 'semantics': {'cde': True}},
    ],
    'alternative_keys': [
        {'id': 'code', 'fields': ['code']},
        {'id': 'name_lookup', 'fields': ['name'], 'unique': False, 'lookup': True},
    ],
}


class _SqliteQueryAdapter:
    """给只读查重（check_duplicates）提供 DataSource.query 形态。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, tuple(params or []))
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, tuple(params or []))


class MasterDataValidationTest(unittest.TestCase):
    def setUp(self):
        self.conn = new_compat_conn('masterdata_enterprise.db')
        self.conn.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT)')
        self.conn.execute("INSERT INTO items (id, code, name) VALUES (1, 'A', '甲')")
        self.conn.commit()
        self.meta = parse_meta_object(dict(_RAW), '_test_item.yaml')
        self.validator = MetadataDrivenValidator(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_hard_key_duplicate_is_rejected_by_shared_validator(self):
        errors = self.validator.validate_create(
            self.meta, {'code': 'A', 'name': '乙'})
        self.assertTrue(errors)
        rules = {getattr(detail, 'rule', '') for detail in errors}
        self.assertTrue(
            rules & {'unique', 'alternative_key_duplicate', 'business_key_composite'},
            rules)

    def test_valid_row_passes(self):
        errors = self.validator.validate_create(
            self.meta, {'code': 'B', 'name': '乙'})
        self.assertEqual(errors, [])

    def test_check_duplicates_blocks_strong_and_advisory_warn_weak(self):
        adapter = _SqliteQueryAdapter(self.conn)
        strong = check_duplicates(
            self.meta, {'code': 'A', 'name': '全新'},
            data_source=adapter)
        self.assertEqual(strong.decision, 'block')
        self.assertTrue(strong.hits)
        self.assertEqual(strong.hits[0].key_type, 'strong')

        # 弱键（lookup）仅 warn、可覆盖，不阻断写入
        weak = check_duplicates(
            self.meta, {'code': 'C', 'name': '甲'},
            data_source=adapter)
        self.assertEqual(weak.decision, 'warn')
        self.assertEqual(weak.hits[0].key_type, 'weak')
        self.assertTrue(weak.overridable)
        errors = self.validator.validate_create(
            self.meta, {'code': 'C', 'name': '甲'})
        self.assertEqual(errors, [])

        clear = check_duplicates(
            self.meta, {'code': 'D', 'name': '丁'},
            data_source=adapter)
        self.assertEqual(clear.decision, 'clear')

    def test_import_path_routes_through_same_manage_service(self):
        # BO 保存与导入都走 manage_service.create/update → action_executor →
        # MetadataDrivenValidator + business_key_resolver，不得有第二套硬键校验/直写 SQL。
        import_dir = ROOT / 'meta' / 'services' / 'import_export'
        for path in import_dir.glob('*.py'):
            source = path.read_text(encoding='utf-8')
            self.assertNotIn('INSERT INTO', source, str(path))
        sheet = (import_dir / 'import_sheet_mixin.py').read_text(encoding='utf-8')
        self.assertIn('self.manage_service.create', sheet)

    def test_inventory_balance_is_fact_not_master_data(self):
        raw = yaml.safe_load(
            (ROOT / 'meta' / 'schemas' / 'inventory_balance.yaml')
            .read_text(encoding='utf-8'))
        self.assertEqual(raw['semantics']['category'], 'fact')
        self.assertNotIn('master_data_profile', raw)


if __name__ == '__main__':
    unittest.main()
