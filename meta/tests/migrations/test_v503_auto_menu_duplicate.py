# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），
# 兼容层翻译 sqlite_master/PRAGMA，双后端（SQLite/PG）均已验证。
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 menus/menu_permissions 最小表并插入
# 自动菜单与手工入口种子行，用文件自身声明豁免 raw-SQL 守卫。
"""v503：回收与手工入口重复的自动菜单。"""

import pytest

from meta.migrations import v503__auto_menu_duplicate_cleanup as v503
from meta.tests import test_db_support as _tds


def _seed(conn, keeper_active=True):
    conn.execute(
        "CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, parent_menu TEXT, "
        "sort_order INTEGER, is_active INTEGER DEFAULT 1, "
        "auto_generated INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE menu_permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, sort_order INTEGER, "
        "is_active INTEGER DEFAULT 1)")
    old_code, keeper = v503.RETIREMENTS[0]
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, sort_order, "
        "is_active, auto_generated) VALUES (?, '旧自动菜单', 'sales', 99, 1, 1)",
        (old_code,))
    conn.execute(
        "INSERT INTO menu_permissions (menu_code, menu_name, sort_order, is_active) "
        "VALUES (?, '旧自动菜单', 99, 1)", (old_code,))
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, sort_order, "
        "is_active, auto_generated) VALUES (?, '手工入口', 'sales', 10, ?, 0)",
        (keeper, 1 if keeper_active else 0))
    conn.commit()


def _new_conn(tmp_path, name='meta.db', keeper_active=True):
    conn = _tds.new_compat_conn(name, tmp_path=tmp_path)
    _seed(conn, keeper_active=keeper_active)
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


def test_migrate_retires_only_duplicate(conn):
    assert v503.migrate_conn(conn) is True
    assert v503.verify_conn(conn) is True
    old_code, keeper = v503.RETIREMENTS[0]
    assert _active(conn, 'menus', old_code) == 0
    assert _active(conn, 'menu_permissions', old_code) == 0
    assert _active(conn, 'menus', keeper) == 1


def test_migrate_keeps_auto_menu_when_keeper_missing(tmp_path):
    """收纳入口不可用时不得回收（否则功能不可达）。"""
    c = _new_conn(tmp_path, keeper_active=False)
    try:
        assert v503.migrate_conn(c) is True
        assert v503.verify_conn(c) is True
        assert _active(c, 'menus', v503.RETIREMENTS[0][0]) == 1
    finally:
        c.close()


def test_migrate_idempotent(conn):
    assert v503.migrate_conn(conn) is True
    assert v503.migrate_conn(conn) is True
    assert v503.verify_conn(conn) is True


def test_downgrade_restores(conn):
    assert v503.migrate_conn(conn) is True
    assert v503.downgrade_conn(conn) is True
    old_code = v503.RETIREMENTS[0][0]
    assert _active(conn, 'menus', old_code) == 1
    assert _active(conn, 'menu_permissions', old_code) == 1


def test_migrate_skips_without_menus_table(tmp_path):
    c = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v503.migrate_conn(c) is True
        assert v503.verify_conn(c) is True
    finally:
        c.close()


# --- P2 PG 兼容（批 67）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
