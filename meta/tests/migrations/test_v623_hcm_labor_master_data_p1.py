# ALLOW_RAW_SQL: 迁移用例在临时库自建迁移前最小旧表，验证 v623 建表/ALTER/枚举/菜单/权限。
# -*- coding: utf-8 -*-
"""v623 迁移测试：HCM 劳动力主数据 P1（资格条件 + 时间录入码 + 计划分型 + 维度）。

依据: docs/specs/spec-hcm-labor-p1-implementation-2026-12-19.md §2–§3
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v623__hcm_labor_master_data_p1 as v623

_BASE_DDL = """
CREATE TABLE absence_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL DEFAULT '计划',
    absence_type_id INTEGER NOT NULL,
    accrual_rule_id INTEGER,
    ceiling REAL,
    carryover_limit REAL,
    carryover_expire_month INTEGER,
    negative_limit REAL NOT NULL DEFAULT 0,
    eligibility_scope TEXT,
    effective_from DATE,
    effective_to DATE
);
CREATE TABLE attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    batch_id INTEGER,
    employee_id INTEGER,
    item_code VARCHAR(32),
    quantity REAL,
    unit VARCHAR(16)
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
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    mutability TEXT,
    dimension_schema TEXT,
    description TEXT,
    created_at TEXT
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT,
    code TEXT,
    name TEXT,
    name_en TEXT,
    sort_order INTEGER,
    is_active INTEGER,
    is_system INTEGER,
    created_at TEXT
);
"""


def _make_db(tmp_path):
    path = tmp_path / 'hcm_p1_v623.db'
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


def test_migrate_verify_tables_columns_enums(tmp_path):
    path = _make_db(tmp_path)
    assert v623.migrate(path) is True
    assert v623.verify(path) is True
    conn = _conn(path)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert {'absence_eligibility_profiles', 'time_entry_codes'} <= tables
        plan_cols = {r[1] for r in conn.execute('PRAGMA table_info(absence_plans)')}
        assert {'plan_kind', 'eligibility_profile_id', 'accrual_term',
                'plan_year_start_month'} <= plan_cols
        line_cols = {
            r[1] for r in conn.execute('PRAGMA table_info(attendance_payroll_input_lines)')}
        assert {'time_entry_code_id', 'project_id'} <= line_cols

        enums = {r[0]: r[1] for r in conn.execute(
            'SELECT enum_type_id, COUNT(*) FROM enum_values GROUP BY enum_type_id')}
        assert enums == {
            'absence_plan_kind': 4, 'absence_accrual_term': 4,
            'time_entry_category': 4, 'time_entry_unit': 3,
        }
        # 不预置业务数据
        assert conn.execute(
            'SELECT COUNT(*) FROM absence_eligibility_profiles').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM time_entry_codes').fetchone()[0] == 0
    finally:
        conn.close()


def test_menus_permissions_grants_and_idempotency(tmp_path):
    path = _make_db(tmp_path)
    assert v623.migrate(path) is True
    assert v623.migrate(path) is True
    assert v623.verify(path) is True
    conn = _conn(path)
    try:
        menus = {r[0]: (r[1], r[2]) for r in conn.execute(
            'SELECT menu_code, parent_menu, is_active FROM menus')}
        assert set(menus) == {
            'att-absence-eligibility-profile-list', 'att-time-entry-code-list'}
        for parent, active in menus.values():
            assert parent == 'time-attendance'
            assert active == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM menu_permissions').fetchone()[0] == 2
        grants = {r[0] for r in conn.execute(
            'SELECT p.code FROM permission_set_permissions sp '
            'JOIN permissions p ON p.id = sp.permission_id '
            'WHERE sp.permission_set_id = 1 AND sp.granted = 1')}
        assert set(v623.ALL_CODES) <= grants
        menu_grants = {r[0] for r in conn.execute(
            'SELECT menu_code FROM permission_set_menu_permissions '
            'WHERE permission_set_id = 1')}
        assert menu_grants == {
            'att-absence-eligibility-profile-list', 'att-time-entry-code-list'}
    finally:
        conn.close()


def test_menu_codes_registered_in_migration_owned():
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS
    expected = {row['menu_code'] for row in v623.MENUS}
    assert expected <= set(MIGRATION_OWNED_MENUS)


def test_rollback_removes_objects(tmp_path):
    path = _make_db(tmp_path)
    assert v623.migrate(path) is True
    assert v623.rollback(path) is True
    conn = _conn(path)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'absence_eligibility_profiles' not in tables
        assert 'time_entry_codes' not in tables
        assert conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0] == 0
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
