# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 menus/menu_permissions 最小表并插入
# 自动菜单与手工入口种子行，用文件自身声明豁免 raw-SQL 守卫。
"""v504：第二批重复自动菜单回收（含祖先链可达性校验）。"""

import sqlite3

from meta.migrations import v504__auto_menu_duplicate_cleanup_p2 as v504


def _make_db(tmp_path, keeper_active=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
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
    conn.close()
    return db_path


def _active(db_path, table, code):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            'SELECT is_active FROM %s WHERE menu_code=?' % table, (code,)).fetchone()
    finally:
        conn.close()
    return None if row is None else row[0]


def test_migrate_retires_duplicate(tmp_path):
    db_path = _make_db(tmp_path)
    assert v504.migrate(str(db_path)) is True
    assert v504.verify(str(db_path)) is True
    old_code, keeper = v504.RETIREMENTS[0]
    assert _active(db_path, 'menus', old_code) == 0
    assert _active(db_path, 'menu_permissions', old_code) == 0
    assert _active(db_path, 'menus', keeper) == 1


def test_migrate_skips_when_keeper_inactive(tmp_path):
    db_path = _make_db(tmp_path, keeper_active=False)
    assert v504.migrate(str(db_path)) is True
    assert _active(db_path, 'menus', v504.RETIREMENTS[0][0]) == 1


def test_migrate_skips_when_ancestor_inactive(tmp_path):
    """收纳入口在已下线容器内时也不得回收。"""
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE menus SET is_active=0 WHERE menu_code='group-x'")
    conn.commit()
    conn.close()
    assert v504.migrate(str(db_path)) is True
    assert _active(db_path, 'menus', v504.RETIREMENTS[0][0]) == 1


def test_downgrade_restores(tmp_path):
    db_path = _make_db(tmp_path)
    assert v504.migrate(str(db_path)) is True
    assert v504.downgrade(str(db_path)) is True
    old_code = v504.RETIREMENTS[0][0]
    assert _active(db_path, 'menus', old_code) == 1
    assert _active(db_path, 'menu_permissions', old_code) == 1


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
