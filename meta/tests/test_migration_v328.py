# -*- coding: utf-8 -*-
"""v328 客户寄售核心迁移测试（幂等 + 终态一致）。

依据: docs/specs/spec-customer-consignment-2026-11-21.md §12 / §19.3 / T11

覆盖: 3 张表（含 tenant_id）/ 5 个单据类型（document_role）/
      CCC 序列与 CCC_STD 绑定 / 取价参数 / 2 个动作权限码 /
      type_definitions 无 document_role 列时跳过写入。
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

pytestmark = pytest.mark.unit

from meta.migrations import v328__customer_consignment_core as migration  # noqa: E402

TYPE_SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    document_role TEXT,
    default_type_id INTEGER,
    number_sequence_id INTEGER,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
"""

OTHER_SCHEMA = """
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT 'sales',
    value_type TEXT NOT NULL DEFAULT 'string',
    target_bo TEXT,
    default_value TEXT,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
"""


def _make_db(tmp_path, type_schema=None):
    db = tmp_path / 'customer_consignment.db'
    conn = sqlite3.connect(str(db))
    conn.executescript((type_schema or TYPE_SCHEMA) + OTHER_SCHEMA)
    conn.commit()
    conn.close()
    return db


def _snapshot(db):
    conn = sqlite3.connect(str(db))
    try:
        def count(sql):
            return conn.execute(sql).fetchone()[0]
        return {
            'tables': count(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name LIKE 'customer_consignment%'"),
            'types': count('SELECT COUNT(*) FROM type_definitions'),
            'seqs': count('SELECT COUNT(*) FROM number_sequences'),
            'bindings': count(
                'SELECT COUNT(*) FROM type_definitions '
                'WHERE number_sequence_id IS NOT NULL'),
            'params': count(
                'SELECT COUNT(*) FROM control_parameter_defs '
                "WHERE code = 'inventory.customer_consignment_price_source'"),
            'perms': count('SELECT COUNT(*) FROM permissions'),
        }
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    first = _snapshot(db)
    assert migration.migrate(db) is True
    second = _snapshot(db)

    assert first == second
    assert first['tables'] == 3
    assert first['types'] == 5
    assert first['seqs'] == 1
    assert first['bindings'] == 1
    assert first['params'] == 1
    assert first['perms'] == 2
    assert migration.verify(db) is True


def test_tables_have_tenant_id(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        for table in ('customer_consignment_sites',
                      'customer_consignment_consumptions',
                      'customer_consignment_consumption_lines'):
            cols = {row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table)}
            assert 'tenant_id' in cols, '%s 缺 tenant_id' % table
    finally:
        conn.close()


def test_type_seeds_and_document_role(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        rows = {
            row[0]: row[1:]
            for row in conn.execute(
                'SELECT code, scope_bo, document_category, document_role '
                'FROM type_definitions')
        }
    finally:
        conn.close()
    assert rows['TO_CONSIGN_FILL'] == (
        'transfer_order', 'consignment', 'consignment_fill')
    assert rows['TO_CONSIGN_PICKUP'] == (
        'transfer_order', 'consignment', 'consignment_pickup')
    assert rows['TRS_CONSIGN'] == (
        'transfer_shipment', 'consignment', 'consignment_transfer')
    assert rows['CCC_STD'] == (
        'customer_consignment_consumption', 'standard', 'consumption')
    assert rows['RS_CONSIGN'] == (
        'return_shipment', 'return', 'consignment_return')


def test_sequence_param_permission_and_binding(tmp_path):
    db = _make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        seq = conn.execute(
            "SELECT pattern, date_field FROM number_sequences "
            "WHERE code = 'CCC'").fetchone()
        binding = conn.execute(
            "SELECT s.code FROM type_definitions t "
            "JOIN number_sequences s ON s.id = t.number_sequence_id "
            "WHERE t.code = 'CCC_STD'").fetchone()
        param = conn.execute(
            "SELECT default_value FROM control_parameter_defs "
            "WHERE code = 'inventory.customer_consignment_price_source'"
        ).fetchone()
        perms = {row[0] for row in conn.execute(
            "SELECT code FROM permissions "
            "WHERE code LIKE 'customer_consignment_consumption:%'")}
    finally:
        conn.close()
    assert seq == ('CCC-{DATE:yyyymm}-{SEQ:6}', 'consumption_date')
    assert binding == ('CCC',)
    assert param == ('rate_record,price_list',)
    assert perms == {
        'customer_consignment_consumption:confirm',
        'customer_consignment_consumption:reverse',
    }


def test_doc_flow_rule_upsert(tmp_path):
    """存在 doc_flow_rule 表时播种消耗行 → 发票行规则；重复执行保持幂等。"""
    from meta.migrations.v214__doc_flow_shipment_issue_rule import RULE_TABLE_DDL
    db = _make_db(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.executescript(RULE_TABLE_DDL)
    conn.commit()
    conn.close()

    assert migration.migrate(db) is True
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        rows = conn.execute(
            'SELECT source_bo, target_bo, source_qty_field, target_qty_field, '
            'pool, status FROM doc_flow_rule WHERE rule_id = ?',
            (migration.RULE[0],)).fetchall()
        count = conn.execute(
            'SELECT COUNT(*) FROM doc_flow_rule WHERE rule_id = ?',
            (migration.RULE[0],)).fetchone()[0]
    finally:
        conn.close()
    assert count == 1
    assert rows[0] == (
        'customer_consignment_consumption_line', 'customer_invoice_line',
        'qty', 'qty', 'billing', 'active')
    assert migration.verify(db) is True


def test_migrate_without_document_role_column(tmp_path):
    """type_definitions 无 document_role 列时只写其余列，不 ALTER 核心表。"""
    legacy_type_schema = """
    CREATE TABLE type_definitions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL,
        name TEXT,
        scope_bo TEXT,
        level TEXT,
        document_category TEXT,
        default_type_id INTEGER,
        number_sequence_id INTEGER,
        status TEXT DEFAULT 'active',
        description TEXT,
        created_at TEXT,
        tenant_id INTEGER DEFAULT 1
    );
    """
    db = _make_db(tmp_path, type_schema=legacy_type_schema)
    assert migration.migrate(db) is True
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(type_definitions)')}
        count = conn.execute('SELECT COUNT(*) FROM type_definitions').fetchone()[0]
    finally:
        conn.close()
    assert 'document_role' not in cols
    assert count == 5
    assert migration.verify(db) is True
