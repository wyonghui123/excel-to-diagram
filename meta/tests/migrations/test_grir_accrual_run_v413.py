# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库建 permissions/menus 等最小表并插种子行。
# ALLOW_RAW_SQL: 迁移测试在隔离库建 permissions/menus 等最小表并插种子行。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v413：GR/IR 期间暂估（批次表 + 明细表 + 权限码 + object_list 菜单）。"""

import pytest

from meta.migrations import v413__grir_accrual_run as v413
from meta.tests.test_db_support import new_compat_conn


def _make_db(tmp_path, *, with_parent=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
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
    return conn


def _fetch(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def test_migrate_creates_tables_and_unique_index(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v413.migrate_conn(conn) is True
        conn.commit()
        assert v413.verify_conn(conn) is True

        for table in (v413.RUNS_TABLE, v413.LINES_TABLE):
            assert _fetch(
                conn, "SELECT name FROM sqlite_master "
                      "WHERE type='table' AND name=?", (table,)), table
        assert _fetch(
            conn, "SELECT name FROM sqlite_master WHERE type='index' "
                  "AND name='uidx_grir_accrual_run_period'")

        # 同一 (period, org, currency) 只允许一个批次
        insert = ('INSERT INTO grir_accrual_runs '
                  '(run_no, period_code, org_id, currency_code, as_of, status) '
                  "VALUES (?, '2026-11', 10, 'CNY', '2026-11-30', 'draft')")
        conn.execute(insert, ('GRIR-2026-11-10-CNY',))
        with pytest.raises(Exception) as exc:
            conn.execute(insert, ('GRIR-2026-11-10-CNY-B',))
        msg = str(exc.value).lower()
        assert 'unique' in msg or 'duplicate' in msg
    finally:
        conn.close()


def test_migrate_seeds_permission_menu_and_admin_grant(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v413.migrate_conn(conn) is True
        conn.commit()

        rows = _fetch(
            conn, 'SELECT code, resource_type, action FROM permissions '
                  'ORDER BY code')
        assert rows == [
            ('grir_accrual:generate', 'grir_accrual', 'generate'),
            ('grir_accrual:post', 'grir_accrual', 'post'),
            ('grir_accrual:read', 'grir_accrual', 'read'),
            ('grir_accrual:reverse', 'grir_accrual', 'reverse'),
        ]

        menu = _fetch(
            conn, 'SELECT menu_path, page_type, parent_menu, primary_object_type, '
                  'required_permissions, icon, sort_order, is_active, show_in_sidebar '
                  'FROM menus WHERE menu_code=?', (v413.MENU['menu_code'],))
        assert menu and menu[0][0] == '/purchase/grir-accrual'
        assert menu[0][1] == 'object_list'
        assert menu[0][2] == 'procurement'
        assert menu[0][3] == 'grir_accrual_run'
        assert 'grir_accrual:read' in menu[0][4]
        assert menu[0][5] == 'Scale' and menu[0][6] == 91
        assert menu[0][7] == 1 and menu[0][8] == 1

        assert _fetch(
            conn, 'SELECT COUNT(*) FROM menu_permissions WHERE menu_code=?',
            (v413.MENU['menu_code'],))[0][0] == 1
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0][0] == 4

        # 幂等：重复执行不新增行
        assert v413.migrate_conn(conn) is True
        conn.commit()
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM menus WHERE menu_code=?',
            (v413.MENU['menu_code'],))[0][0] == 1
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0][0] == 4
        assert v413.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_without_parent_menu_falls_back_to_top_level(tmp_path):
    conn = _make_db(tmp_path, with_parent=False)
    try:
        assert v413.migrate_conn(conn) is True
        conn.commit()
        assert _fetch(
            conn, 'SELECT parent_menu FROM menus WHERE menu_code=?',
            (v413.MENU['menu_code'],)) == [('',)]
    finally:
        conn.close()


def test_rollback_drops_tables_and_retires_menu(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v413.migrate_conn(conn) is True
        conn.commit()
        assert v413.rollback_conn(conn) is True

        for table in (v413.RUNS_TABLE, v413.LINES_TABLE):
            assert not _fetch(
                conn, "SELECT name FROM sqlite_master "
                      "WHERE type='table' AND name=?", (table,)), table
        assert _fetch(
            conn, 'SELECT is_active FROM menus WHERE menu_code=?',
            (v413.MENU['menu_code'],)) == [(0,)]
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM menu_permissions WHERE menu_code=?',
            (v413.MENU['menu_code'],))[0][0] == 0
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0][0] == 0
        assert v413.verify_conn(conn) is False
    finally:
        conn.close()
