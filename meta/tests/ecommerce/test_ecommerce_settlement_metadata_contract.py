# ALLOW_RAW_SQL: 元数据契约测试在独立临时库直查 DDL/枚举/触发器（v592）
# -*- coding: utf-8 -*-
"""B2C 电商 P2 元数据/迁移契约测试（P2-T1）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.guard_registry import GUARDS
from meta.core.schema_generator import SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v592__ecommerce_after_sale_settlement as v592
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'

OBJECTS = {
    'channel_after_sale': 'channel_after_sales',
    'channel_settlement_bill': 'channel_settlement_bills',
    'channel_settlement_line': 'channel_settlement_lines',
}


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _yaml(object_id: str) -> dict:
    return yaml.safe_load(
        (SCHEMA_DIR / ('%s.yaml' % object_id)).read_text(encoding='utf-8'))


def _ddl_for(table: str) -> str:
    for sql in v592.TABLE_SQLS:
        if 'CREATE TABLE IF NOT EXISTS %s' % table in _norm(sql):
            return sql
    raise AssertionError(table)


def test_yaml_basic_declarations_and_guards():
    for object_id, table in OBJECTS.items():
        data = _yaml(object_id)
        assert data['id'] == object_id and data['table_name'] == table
        assert data['tenancy'] == 'tenant'
        assert data['org_scope']['mode'] == 'global'
        ui = data['ui_view_config']
        assert ui['skip_auto_menu'] is True
        assert ui.get('list') and ui.get('form') and ui.get('detail')
        for guard in data.get('guards', []):
            assert guard['name'] in GUARDS, guard['name']
    after_sale = _yaml('channel_after_sale')
    assert {g['name'] for g in after_sale['guards']} == {
        'channel_after_sale_mirror_fields_readonly',
        'channel_after_sale_amount_required',
    }
    bill = _yaml('channel_settlement_bill')
    assert bill['document']['state_field'] == 'status'
    assert {t['action'] for t in bill['transitions']} == {'confirm'}
    assert bill['rules'][0]['type'] == 'state_transition'
    assert bill['rules'][0]['action_ref'] == \
        'channel_settlement_bill:confirm'
    assert bill['field_policies'][0]['when'] == {'state': ['confirmed']}


def test_generated_ddl_matches_migration_and_snapshot():
    register_from_directory(get_yaml_schema_dir())
    from meta import get_meta_object
    generator = SchemaGenerator('sqlite')
    snapshot = _norm((SCHEMA_DIR / 'generated_schema.sql').read_text(
        encoding='utf-8'))
    for object_id, table in OBJECTS.items():
        meta_object = get_meta_object(object_id)
        assert meta_object is not None, object_id
        ddl = generator.generate_create_table(meta_object)
        assert any(_norm(sql) == _norm(ddl) for sql in v592.TABLE_SQLS), \
            'migration DDL drift: %s' % table
        assert _norm(ddl) in snapshot, 'generated_schema missing %s' % table
        for index_sql in generator.generate_create_index(meta_object):
            assert any(_norm(sql) == _norm(index_sql)
                       for sql in v592.INDEX_SQLS), index_sql
            assert _norm(index_sql) in snapshot, index_sql


def test_locked_enums_eight_groups_three_way_consistent():
    assert len(v592.NEW_ENUMS) == 8
    seed = {item[0]: [value[0] for value in item[3]]
            for item in v592.NEW_ENUMS}
    declared = {}
    for object_id, table in OBJECTS.items():
        data = _yaml(object_id)
        ddl = _norm(_ddl_for(table))
        for field in data.get('fields', []):
            values = field.get('enum_values')
            if not values:
                continue
            enum_id = ((field.get('value_help') or {}).get('source') or {}
                       ).get('enum_type_id')
            assert enum_id, field['id']
            declared[enum_id] = list(values)
            expected = '%s IN (%s)' % (
                field['db_column'],
                ', '.join("'%s'" % code for code in values))
            assert expected in ddl, expected
    assert set(declared) == set(seed)
    for enum_id, codes in declared.items():
        assert set(codes) == set(seed[enum_id]), enum_id
    for enum_id in seed:
        assert enum_id in {
            item[0] for item in v592.NEW_ENUMS if item[2] == 'locked'}


def test_permissions_and_unique_indexes():
    codes = {item[0] for item in v592.PERMISSION_SEED}
    assert len(codes) == 9
    yaml_codes = set()
    for object_id in OBJECTS:
        data = _yaml(object_id)
        yaml_codes.update((data.get('seeds') or {}).get('permissions') or [])
    assert codes == yaml_codes
    assert {
        'channel_after_sale:read', 'channel_after_sale:update',
        'channel_after_sale:sync', 'channel_after_sale:handle',
        'channel_settlement_bill:read', 'channel_settlement_bill:import',
        'channel_settlement_bill:match', 'channel_settlement_bill:confirm',
        'channel_settlement_line:read',
    } == codes
    joined = '\n'.join(v592.INDEX_SQLS)
    for name in (
            'uidx_cas_no ON channel_after_sales(tenant_id, shop_id, external_after_sale_no)',
            'idx_cas_order ON channel_after_sales(sales_order_id)',
            'idx_cas_status ON channel_after_sales(status, platform_deadline_at)',
            'idx_cas_arbitration ON channel_after_sales(arbitration_status)',
            'uidx_csb_no ON channel_settlement_bills(tenant_id, shop_id, bill_no)',
            'idx_csb_period ON channel_settlement_bills(period_start, period_end, status)',
            'uidx_csl_line ON channel_settlement_lines(tenant_id, bill_id, line_no)',
            'idx_csl_order ON channel_settlement_lines(external_order_no)',
            'idx_csl_sales_order ON channel_settlement_lines(sales_order_id)',
            'idx_csl_match ON channel_settlement_lines(match_status)'):
        assert name in joined, name


BASE_DDL = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT
);
CREATE TABLE enum_values (
    enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
    sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
    created_at TEXT, PRIMARY KEY (enum_type_id, code)
);
CREATE TABLE permissions (
    code TEXT PRIMARY KEY, name TEXT, resource_type TEXT, action TEXT
);
"""


def test_migration_idempotent_triggers_verify_and_rollback(tmp_path):
    conn = new_compat_conn('ecom_v592.db', tmp_path=tmp_path)
    try:
        conn.executescript(BASE_DDL)
        conn.commit()
        assert v592.migrate_conn(conn) is True
        conn.commit()
        assert v592.verify_conn(conn) is True
        assert v592.migrate_conn(conn) is True  # 幂等重跑
        conn.commit()
        assert v592.verify_conn(conn) is True
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 9
        enum_values = conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        assert enum_values == len(sum((item[3] for item in v592.NEW_ENUMS), ()))

        # 售后唯一键
        conn.execute(
            "INSERT INTO channel_after_sales (shop_id, external_after_sale_no, "
            "external_order_no, after_sale_type, status, arbitration_status, "
            "logistics_intercept_status, tenant_id) VALUES "
            "(1, 'AS-1', 'O-1', 'refund_only', 'received', 'none', 'none', 1)")
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO channel_after_sales (shop_id, external_after_sale_no, "
                "external_order_no, after_sale_type, status, arbitration_status, "
                "logistics_intercept_status, tenant_id) VALUES "
                "(1, 'AS-1', 'O-1', 'refund_only', 'received', 'none', 'none', 1)")
        conn.rollback()

        # 账单 confirmed 只读触发器
        conn.execute(
            "INSERT INTO channel_settlement_bills (shop_id, bill_no, bill_type, "
            "currency_code, total_amount, import_batch_no, status, tenant_id) "
            "VALUES (1, 'B-1', 'settlement', 'CNY', 100, 'BATCH-1', 'matched', 1)")
        bill_id = conn.execute(
            "SELECT id FROM channel_settlement_bills WHERE bill_no='B-1'"
        ).fetchone()[0]
        conn.commit()
        conn.execute(
            "UPDATE channel_settlement_bills SET status = 'confirmed' WHERE id = ?",
            (bill_id,))
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError, match='immutable'):
            conn.execute(
                "UPDATE channel_settlement_bills SET total_amount = 999 WHERE id = ?",
                (bill_id,))
        conn.rollback()
        with pytest.raises(sqlite3.DatabaseError, match='immutable'):
            conn.execute(
                "DELETE FROM channel_settlement_bills WHERE id = ?", (bill_id,))
        conn.rollback()

        # 账单行唯一键 (bill_id, line_no)
        conn.execute(
            "INSERT INTO channel_settlement_lines (bill_id, line_no, line_type, "
            "amount, match_status, tenant_id) VALUES "
            "(?, 1, 'order_income', 50, 'unmatched', 1)", (bill_id,))
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO channel_settlement_lines (bill_id, line_no, line_type, "
                "amount, match_status, tenant_id) VALUES "
                "(?, 1, 'order_income', 50, 'unmatched', 1)", (bill_id,))
        conn.rollback()

        assert v592.rollback_conn(conn) is True
        conn.commit()
        for table in OBJECTS.values():
            assert not conn.schema_has_table(table), table
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
    finally:
        conn.close()
