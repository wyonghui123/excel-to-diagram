# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试需直接执行 DDL/种子 SQL 并验证迁移入口行为
# ALLOW_SQLITE_SYNTAX: 迁移测试用 SQLite AUTOINCREMENT DDL 构造旧结构，经兼容连接翻译到 PG
"""v205 库存段铺底迁移测试（INV-2 S1）。

覆盖：段列 / 两新表 / 余额唯一键重建 / items 四列 / 5 枚举 / 5 权限 /
2 菜单 / 5 参数 / RSV 序列；存量回填 owned；幂等重跑；verify；rollback 拒绝。
"""

import importlib

import pytest

from meta.migrations._migration_schema import (
    has_table,
    index_names,
    table_columns,
)
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

_V201 = importlib.import_module('meta.migrations.v201__inventory_foundation')
_MIGRATION = importlib.import_module(
    'meta.migrations.v205__inventory_segment_reservation')

_SCHEMA = """
CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT,
    name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER,
    is_system INTEGER, created_at TEXT
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
    name TEXT, resource_type TEXT, action TEXT
);
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER DEFAULT 1
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, permission_set_id INTEGER,
    permission_code TEXT, permission_id INTEGER, granted INTEGER,
    created_at TEXT
);
CREATE TABLE menus (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    page_type TEXT, object_types TEXT, primary_object_type TEXT,
    bo_bindings TEXT, required_permissions TEXT, parent_menu TEXT,
    icon TEXT, color TEXT, description TEXT, sort_order INTEGER,
    is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER
);
CREATE TABLE menu_permissions (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, required_any_permission INTEGER,
    parent_menu TEXT, icon TEXT, sort_order INTEGER, is_active INTEGER,
    data_permission_hint TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
    domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT,
    status TEXT, description TEXT, created_at TEXT
);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
    pattern TEXT, scope_fields TEXT, date_field TEXT, start_value INTEGER,
    on_exhaust TEXT, preview TEXT, status TEXT, description TEXT,
    created_at TEXT
);
"""


def _build_db(tmp_path):
    conn = new_compat_conn('inv205.db', tmp_path=tmp_path)
    conn.executescript(_SCHEMA)
    for _table, sql in _V201.TABLES:
        conn.execute(sql)
    for _name, _table, sql in _V201.INDEXES:
        conn.execute(sql)
    conn.executescript("""
        INSERT INTO items (id, code) VALUES (900, 'ITM-900');
        INSERT INTO permission_sets (id, code, is_active)
            VALUES (1, 'admin', 1), (2, 'default', 1);
        INSERT INTO menus (menu_code, menu_name, menu_path, sort_order,
                           parent_menu, is_active, show_in_sidebar,
                           auto_generated)
            VALUES ('procurement', '采购', '/procurement', 5, '', 1, 1, 0);
        INSERT INTO inventory_transaction_types (
            code, name, category, direction, affects_on_hand, status,
            sort_order, description, created_at)
        VALUES ('OPENING', '期初库存导入', 'adjustment', 'in', 1, 'active',
                40, '期初', '2026-10-01');
        INSERT INTO inventory_transactions (
            transaction_no, transaction_type_id, transaction_date, org_id,
            location_id, item_id, uom_id, qty, base_qty, direction,
            stock_status, source_doc_type, source_doc_id, source_line_id,
            source_event_key)
        SELECT 'INV-OLD-1', id, '2026-10-01', 1, 7, 900, 1, 5, 5, 'in',
               'unrestricted', 'opening', 1, 1, 'evt-old'
        FROM inventory_transaction_types WHERE code = 'OPENING';
        INSERT INTO inventory_balances (
            org_id, location_id, item_id, batch_id, stock_status,
            qty_on_hand, qty_reserved)
        VALUES (1, 7, 900, 0, 'unrestricted', 5, 0);
    """)
    conn.commit()
    return conn


@pytest.fixture
def conn(tmp_path):
    connection = _build_db(tmp_path)
    try:
        yield connection
    finally:
        connection.close()


def _rows(conn, sql, params=()):
    return conn.query(sql, params)


def _columns(conn, table):
    return set(table_columns(conn, table))


def _indexes(conn):
    names = set()
    tables = ['inventory_transactions', 'inventory_balances']
    tables += [table for table, _sql in _MIGRATION.TABLES]
    for table in tables:
        if has_table(conn, table):
            names.update(index_names(conn, table))
    return names


def _migrate(conn):
    assert _MIGRATION.migrate_conn(conn) is True
    conn.commit()


def test_migration_applies(conn):
    _migrate(conn)

    for table in ('inventory_transactions', 'inventory_balances'):
        assert set(_MIGRATION.SEGMENT_COL_NAMES) <= _columns(conn, table)
    for col in ('so_segment_enabled', 'consignment_enabled',
                'hard_peg_default', 'valuation_relevant'):
        assert col in _columns(conn, 'items')

    indexes = _indexes(conn)
    assert _MIGRATION.NEW_BALANCE_INDEX in indexes
    assert _MIGRATION.OLD_BALANCE_INDEX not in indexes
    for name, _table, _sql in _MIGRATION.INDEXES:
        assert name in indexes
    for table, _sql in _MIGRATION.TABLES:
        assert _columns(conn, table)


def test_backfill_owned_and_zero_sentinels(conn):
    _migrate(conn)

    tx = _rows(conn, 'SELECT * FROM inventory_transactions')[0]
    bal = _rows(conn, 'SELECT * FROM inventory_balances')[0]
    for row in (tx, bal):
        assert row['stock_segment_type'] == 'owned'
        for col in ('project_id', 'project_task_id',
                    'sales_order_line_id', 'owner_party_id'):
            assert row[col] == 0
    assert bal['qty_on_hand'] == 5
    assert _rows(conn, 'SELECT COUNT(*) AS n FROM inventory_balances')[0]['n'] == 1


def test_segment_schema_seeds(conn):
    _migrate(conn)

    for type_id, _name, _desc, values in _MIGRATION.ENUM_SEEDS:
        assert _rows(conn, 'SELECT id FROM enum_types WHERE id=?',
                     (type_id,))
        codes = {row['code'] for row in _rows(
            conn, 'SELECT code FROM enum_values WHERE enum_type_id=?',
            (type_id,))}
        assert {code for code, _n, _e in values} == codes

    for code, *_ in _MIGRATION.PERMISSIONS:
        assert _rows(conn, 'SELECT id FROM permissions WHERE code=?', (code,))
    for menu in _MIGRATION.MENUS:
        row = _rows(conn, 'SELECT parent_menu FROM menus WHERE menu_code=?',
                    (menu['menu_code'],))[0]
        assert row['parent_menu'] == 'procurement'
    for code, _name, _vt, default, _target, _desc in _MIGRATION.PARAM_DEFS:
        row = _rows(conn, 'SELECT default_value FROM control_parameter_defs '
                          'WHERE code=?', (code,))[0]
        assert row['default_value'] == default
    assert _rows(conn, 'SELECT code FROM number_sequences WHERE code=?',
                 (_MIGRATION.NUMBER_SEQUENCE[0],))


def test_migration_is_idempotent(conn):
    _migrate(conn)
    _migrate(conn)
    counts = {
        'permissions': _rows(conn, 'SELECT COUNT(*) AS n FROM permissions '
                                   'WHERE code LIKE ?', ('inventory_reservation:%',))[0]['n'],
        'menus': _rows(conn, 'SELECT COUNT(*) AS n FROM menus WHERE menu_code IN '
                             "('inventory-reservation-list', "
                             "'demand-trace-link-list')")[0]['n'],
        'params': _rows(conn, 'SELECT COUNT(*) AS n FROM control_parameter_defs')[0]['n'],
    }
    assert counts == {'permissions': 4, 'menus': 2, 'params': 5}


def test_verify_passes(conn):
    _migrate(conn)
    assert _MIGRATION.verify_conn(conn) is True


def test_rollback_refuses_non_owned(conn):
    _migrate(conn)

    conn.execute("INSERT INTO inventory_balances (org_id, location_id, item_id, "
                 "batch_id, stock_status, qty_on_hand, qty_reserved, "
                 "stock_segment_type, project_id, project_task_id) "
                 "VALUES (1, 7, 900, 0, 'unrestricted', 1, 0, 'project_task', 1, 9)")
    conn.commit()

    assert _MIGRATION.rollback_conn(conn) is False
    assert has_table(conn, 'inventory_reservations')
    assert _MIGRATION.NEW_BALANCE_INDEX in _indexes(conn)


def test_rollback_cleans_when_all_owned(conn):
    _migrate(conn)
    assert _MIGRATION.rollback_conn(conn) is True
    conn.commit()

    indexes = _indexes(conn)
    assert _MIGRATION.NEW_BALANCE_INDEX not in indexes
    assert _MIGRATION.OLD_BALANCE_INDEX in indexes
    assert not has_table(conn, 'inventory_reservations')
    assert not has_table(conn, 'demand_trace_links')
