# ALLOW_RAW_SQL: 迁移用例在用例级隔离库造灰名单菜单种子数据
# -*- coding: utf-8 -*-
"""v509：HCM 灰名单菜单上架（menus / menu_permissions.is_active 置 1）。

覆盖:
  · v501 建好的 5 个菜单（is_active=0）被上架为 1，菜单权限同步上架；
  · 重复执行为 no-op（幂等），verify 仍为 True；
  · verify 能识别回退为 is_active=0 的菜单。
"""
import pytest

from meta.migrations import v509__hcm_gray_menu_activation as v509
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

MENU_CODES = tuple(v509.MENU_CODES)

pytestmark = pytest.mark.unit


def _make_conn(tmp_path):
    conn = new_compat_conn('v509.db', tmp_path=tmp_path)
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
    return conn


def _active_map(conn, table='menus'):
    return {row[0]: row[1] for row in conn.execute(
        'SELECT menu_code, is_active FROM %s ORDER BY sort_order, menu_code' % table)}


def test_migrate_activates_menus_and_permissions(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert set(_active_map(conn).values()) == {0}
        assert v509.migrate_conn(conn) is True
        conn.commit()
        assert _active_map(conn) == {code: 1 for code in MENU_CODES}
        assert _active_map(conn, 'menu_permissions') == {code: 1 for code in MENU_CODES}
        assert v509.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v509.migrate_conn(conn) is True
        assert v509.migrate_conn(conn) is True
        conn.commit()
        assert _active_map(conn) == {code: 1 for code in MENU_CODES}
        assert v509.verify_conn(conn) is True
    finally:
        conn.close()


def test_verify_detects_rolled_back_menu(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v509.migrate_conn(conn) is True
        conn.commit()
        conn.execute(
            'UPDATE menus SET is_active=0 WHERE menu_code=?', [MENU_CODES[0]])
        conn.commit()
        assert v509.verify_conn(conn) is False
    finally:
        conn.close()
