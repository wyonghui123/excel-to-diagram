# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在临时库手写 menus / menu_permissions / permissions 最小 DDL。
"""v546：福利工作台 + 参保独立菜单 + 菜单权限 + 权限码。"""

import json

import pytest

from meta.core import menu_layering
from meta.migrations import v546__hcm_benefits_menu as v546
from meta.tests import test_db_support as _tds

DDL = [
    'CREATE TABLE menus ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'menu_code VARCHAR(200) UNIQUE NOT NULL, menu_name VARCHAR(200) NOT NULL, '
    "menu_path VARCHAR(500), page_type VARCHAR(200) NOT NULL DEFAULT 'object_list', "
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


@pytest.fixture
def conn(tmp_path):
    c = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        c.execute(ddl)
    # 既有分组行（apply_layering 建）
    c.execute(
        "INSERT INTO menus (menu_code, menu_name, parent_menu, show_in_sidebar) "
        "VALUES ('hr-core', '人事管理', '', 1)")
    c.commit()
    yield c
    c.close()


def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _exec(conn, sql, params=()):
    conn.execute(sql, params)
    conn.commit()


def test_菜单树两层且上架(conn):
    assert v546.migrate_conn(conn) is True
    rows = dict(_rows(conn,
                      'SELECT menu_code, parent_menu FROM menus '
                      "WHERE menu_code LIKE 'benefit-%'"))
    assert rows == {v546.WORKBENCH: 'hr-core', v546.ENROLLMENT_MENU: 'hr-core'}
    workbench = _rows(conn, 'SELECT page_type, is_active, show_in_sidebar, '
                            'object_types FROM menus WHERE menu_code=?',
                      (v546.WORKBENCH,))[0]
    assert workbench[0] == 'custom_page'
    assert workbench[1] == 1
    assert workbench[2] == 0
    assert set(json.loads(workbench[3])) == set(v546.CONFIG_OBJECTS)
    enrollment = _rows(conn, 'SELECT page_type, primary_object_type FROM menus '
                             'WHERE menu_code=?', (v546.ENROLLMENT_MENU,))[0]
    assert enrollment == ('object_list', 'benefit_enrollment')
    assert v546.verify_conn(conn) is True


def test_菜单权限绑定(conn):
    assert v546.migrate_conn(conn) is True
    rows = dict(_rows(conn,
                      'SELECT menu_code, required_permissions FROM menu_permissions'))
    assert set(rows) == {v546.WORKBENCH, v546.ENROLLMENT_MENU}
    assert json.loads(rows[v546.WORKBENCH]) == ['benefit_plan:read']
    assert json.loads(rows[v546.ENROLLMENT_MENU]) == ['benefit_enrollment:read']


def test_权限码登记齐备(conn):
    assert v546.migrate_conn(conn) is True
    codes = {row[0] for row in _rows(conn, 'SELECT code FROM permissions')}
    assert {code for code, _name in v546.PERMISSION_CODES} <= codes
    assert 'benefit_plan:read' in codes
    assert 'benefit_enrollment:activate' in codes
    assert 'benefit_contribution:read' in codes


def test_重复执行幂等(conn):
    assert v546.migrate_conn(conn) is True
    assert v546.migrate_conn(conn) is True
    assert v546.verify_conn(conn) is True
    assert len(_rows(conn,
                     "SELECT id FROM menus WHERE menu_code LIKE 'benefit-%'")) == 2
    assert len(_rows(conn,
                     'SELECT menu_code FROM menu_permissions')) == 2
    assert len(_rows(conn, 'SELECT id FROM permissions')) == len(v546.PERMISSION_CODES)


def test_孤儿菜单权限不通过(conn):
    assert v546.migrate_conn(conn) is True
    _exec(conn,
          "INSERT INTO menu_permissions (menu_code, menu_name, menu_path) "
          "VALUES ('ghost-menu', '幽灵', '/ghost')")
    assert v546.verify_conn(conn) is False


def test_配置对象出现菜单行不通过(conn):
    assert v546.migrate_conn(conn) is True
    _exec(conn,
          'INSERT INTO menus (menu_code, menu_name, primary_object_type, parent_menu) '
          "VALUES ('benefit_plan-list', '福利计划', 'benefit_plan', 'hr-core')")
    assert v546.verify_conn(conn) is False


def test_回滚撤销菜单与权限码(conn):
    assert v546.migrate_conn(conn) is True
    assert v546.rollback_conn(conn) is True
    conn.commit()
    assert _rows(conn,
                 "SELECT id FROM menus WHERE menu_code LIKE 'benefit-%'") == []
    assert _rows(conn, 'SELECT menu_code FROM menu_permissions') == []
    assert _rows(conn, 'SELECT code FROM permissions') == []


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
