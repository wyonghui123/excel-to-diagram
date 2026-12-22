# ALLOW_RAW_SQL: 迁移用例在临时库自建迁移前最小旧表，验证 v625 建表/ALTER/菜单/权限/回填。
# -*- coding: utf-8 -*-
"""v625 迁移测试：SCM 销售相关主数据 P1（供应商物料信息 + items 采购单位）。

依据: docs/specs/spec-scm-sales-master-data-2026-12-19.md §3.3 / §3.4
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v625__scm_sales_master_data_p1 as v625

_BASE_DDL = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    base_uom INTEGER,
    sales_uom INTEGER
);
CREATE TABLE rate_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(200) NOT NULL,
    party_id INTEGER,
    scope_bo VARCHAR(200) NOT NULL DEFAULT 'sales_order',
    supplier_party_id INTEGER
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE, name TEXT
);
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL, name TEXT,
    is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL,
    granted INTEGER NOT NULL DEFAULT 1,
    created_at TEXT
);
CREATE TABLE permission_set_menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    menu_code TEXT NOT NULL,
    created_at TEXT
);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, required_permissions TEXT,
    parent_menu TEXT, icon TEXT, color TEXT, description TEXT,
    sort_order INTEGER, is_active INTEGER, show_in_sidebar INTEGER,
    auto_generated INTEGER
);
CREATE TABLE menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, parent_menu TEXT, icon TEXT,
    sort_order INTEGER, is_active INTEGER
);
"""


def _make_db(tmp_path):
    path = tmp_path / 'scm_p1_v625.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_BASE_DDL)
    conn.execute(
        "INSERT INTO permission_sets (id, code, name, is_active, is_system) "
        "VALUES (1, 'admin', '系统管理员', 1, 1)")
    conn.commit()
    conn.close()
    return str(path)


def _conn(path):
    return sqlite3.connect(path)


def test_migrate_verify_table_columns_indexes(tmp_path):
    path = _make_db(tmp_path)
    assert v625.migrate(path) is True
    assert v625.verify(path) is True
    conn = _conn(path)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'supplier_item_infos' in tables
        cols = {r[1] for r in conn.execute(
            'PRAGMA table_info(supplier_item_infos)')}
        assert set(v625._REQUIRED_TABLE_COLUMNS) <= cols
        assert 'tenant_id' in cols
        assert 'supplier_part_no' not in cols

        indexes = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='supplier_item_infos'")}
        assert set(v625._REQUIRED_INDEXES) <= indexes

        item_cols = {r[1] for r in conn.execute('PRAGMA table_info(items)')}
        assert 'purchase_uom_id' in item_cols
        # D4：多作用域计划参数不落 items 物理列
        assert 'lead_time_days' not in item_cols
        assert 'safety_stock_qty' not in item_cols
        # 不预置业务数据
        assert conn.execute(
            'SELECT COUNT(*) FROM supplier_item_infos').fetchone()[0] == 0
    finally:
        conn.close()


def test_menus_permissions_grants_and_idempotency(tmp_path):
    path = _make_db(tmp_path)
    assert v625.migrate(path) is True
    assert v625.migrate(path) is True
    assert v625.verify(path) is True
    conn = _conn(path)
    try:
        menus = {r[0]: (r[1], r[2]) for r in conn.execute(
            'SELECT menu_code, parent_menu, is_active FROM menus')}
        assert set(menus) == {'supplier-item-info-list'}
        parent, active = menus['supplier-item-info-list']
        assert parent == 'procurement'
        assert active == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM menu_permissions').fetchone()[0] == 1

        codes = {r[0] for r in conn.execute('SELECT code FROM permissions')}
        assert set(v625.ALL_CODES) <= codes
        # 重复 migrate 不翻倍
        assert conn.execute(
            'SELECT COUNT(*) FROM permissions WHERE code IN (%s)'
            % ', '.join('?' for _ in v625.ALL_CODES), v625.ALL_CODES
        ).fetchone()[0] == len(v625.ALL_CODES)

        grants = {r[0] for r in conn.execute(
            'SELECT p.code FROM permission_set_permissions sp '
            'JOIN permissions p ON p.id = sp.permission_id '
            'WHERE sp.permission_set_id = 1 AND sp.granted = 1')}
        assert set(v625.ALL_CODES) <= grants
        menu_grants = {r[0] for r in conn.execute(
            'SELECT menu_code FROM permission_set_menu_permissions '
            'WHERE permission_set_id = 1')}
        assert menu_grants == {'supplier-item-info-list'}
    finally:
        conn.close()


def test_menu_codes_registered_in_migration_owned():
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS
    expected = {row['menu_code'] for row in v625.MENUS}
    assert expected <= set(MIGRATION_OWNED_MENUS)


def test_rate_table_supplier_backfill_idempotent(tmp_path):
    path = _make_db(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO rate_tables (id, code, party_id, scope_bo, supplier_party_id) "
        "VALUES (1, 'PL_PO_EMPTY', 501, 'purchase_order', NULL)")
    conn.execute(
        "INSERT INTO rate_tables (id, code, party_id, scope_bo, supplier_party_id) "
        "VALUES (2, 'PL_PO_SET', 502, 'purchase_order', 602)")
    conn.execute(
        "INSERT INTO rate_tables (id, code, party_id, scope_bo, supplier_party_id) "
        "VALUES (3, 'PL_SO', 503, 'sales_order', NULL)")
    conn.execute(
        "INSERT INTO rate_tables (id, code, party_id, scope_bo, supplier_party_id) "
        "VALUES (4, 'PL_PO_NO_PARTY', NULL, 'purchase_order', NULL)")
    conn.commit()
    conn.close()

    assert v625.migrate(path) is True
    assert v625.migrate(path) is True
    conn = _conn(path)
    try:
        rows = dict(conn.execute(
            'SELECT id, supplier_party_id FROM rate_tables'))
        assert rows[1] == 501   # 采购 scope + 空 → 以 party_id 回填
        assert rows[2] == 602   # 已有值不动
        assert rows[3] is None  # 销售 scope 不回填
        assert rows[4] is None  # 无 party_id 不回填
    finally:
        conn.close()


def test_rollback_removes_objects(tmp_path):
    path = _make_db(tmp_path)
    assert v625.migrate(path) is True
    assert v625.rollback(path) is True
    conn = _conn(path)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'supplier_item_infos' not in tables
        item_cols = {r[1] for r in conn.execute('PRAGMA table_info(items)')}
        assert 'purchase_uom_id' not in item_cols
        assert conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM permission_set_permissions').fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM permission_set_menu_permissions').fetchone()[0] == 0
    finally:
        conn.close()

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
