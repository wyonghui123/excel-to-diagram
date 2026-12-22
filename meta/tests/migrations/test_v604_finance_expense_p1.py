# ALLOW_RAW_SQL: 迁移用例在临时库自建迁移前最小旧表
# -*- coding: utf-8 -*-
"""v604 迁移测试：财务费控 P1 7 表 + 枚举 + 35 权限 + 菜单 + 3 控制参数 + 扩列。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §10.1 / §12
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v604__finance_expense_p1_metadata as v604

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
CREATE TABLE expense_claims (
    id INTEGER PRIMARY KEY, claim_no TEXT, requester_employee_id INTEGER,
    org_id INTEGER, currency_id INTEGER, status TEXT, tenant_id INTEGER DEFAULT 1);
"""


def _db(tmp_path):
    path = tmp_path / 'expense_v604.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_OLD_DDL)
    conn.commit()
    conn.close()
    return str(path)


def test_migrate_verify_and_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v604.migrate(path) is True
    assert v604.verify(path) is True

    conn = sqlite3.connect(path)
    try:
        for table in v604.TABLE_NAMES:
            assert conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
        # 旧库扩列：expense_claims.request_id
        columns = {row[1] for row in conn.execute('PRAGMA table_info(expense_claims)')}
        assert 'request_id' in columns
        # 重复执行幂等
        assert v604.migrate_conn(conn) is True
        conn.commit()
    finally:
        conn.close()
    assert v604.verify(path) is True

    conn = sqlite3.connect(path)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code='expense_budget:create'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code='expense_advance:pay'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='expense_corporate_card_status'"
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='expense-budgets'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='expense-budgets' "
            "AND parent_menu='finance-resource-master'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM control_parameter_defs WHERE code LIKE 'expense_%'"
        ).fetchone()[0] == len(v604.CONTROL_PARAMETERS)
    finally:
        conn.close()


def test_rollback_on_empty_db(tmp_path):
    path = _db(tmp_path)
    assert v604.migrate(path) is True
    assert v604.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        for table in v604.TABLE_NAMES:
            assert not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='expense-budgets'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code='expense_budget:create'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM control_parameter_defs WHERE code='expense_budget_default_severity'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_rollback_refuses_when_business_data_exists(tmp_path):
    path = _db(tmp_path)
    assert v604.migrate(path) is True
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO expense_budgets (budget_code, name, budget_type, "
        "period_start, period_end, currency_id, budget_amount) "
        "VALUES ('B2026', '预算', 'global', '2026-01-01', '2026-12-31', 1, 1000)")
    conn.commit()
    conn.close()
    assert v604.rollback(path) is False
    conn = sqlite3.connect(path)
    try:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='expense_budgets'"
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
