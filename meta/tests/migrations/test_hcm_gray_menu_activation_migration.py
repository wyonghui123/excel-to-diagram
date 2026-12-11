# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v509：HCM 灰名单菜单上架（menus / menu_permissions.is_active 置 1）。

覆盖:
  · v501 建好的 5 个菜单（is_active=0）被上架为 1，菜单权限同步上架；
  · 重复执行为 no-op（幂等），verify 仍为 True；
  · verify 能识别回退为 is_active=0 的菜单。
"""

import sqlite3

from meta.migrations import v509__hcm_gray_menu_activation as v509
from meta.tests.shared.schema_subset import create_tables

MENU_CODES = tuple(v509.MENU_CODES)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, ['menus', 'menu_permissions'])
        for code in MENU_CODES:
            path = '/hcm/%s' % code
            conn.execute(
                'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
                'primary_object_type, is_active, show_in_sidebar, auto_generated) '
                "VALUES (?, ?, ?, 'object_list', ?, 0, 1, 0)",
                [code, code, path, code[:-len('-list')]])
            conn.execute(
                'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, is_active) '
                'VALUES (?, ?, ?, 0)', [code, code, path])
        conn.commit()
    finally:
        conn.close()
    return db_path


def _active_map(db_path, table='menus'):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0]: row[1] for row in conn.execute(
            'SELECT menu_code, is_active FROM %s ORDER BY sort_order, menu_code' % table)}
    finally:
        conn.close()


def test_migrate_activates_menus_and_permissions(tmp_path):
    db_path = _make_db(tmp_path)
    assert set(_active_map(db_path).values()) == {0}

    assert v509.migrate(str(db_path)) is True

    assert _active_map(db_path) == {code: 1 for code in MENU_CODES}
    assert _active_map(db_path, 'menu_permissions') == {code: 1 for code in MENU_CODES}
    assert v509.verify(str(db_path)) is True


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v509.migrate(str(db_path)) is True
    assert v509.migrate(str(db_path)) is True

    assert _active_map(db_path) == {code: 1 for code in MENU_CODES}
    assert v509.verify(str(db_path)) is True


def test_verify_detects_rolled_back_menu(tmp_path):
    db_path = _make_db(tmp_path)
    assert v509.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'UPDATE menus SET is_active=0 WHERE menu_code=?', [MENU_CODES[0]])
        conn.commit()
    finally:
        conn.close()

    assert v509.verify(str(db_path)) is False