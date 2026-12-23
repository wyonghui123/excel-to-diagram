# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 menus/menu_permissions/permissions 最小表并
# 插旧库种子行（employee-list + 5 个自动菜单），用文件自身声明豁免 raw-SQL 守卫。
"""v501：HCM 人事管理 / 考勤与假勤 菜单结构与分层归位。"""

import json
import sqlite3

from meta.migrations import v501__hcm_menu_structure as v501


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, "
        "page_type TEXT, object_types TEXT, primary_object_type TEXT, "
        "page_config TEXT, bo_bindings TEXT, required_permissions TEXT, "
        "parent_menu TEXT, icon TEXT, color TEXT, description TEXT, "
        "sort_order INTEGER, is_active INTEGER DEFAULT 1, "
        "show_in_sidebar INTEGER DEFAULT 1, auto_generated INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE menu_permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, "
        "required_permissions TEXT, required_any_permission INTEGER DEFAULT 0, "
        "parent_menu TEXT, icon TEXT, sort_order INTEGER, "
        "is_active INTEGER DEFAULT 1, data_permission_hint TEXT)")
    conn.execute(
        'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT UNIQUE, name TEXT, resource_type TEXT, action TEXT)')
    # 既有声明菜单：employee-list 历史挂 master-data（hub），依赖新 _BO_RULES 改挂 hr-core
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
        "object_types, primary_object_type, parent_menu, show_in_sidebar, "
        "is_active, auto_generated) VALUES "
        "('employee-list', '员工', '/master-data/employee', 'object_list', "
        "'[\"employee\"]', 'employee', 'master-data', 0, 1, 0)")
    # 5 个"有自动菜单但无 ui_view_config"的半成品入口（原落 platform-integration）
    for code in v501.DEACTIVATED_MENUS:
        bo = code[:-len('-list')]
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, parent_menu, show_in_sidebar, "
            "is_active, auto_generated) VALUES (?, ?, ?, 'object_list', ?, ?, "
            "'platform-integration', 0, 1, 1)",
            (code, bo, '/platform/' + bo, json.dumps([bo]), bo))
    conn.commit()
    conn.close()
    return db_path


def _menu_row(db_path, code):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            'SELECT menu_name, menu_path, page_type, primary_object_type, '
            'parent_menu, show_in_sidebar, is_active, auto_generated '
            'FROM menus WHERE menu_code=?', (code,)).fetchone()
    finally:
        conn.close()


def test_migrate_creates_groups_and_entries(tmp_path):
    db_path = _make_db(tmp_path)
    assert v501.migrate(str(db_path)) is True
    assert v501.verify(str(db_path)) is True

    for group in v501.GROUP_CODES:
        row = _menu_row(db_path, group)
        assert row is not None, group
        assert row[4] == '' and row[5] == 1 and row[6] == 1, group

    for entry in v501.HR_CORE_MENUS:
        row = _menu_row(db_path, entry[0])
        assert row[4] == 'hr-core' and row[6] == 1 and row[7] == 0
        assert row[2] == 'object_list' and row[3] == entry[2]
    for entry in v501.TIME_ATTENDANCE_MENUS:
        row = _menu_row(db_path, entry[0])
        assert row[4] == 'time-attendance' and row[6] == 1 and row[7] == 0

    # 既有 employee-list 由 _BO_RULES 改挂人事管理，不被本迁移接管（auto_generated 保持 0）
    employee = _menu_row(db_path, 'employee-list')
    assert employee[4] == 'hr-core' and employee[6] == 1


def test_migrate_retires_half_baked_menus(tmp_path):
    db_path = _make_db(tmp_path)
    assert v501.migrate(str(db_path)) is True
    for code in v501.DEACTIVATED_MENUS:
        assert _menu_row(db_path, code)[6] == 0, code


def test_migrate_seeds_read_permissions_and_menu_permissions(tmp_path):
    db_path = _make_db(tmp_path)
    assert v501.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        codes = {row[0] for row in conn.execute('SELECT code FROM permissions')}
        for entry in v501.HR_CORE_MENUS + v501.TIME_ATTENDANCE_MENUS:
            assert '%s:read' % entry[2] in codes, entry[2]
        # 分组容器不写 menu_permissions（由 menus 表直接渲染）
        perm_codes = {row[0] for row in conn.execute(
            'SELECT menu_code FROM menu_permissions')}
        expected = set(v501.OWNED_MENU_CODES) - set(v501.GROUP_CODES)
        assert perm_codes == expected
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v501.migrate(str(db_path)) is True

    def _snapshot():
        conn = sqlite3.connect(str(db_path))
        try:
            menus = conn.execute(
                'SELECT menu_code, parent_menu, is_active, show_in_sidebar, '
                'sort_order FROM menus ORDER BY menu_code').fetchall()
            perms = conn.execute(
                'SELECT code FROM permissions ORDER BY code').fetchall()
            return menus, perms
        finally:
            conn.close()

    first = _snapshot()
    assert v501.migrate(str(db_path)) is True
    assert _snapshot() == first
    assert v501.verify(str(db_path)) is True


def test_downgrade_restores_retired_menus(tmp_path):
    db_path = _make_db(tmp_path)
    assert v501.migrate(str(db_path)) is True
    v501.downgrade(str(db_path))

    for code in v501.OWNED_MENU_CODES:
        assert _menu_row(db_path, code)[6] == 0, code
    for code in v501.DEACTIVATED_MENUS:
        assert _menu_row(db_path, code)[6] == 1, code

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
