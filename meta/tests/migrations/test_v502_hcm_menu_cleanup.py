# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），
# 兼容层翻译 sqlite_master/PRAGMA，双后端（SQLite/PG）均已验证。
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 menus/menu_permissions 最小表并插入
# 残留自动菜单种子行，用文件自身声明豁免 raw-SQL 守卫。
"""v502：HCM 菜单残留清理（员工排班自动菜单下线）。"""

import pytest

from meta.migrations import v502__hcm_menu_cleanup as v502
from meta.tests import test_db_support as _tds


def _seed(conn, keep_active=True):
    conn.execute(
        "CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, parent_menu TEXT, "
        "sort_order INTEGER, is_active INTEGER DEFAULT 1, "
        "auto_generated INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE menu_permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, sort_order INTEGER, "
        "is_active INTEGER DEFAULT 1)")
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, sort_order, "
        "is_active, auto_generated) VALUES (?, '员工排班管理', 'hr-core', 99, 1, 1)",
        (v502.RETIRED_MENUS[0],))
    conn.execute(
        "INSERT INTO menu_permissions (menu_code, menu_name, sort_order, is_active) "
        "VALUES (?, '员工排班管理', 99, 1)", (v502.RETIRED_MENUS[0],))
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, sort_order, "
        "is_active, auto_generated) VALUES (?, '排班', 'time-attendance', 80, ?, 0)",
        (v502.KEEP_MENU, 1 if keep_active else 0))
    # 排序校正对象：声明里曾为 102（挂在 hr-core 后排在组内最末）
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, sort_order, "
        "is_active, auto_generated) VALUES ('employee-list', '员工', 'hr-core', "
        "102, 1, 1)")
    conn.execute(
        "INSERT INTO menu_permissions (menu_code, menu_name, sort_order, is_active) "
        "VALUES ('employee-list', '员工', 102, 1)")
    conn.commit()


def _new_conn(tmp_path, name='meta.db', keep_active=True):
    conn = _tds.new_compat_conn(name, tmp_path=tmp_path)
    _seed(conn, keep_active=keep_active)
    return conn


@pytest.fixture
def conn(tmp_path):
    c = _new_conn(tmp_path)
    yield c
    c.close()


def _active(conn, table, code):
    row = conn.execute(
        'SELECT is_active FROM %s WHERE menu_code=?' % table, (code,)).fetchone()
    return None if row is None else row[0]


def _sort(conn, table, code):
    row = conn.execute(
        'SELECT sort_order FROM %s WHERE menu_code=?' % table, (code,)).fetchone()
    return None if row is None else row[0]


def test_migrate_retires_menu_and_permission(conn):
    assert v502.migrate_conn(conn) is True
    assert v502.verify_conn(conn) is True
    code = v502.RETIRED_MENUS[0]
    assert _active(conn, 'menus', code) == 0
    assert _active(conn, 'menu_permissions', code) == 0
    # 收纳入口不受影响
    assert _active(conn, 'menus', v502.KEEP_MENU) == 1
    # 员工置顶：102 → 10，menu_permissions 同步
    assert _sort(conn, 'menus', 'employee-list') == 10
    assert _sort(conn, 'menu_permissions', 'employee-list') == 10


def test_migrate_idempotent(conn):
    assert v502.migrate_conn(conn) is True
    assert v502.migrate_conn(conn) is True
    assert v502.verify_conn(conn) is True
    assert _active(conn, 'menus', v502.RETIRED_MENUS[0]) == 0


def test_migrate_skips_when_target_entry_inactive(tmp_path):
    """收纳入口不可用时不得下线（否则功能无处可达）。"""
    c = _new_conn(tmp_path, keep_active=False)
    try:
        assert v502.migrate_conn(c) is False
        assert _active(c, 'menus', v502.RETIRED_MENUS[0]) == 1
    finally:
        c.close()


def test_migrate_skips_without_menus_table(tmp_path):
    c = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v502.migrate_conn(c) is True
        assert v502.verify_conn(c) is True
    finally:
        c.close()


def test_downgrade_restores_menu(conn):
    assert v502.migrate_conn(conn) is True
    assert v502.downgrade_conn(conn) is True
    code = v502.RETIRED_MENUS[0]
    assert _active(conn, 'menus', code) == 1
    assert _active(conn, 'menu_permissions', code) == 1
    assert _sort(conn, 'menus', 'employee-list') == 102


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
