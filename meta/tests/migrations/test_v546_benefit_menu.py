# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 menus / menu_permissions / permissions 最小 DDL。
"""v546：福利工作台 + 参保独立菜单 + 菜单权限 + 权限码。"""

import json
import sqlite3

from meta.core import menu_layering
from meta.migrations import v546__hcm_benefits_menu as v546

DDL = [
    'CREATE TABLE menus ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'menu_code VARCHAR(200) UNIQUE NOT NULL, menu_name VARCHAR(200) NOT NULL, '
    'menu_path VARCHAR(500), page_type VARCHAR(200) NOT NULL DEFAULT "object_list", '
    'object_types TEXT, primary_object_type VARCHAR(100), bo_bindings TEXT, '
    'required_permissions TEXT, required_any_permission INTEGER DEFAULT 0, '
    'data_permission_hint TEXT, page_config TEXT, parent_menu VARCHAR(200), '
    'icon VARCHAR(200), color VARCHAR(50), description VARCHAR(500), '
    'sort_order INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1, '
    'show_in_sidebar INTEGER DEFAULT 1, auto_generated INTEGER DEFAULT 0)',
    'CREATE TABLE menu_permissions ('
    'menu_code VARCHAR(200) UNIQUE NOT NULL, menu_name VARCHAR(200) NOT NULL, '
    'menu_path VARCHAR(200) NOT NULL, required_permissions TEXT, '
    'required_any_permission INTEGER DEFAULT 0, parent_menu VARCHAR(200), '
    'icon VARCHAR(200), sort_order INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1, '
    'data_permission_hint TEXT, created_at DATETIME, updated_at DATETIME)',
    'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code VARCHAR(120) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL)',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        # 既有分组行（apply_layering 建）
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, parent_menu, show_in_sidebar) "
            "VALUES ('hr-core', '人事管理', '', 1)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _exec(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def test_菜单树两层且上架(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    rows = dict(_rows(db_path,
                      'SELECT menu_code, parent_menu FROM menus '
                      "WHERE menu_code LIKE 'benefit-%'"))
    assert rows == {v546.WORKBENCH: 'hr-core', v546.ENROLLMENT_MENU: 'hr-core'}
    workbench = _rows(db_path, 'SELECT page_type, is_active, show_in_sidebar, '
                                'object_types FROM menus WHERE menu_code=?',
                      (v546.WORKBENCH,))[0]
    assert workbench[0] == 'custom_page'
    assert workbench[1] == 1
    assert workbench[2] == 0
    assert set(json.loads(workbench[3])) == set(v546.CONFIG_OBJECTS)
    enrollment = _rows(db_path, 'SELECT page_type, primary_object_type FROM menus '
                                'WHERE menu_code=?', (v546.ENROLLMENT_MENU,))[0]
    assert enrollment == ('object_list', 'benefit_enrollment')
    assert v546.verify(db_path) is True


def test_菜单权限绑定(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    rows = dict(_rows(db_path,
                      'SELECT menu_code, required_permissions FROM menu_permissions'))
    assert set(rows) == {v546.WORKBENCH, v546.ENROLLMENT_MENU}
    assert json.loads(rows[v546.WORKBENCH]) == ['benefit_plan:read']
    assert json.loads(rows[v546.ENROLLMENT_MENU]) == ['benefit_enrollment:read']


def test_权限码登记齐备(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    codes = {row[0] for row in _rows(db_path, 'SELECT code FROM permissions')}
    assert {code for code, _name in v546.PERMISSION_CODES} <= codes
    assert 'benefit_plan:read' in codes
    assert 'benefit_enrollment:activate' in codes
    assert 'benefit_contribution:read' in codes


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    assert v546.migrate(db_path) is True
    assert v546.verify(db_path) is True
    assert len(_rows(db_path,
                     "SELECT id FROM menus WHERE menu_code LIKE 'benefit-%'")) == 2
    assert len(_rows(db_path,
                     'SELECT menu_code FROM menu_permissions')) == 2
    assert len(_rows(db_path, 'SELECT id FROM permissions')) == len(v546.PERMISSION_CODES)


def test_孤儿菜单权限不通过(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    _exec(db_path,
          "INSERT INTO menu_permissions (menu_code, menu_name, menu_path) "
          "VALUES ('ghost-menu', '幽灵', '/ghost')")
    assert v546.verify(db_path) is False


def test_配置对象出现菜单行不通过(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    _exec(db_path,
          'INSERT INTO menus (menu_code, menu_name, primary_object_type, parent_menu) '
          "VALUES ('benefit_plan-list', '福利计划', 'benefit_plan', 'hr-core')")
    assert v546.verify(db_path) is False


def test_回滚撤销菜单与权限码(tmp_path):
    db_path = _make_db(tmp_path)
    assert v546.migrate(db_path) is True
    assert v546.rollback(db_path) is True
    assert _rows(db_path,
                 "SELECT id FROM menus WHERE menu_code LIKE 'benefit-%'") == []
    assert _rows(db_path, 'SELECT menu_code FROM menu_permissions') == []
    assert _rows(db_path, 'SELECT code FROM permissions') == []


def test_分组归位为人事管理():
    assert menu_layering.group_for(v546.WORKBENCH, 'benefit_plan') == 'hr-core'
    assert menu_layering.group_for(v546.ENROLLMENT_MENU,
                                   'benefit_enrollment') == 'hr-core'
    # 菜单进入迁移白名单，避免 init 步骤 7.6 当 stale 物理删除
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS
    assert v546.WORKBENCH in MIGRATION_OWNED_MENUS
    assert v546.ENROLLMENT_MENU in MIGRATION_OWNED_MENUS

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
