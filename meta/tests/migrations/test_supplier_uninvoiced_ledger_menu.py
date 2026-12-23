# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 permissions/menus 等最小表并插种子行，
# 用文件自身声明豁免 raw-SQL 守卫；不写进程级 env，避免 --all 同进程泄漏。
"""v407：供应商待开票台账 权限码 + custom_page 菜单。"""

import sqlite3

from meta.migrations import v407__supplier_uninvoiced_ledger_menu as v407


def _make_db(tmp_path, *, with_parent=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT UNIQUE, name TEXT, resource_type TEXT, action TEXT)')
    conn.execute(
        'CREATE TABLE permission_sets (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT, is_active INTEGER)')
    conn.execute(
        'CREATE TABLE permission_set_permissions (id INTEGER PRIMARY KEY '
        'AUTOINCREMENT, permission_set_id INTEGER, permission_id INTEGER, '
        'granted INTEGER, created_at TEXT)')
    conn.execute(
        'CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT, '
        "object_types TEXT DEFAULT '[]', primary_object_type TEXT, "
        "bo_bindings TEXT DEFAULT '[]', required_permissions TEXT DEFAULT '[]', "
        'parent_menu TEXT, icon TEXT, color TEXT, description TEXT, '
        'sort_order INTEGER, is_active INTEGER, show_in_sidebar INTEGER, '
        'auto_generated INTEGER)')
    conn.execute(
        'CREATE TABLE menu_permissions (menu_code TEXT PRIMARY KEY, '
        'menu_name TEXT, menu_path TEXT, required_permissions TEXT, '
        'required_any_permission INTEGER, parent_menu TEXT, icon TEXT, '
        'sort_order INTEGER, is_active INTEGER, data_permission_hint TEXT)')
    conn.execute(
        "INSERT INTO permission_sets (code, is_active) VALUES ('admin', 1)")
    if with_parent:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "is_active, show_in_sidebar, auto_generated) "
            "VALUES ('procurement', '采购', '', 'custom_page', 1, 1, 0)")
    conn.commit()
    conn.close()
    return db_path


def _fetch(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_migrate_seeds_permission_menu_and_admin_grant(tmp_path):
    db_path = _make_db(tmp_path)

    assert v407.migrate(db_path) is True
    assert v407.verify(db_path) is True

    assert _fetch(
        db_path, 'SELECT resource_type, action FROM permissions WHERE code=?',
        (v407.PERMISSIONS[0][0],)) == [('supplier_uninvoiced', 'read')]

    menu = _fetch(
        db_path, 'SELECT page_type, parent_menu, is_active, show_in_sidebar, '
        'required_permissions FROM menus WHERE menu_code=?',
        (v407.MENU['menu_code'],))
    assert menu and menu[0][0] == 'custom_page'
    assert menu[0][1] == 'procurement'
    assert menu[0][2] == 1 and menu[0][3] == 1
    assert 'supplier_uninvoiced:read' in menu[0][4]

    grants = _fetch(
        db_path, 'SELECT COUNT(*) FROM permission_set_permissions')
    assert grants[0][0] == 1

    # 幂等
    assert v407.migrate(db_path) is True
    assert _fetch(
        db_path, 'SELECT COUNT(*) FROM menus WHERE menu_code=?',
        (v407.MENU['menu_code'],))[0][0] == 1
    assert _fetch(
        db_path, 'SELECT COUNT(*) FROM permission_set_permissions')[0][0] == 1


def test_migrate_without_parent_menu_falls_back_to_top_level(tmp_path):
    db_path = _make_db(tmp_path, with_parent=False)

    assert v407.migrate(db_path) is True
    assert v407.verify(db_path) is True
    assert _fetch(
        db_path, 'SELECT parent_menu FROM menus WHERE menu_code=?',
        (v407.MENU['menu_code'],)) == [('',)]


def test_migrate_without_permission_tables_still_creates_menu(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT, '
        "object_types TEXT DEFAULT '[]', primary_object_type TEXT, "
        "bo_bindings TEXT DEFAULT '[]', required_permissions TEXT DEFAULT '[]', "
        'parent_menu TEXT, icon TEXT, color TEXT, description TEXT, '
        'sort_order INTEGER, is_active INTEGER, show_in_sidebar INTEGER, '
        'auto_generated INTEGER)')
    conn.commit()
    conn.close()

    assert v407.migrate(db_path) is True
    # 缺 permissions 表 ⇒ verify 明确报缺权限（不是静默成功）
    assert v407.verify(db_path) is False
    assert _fetch(
        db_path, 'SELECT page_type FROM menus WHERE menu_code=?',
        (v407.MENU['menu_code'],)) == [('custom_page',)]


def test_rollback_retires_menu_and_grants(tmp_path):
    db_path = _make_db(tmp_path)
    assert v407.migrate(db_path) is True

    assert v407.rollback(db_path) is True

    assert _fetch(
        db_path, 'SELECT is_active FROM menus WHERE menu_code=?',
        (v407.MENU['menu_code'],)) == [(0,)]
    assert _fetch(
        db_path, 'SELECT COUNT(*) FROM menu_permissions WHERE menu_code=?',
        (v407.MENU['menu_code'],))[0][0] == 0
    assert _fetch(
        db_path, 'SELECT COUNT(*) FROM permission_set_permissions')[0][0] == 0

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
