# ALLOW_RAW_SQL: 迁移用例在临时库自建迁移前最小旧表
# -*- coding: utf-8 -*-
"""v603 迁移测试：财务费控 P0 8 表 + 31 枚举 + 45 权限 + 4 菜单 + 种子。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §10.1 / §12
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v603__finance_expense_control_metadata as v603

_OLD_DDL = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT,
    sort_order INTEGER, is_active INTEGER, is_system INTEGER, created_at TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, required_permissions TEXT,
    parent_menu TEXT, icon TEXT, description TEXT, sort_order INTEGER,
    is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER);
CREATE TABLE menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, parent_menu TEXT, icon TEXT,
    sort_order INTEGER, is_active INTEGER);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_by TEXT, updated_by TEXT,
    code TEXT, name TEXT, domain TEXT, value_type TEXT, enum_type_id TEXT,
    target_bo TEXT, default_value TEXT, description TEXT, status TEXT,
    created_at TEXT, updated_at TEXT,
    tolerance_direction TEXT, tolerance_basis TEXT, tenant_id INTEGER, uid TEXT);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE, name TEXT, pattern TEXT, scope_fields TEXT,
    date_field TEXT, start_value INTEGER, on_exhaust TEXT, preview TEXT,
    status TEXT, description TEXT, created_at TEXT);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, scope_bo TEXT, level TEXT, is_default INTEGER,
    number_sequence_id INTEGER, document_category TEXT, status TEXT,
    sort_order INTEGER, description TEXT, tenant_id INTEGER, created_at TEXT);
"""


def _db(tmp_path):
    path = tmp_path / 'expense_v603.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_OLD_DDL)
    conn.commit()
    conn.close()
    return str(path)


def test_migrate_verify_and_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v603.migrate(path) is True
    assert v603.verify(path) is True

    conn = sqlite3.connect(path)
    try:
        for table in v603.TABLE_NAMES:
            assert conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
        # 重复执行幂等
        assert v603.migrate_conn(conn) is True
        conn.commit()
    finally:
        conn.close()

    assert v603.verify(path) is True

    conn = sqlite3.connect(path)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code='expense_claim:submit'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='expense_claim_status'"
        ).fetchone()[0] == 12
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE parent_menu='finance-resource-master'"
        ).fetchone()[0] == len(v603.MENUS)
        assert conn.execute(
            "SELECT COUNT(*) FROM expense_categories WHERE tenant_id=1"
        ).fetchone()[0] == len(v603.DEFAULT_CATEGORIES)
        assert conn.execute(
            "SELECT COUNT(*) FROM type_definitions WHERE scope_bo='expense_claim'"
        ).fetchone()[0] == 5
        assert conn.execute(
            "SELECT COUNT(*) FROM type_definitions WHERE scope_bo='expense_request'"
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT COUNT(*) FROM type_definitions WHERE scope_bo='expense_advance'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM control_parameter_defs WHERE code LIKE 'expense_%'"
        ).fetchone()[0] == len(v603.CONTROL_PARAMETERS)
    finally:
        conn.close()


def test_rollback_on_empty_db(tmp_path):
    path = _db(tmp_path)
    assert v603.migrate(path) is True
    # 种子默认类别会让表非空：先清空业务表模拟「空库」语义
    conn = sqlite3.connect(path)
    conn.execute('DELETE FROM expense_categories')
    conn.commit()
    conn.close()
    assert v603.rollback(path) is True

    conn = sqlite3.connect(path)
    try:
        for table in v603.TABLE_NAMES:
            assert not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='expense-my-claims'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code='expense_claim:submit'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM type_definitions WHERE scope_bo='expense_claim'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_rollback_refuses_when_business_data_exists(tmp_path):
    path = _db(tmp_path)
    assert v603.migrate(path) is True
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO expense_claims (claim_no, requester_employee_id, org_id, "
        "currency_id) VALUES ('EXP-202612-00001', 1, 1, 1)")
    conn.commit()
    conn.close()
    assert v603.rollback(path) is False
    conn = sqlite3.connect(path)
    try:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='expense_claims'"
        ).fetchone()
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
