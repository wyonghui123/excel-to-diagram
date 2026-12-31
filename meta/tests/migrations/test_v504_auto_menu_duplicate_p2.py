# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库建 menus/menu_permissions 最小表并插入种子行。
# ALLOW_RAW_SQL: 迁移测试在隔离库建最小表并插入自动菜单与手工入口种子行。
"""v504：第二批重复自动菜单回收（含祖先链可达性校验）。"""

from meta.migrations import v504__auto_menu_duplicate_cleanup_p2 as v504
from meta.tests.test_db_support import new_compat_conn


def _make_db(tmp_path, keeper_active=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.execute(
        "CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, parent_menu TEXT, "
        "sort_order INTEGER, is_active INTEGER DEFAULT 1, "
        "auto_generated INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE menu_permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, sort_order INTEGER, "
        "is_active INTEGER DEFAULT 1)")
    old_code, keeper = v504.RETIREMENTS[0]
    # 分组容器 + 收纳入口 + 旧自动菜单
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, is_active) "
        "VALUES ('group-x', '分组X', '', 1)")
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, is_active, "
        "auto_generated) VALUES (?, '旧自动菜单', 'group-x', 1, 1)", (old_code,))
    conn.execute(
        "INSERT INTO menu_permissions (menu_code, menu_name, is_active) "
        "VALUES (?, '旧自动菜单', 1)", (old_code,))
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, is_active, "
        "auto_generated) VALUES (?, '手工入口', 'group-x', ?, 0)",
        (keeper, 1 if keeper_active else 0))
    conn.commit()
    return conn


def _active(conn, table, code):
    row = conn.execute(
        'SELECT is_active FROM %s WHERE menu_code=?' % table, (code,)).fetchone()
    return None if row is None else row[0]


def test_migrate_retires_duplicate(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v504.migrate_conn(conn) is True
        assert v504.verify_conn(conn) is True
        old_code, keeper = v504.RETIREMENTS[0]
        assert _active(conn, 'menus', old_code) == 0
        assert _active(conn, 'menu_permissions', old_code) == 0
        assert _active(conn, 'menus', keeper) == 1
    finally:
        conn.close()


def test_migrate_skips_when_keeper_inactive(tmp_path):
    conn = _make_db(tmp_path, keeper_active=False)
    try:
        assert v504.migrate_conn(conn) is True
        assert _active(conn, 'menus', v504.RETIREMENTS[0][0]) == 1
    finally:
        conn.close()


def test_migrate_skips_when_ancestor_inactive(tmp_path):
    """收纳入口在已下线容器内时也不得回收。"""
    conn = _make_db(tmp_path)
    try:
        conn.execute("UPDATE menus SET is_active=0 WHERE menu_code='group-x'")
        conn.commit()
        assert v504.migrate_conn(conn) is True
        assert _active(conn, 'menus', v504.RETIREMENTS[0][0]) == 1
    finally:
        conn.close()


def test_downgrade_restores(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v504.migrate_conn(conn) is True
        assert v504.downgrade_conn(conn) is True
        old_code = v504.RETIREMENTS[0][0]
        assert _active(conn, 'menus', old_code) == 1
        assert _active(conn, 'menu_permissions', old_code) == 1
    finally:
        conn.close()
