# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库建菜单表并造数，用文件声明豁免 raw-SQL 守卫。
"""v511：HCM 灰名单菜单修复与上架。

覆盖:
  · 灰菜单（is_active=0 / 错挂 platform-integration / 缺 menu_permissions）被修复；
  · init 脚本步骤 7.5/7.6 的 stale 清理白名单能把 5 个菜单保下来；
  · 重复执行为 no-op，verify 能识别再次下线。
"""

from meta.migrations import v511__hcm_gray_menu_repair as v511
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

MENU_CODES = tuple(v511.MENU_CODES)


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    create_tables(conn, ['menus', 'menu_permissions'])
    for entry in v511.GREY_MENUS:
        code, bo = entry[0], entry[1]
        # 复现线上残局：下线、错挂平台与集成、顶层可见，menu_permissions 已被清理
        conn.execute(
            'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
            'primary_object_type, parent_menu, is_active, show_in_sidebar, '
            "auto_generated) VALUES (?, ?, ?, 'object_list', ?, "
            "'platform-integration', 0, 1, 1)",
            [code, entry[2], '/platform/' + bo, bo])
    conn.commit()
    return conn


def _menu_row(conn, code):
    return conn.execute(
        'SELECT parent_menu, is_active, show_in_sidebar, auto_generated '
        'FROM menus WHERE menu_code=?', (code,)).fetchone()


def _perm_codes(conn):
    return {row[0] for row in conn.execute(
        'SELECT menu_code FROM menu_permissions WHERE is_active=1')}


def test_migrate_repairs_menus_and_permissions(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert _perm_codes(conn) == set()
        counts = v511.migrate_conn(conn)
        conn.commit()
        assert counts['updated'] == len(MENU_CODES)
        for code in MENU_CODES:
            parent, active, in_sidebar, auto = _menu_row(conn, code)
            assert parent == 'hr-core', code
            assert active == 1 and in_sidebar == 0 and auto == 0, code
        assert _perm_codes(conn) == set(MENU_CODES)
        assert v511.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v511.migrate_conn(conn)['updated'] == len(MENU_CODES)
        assert v511.migrate_conn(conn)['updated'] == len(MENU_CODES)
        conn.commit()
        assert v511.verify_conn(conn) is True
    finally:
        conn.close()


def test_verify_detects_rolled_back_menu(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v511.migrate_conn(conn)
        conn.commit()
        conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                     [MENU_CODES[0]])
        conn.commit()
        assert v511.verify_conn(conn) is False
    finally:
        conn.close()


def test_init_stale_cleanup_whitelist_keeps_gray_menus(tmp_path):
    """init 步骤 7.5/7.6 按 MIGRATION_OWNED_MENUS 清理后，5 个菜单仍应存活。"""
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS

    conn = _make_conn(tmp_path)
    try:
        v511.migrate_conn(conn)
        conn.commit()
        placeholders = ', '.join('?' for _ in MIGRATION_OWNED_MENUS)
        conn.execute(
            'DELETE FROM menu_permissions WHERE menu_code NOT IN (%s)'
            % placeholders, tuple(MIGRATION_OWNED_MENUS))
        conn.execute(
            'DELETE FROM menus WHERE auto_generated=0 AND menu_code NOT IN (%s)'
            % placeholders, tuple(MIGRATION_OWNED_MENUS))
        conn.commit()
        assert _perm_codes(conn) == set(MENU_CODES)
        assert v511.verify_conn(conn) is True
    finally:
        conn.close()
