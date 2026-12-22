# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# ALLOW_RAW_SQL: 内存 SQLite 夹具验证主数据硬/弱键校验入口，不触碰真实库
# -*- coding: utf-8 -*-
"""[EM-P1-6] 保存/导入校验入口统一：硬键拒绝、弱键仅提示不阻断。

依据：docs/specs/spec-masterdata-enterprise-followup-2026-12-18 §3.2 EM-P1-6。
"""
from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path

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


class MasterDataValidationTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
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


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
