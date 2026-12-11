# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v511：HCM 灰名单菜单修复与上架。

覆盖:
  · 灰菜单（is_active=0 / 错挂 platform-integration / 缺 menu_permissions）被修复；
  · init 脚本步骤 7.5/7.6 的 stale 清理白名单能把 5 个菜单保下来；
  · 重复执行为 no-op，verify 能识别再次下线。
"""

import sqlite3

from meta.migrations import v511__hcm_gray_menu_repair as v511
from meta.tests.shared.schema_subset import create_tables

MENU_CODES = tuple(v511.MENU_CODES)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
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
    finally:
        conn.close()
    return db_path


def _menu_row(db_path, code):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            'SELECT parent_menu, is_active, show_in_sidebar, auto_generated '
            'FROM menus WHERE menu_code=?', (code,)).fetchone()
    finally:
        conn.close()


def _perm_codes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute(
            'SELECT menu_code FROM menu_permissions WHERE is_active=1')}
    finally:
        conn.close()


def test_migrate_repairs_menus_and_permissions(tmp_path):
    db_path = _make_db(tmp_path)
    assert _perm_codes(db_path) == set()

    assert v511.migrate(str(db_path)) is True

    for code in MENU_CODES:
        parent, active, in_sidebar, auto = _menu_row(db_path, code)
        assert parent == 'hr-core', code
        assert active == 1 and in_sidebar == 0 and auto == 0, code
    assert _perm_codes(db_path) == set(MENU_CODES)
    assert v511.verify(str(db_path)) is True


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v511.migrate(str(db_path)) is True
    assert v511.migrate(str(db_path)) is True
    assert v511.verify(str(db_path)) is True


def test_verify_detects_rolled_back_menu(tmp_path):
    db_path = _make_db(tmp_path)
    assert v511.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                     [MENU_CODES[0]])
        conn.commit()
    finally:
        conn.close()

    assert v511.verify(str(db_path)) is False


def test_init_stale_cleanup_whitelist_keeps_gray_menus(tmp_path):
    """init 步骤 7.5/7.6 按 MIGRATION_OWNED_MENUS 清理后，5 个菜单仍应存活。"""
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS

    db_path = _make_db(tmp_path)
    assert v511.migrate(str(db_path)) is True

    placeholders = ', '.join('?' for _ in MIGRATION_OWNED_MENUS)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'DELETE FROM menu_permissions WHERE menu_code NOT IN (%s)'
            % placeholders, tuple(MIGRATION_OWNED_MENUS))
        conn.execute(
            'DELETE FROM menus WHERE auto_generated=0 AND menu_code NOT IN (%s)'
            % placeholders, tuple(MIGRATION_OWNED_MENUS))
        conn.commit()
    finally:
        conn.close()

    assert _perm_codes(db_path) == set(MENU_CODES)
    assert v511.verify(str(db_path)) is True