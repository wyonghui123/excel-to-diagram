# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 menus/menu_permissions 最小表并插入
# 残留自动菜单种子行，用文件自身声明豁免 raw-SQL 守卫。
"""v502：HCM 菜单残留清理（员工排班自动菜单下线）。"""

import sqlite3

from meta.migrations import v502__hcm_menu_cleanup as v502


def _make_db(tmp_path, keep_active=True):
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


def _sort(db_path, table, code):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            'SELECT sort_order FROM %s WHERE menu_code=?' % table, (code,)).fetchone()
    finally:
        conn.close()
    return None if row is None else row[0]


def test_migrate_retires_menu_and_permission(tmp_path):
    db_path = _make_db(tmp_path)
    assert v502.migrate(str(db_path)) is True
    assert v502.verify(str(db_path)) is True
    code = v502.RETIRED_MENUS[0]
    assert _active(db_path, 'menus', code) == 0
    assert _active(db_path, 'menu_permissions', code) == 0
    # 收纳入口不受影响
    assert _active(db_path, 'menus', v502.KEEP_MENU) == 1
    # 员工置顶：102 → 10，menu_permissions 同步
    assert _sort(db_path, 'menus', 'employee-list') == 10
    assert _sort(db_path, 'menu_permissions', 'employee-list') == 10


def test_migrate_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v502.migrate(str(db_path)) is True
    assert v502.migrate(str(db_path)) is True
    assert v502.verify(str(db_path)) is True
    assert _active(db_path, 'menus', v502.RETIRED_MENUS[0]) == 0


def test_migrate_skips_when_target_entry_inactive(tmp_path):
    """收纳入口不可用时不得下线（否则功能无处可达）。"""
    db_path = _make_db(tmp_path, keep_active=False)
    assert v502.migrate(str(db_path)) is False
    assert _active(db_path, 'menus', v502.RETIRED_MENUS[0]) == 1


def test_migrate_skips_without_menus_table(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()
    assert v502.migrate(str(db_path)) is True
    assert v502.verify(str(db_path)) is True


def test_downgrade_restores_menu(tmp_path):
    db_path = _make_db(tmp_path)
    assert v502.migrate(str(db_path)) is True
    assert v502.downgrade(str(db_path)) is True
    code = v502.RETIRED_MENUS[0]
    assert _active(db_path, 'menus', code) == 1
    assert _active(db_path, 'menu_permissions', code) == 1
    assert _sort(db_path, 'menus', 'employee-list') == 102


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
