# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 分支保留 :memory:
# ALLOW_RAW_SQL: 自建最小 menus/permissions/type_definitions 表验证种子落库
"""[C3 / TP-28 2026-11-21] seeds.menus 展示字段落库与权限码联动校验。"""
import importlib.util
import json
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import SeedDeclaration, check_declaration
from meta.core.seed_generator import render_migration

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT);
CREATE TABLE permissions (
    code TEXT PRIMARY KEY, name TEXT);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, bo_bindings TEXT,
    required_permissions TEXT, required_any_permission {any_perm_type},
    data_permission_hint TEXT, page_config TEXT, parent_menu TEXT,
    icon TEXT, color TEXT, description TEXT, sort_order INTEGER,
    is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER);
"""


@pytest.fixture(autouse=True)
def _compat_tenant_guard(monkeypatch):
    # 最小菜单夹具表无 tenant_id 列，PG 严格口径下按兼容口径放行（与旧库兼容）
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')

MENU = {
    'menu_code': 'demo-menu',
    'menu_name': '演示菜单',
    'menu_path': '/demo-objs',
    'page_type': 'object_list',
    'primary_object_type': 'demo_obj',
    'object_types': ['demo_obj'],
    'bo_bindings': [{'bo_id': 'demo_obj', 'role': 'primary'}],
    'required_permissions': ['demo_obj:read'],
    'parent_menu': 'demo-root',
    'icon': 'Files',
    'color': '#10b981',
    'description': '演示：列表 / 详情',
    'sort_order': 40,
    'show_in_sidebar': 0,
    'auto_generated': 0,
    'data_permission_hint': {'level': 'tenant'},
}


def _decl(menus=(MENU,), permissions=('demo_obj:read',)):
    return SeedDeclaration(
        bo='demo_obj', source='demo.yaml',
        permissions=permissions, menus=menus)


def _load_module(tmp_path, decl, name='seed_demo_menu'):
    path = tmp_path / (name + '.py')
    path.write_text(render_migration(decl), encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_conn(tmp_path):
    """每例独立连接：PG 隔离 schema / SQLite 内存库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('demo.db', tmp_path=tmp_path)
        any_perm_type = 'TEXT'  # PG 严格列类型：兼容旧库文本 JSON 形态
    else:
        conn = sqlite3.connect(':memory:')
        any_perm_type = 'INTEGER'
    conn.row_factory = sqlite3.Row
    for stmt in DDL.format(any_perm_type=any_perm_type).split(';'):
        if stmt.strip():
            conn.execute(stmt)
    conn.commit()
    return conn


def _menu_row(conn):
    return conn.execute('SELECT * FROM menus WHERE menu_code=?',
                        ('demo-menu',)).fetchone()


def test_menu_fields_written_and_idempotent(tmp_path):
    decl = _decl()
    conn = _make_conn(tmp_path)
    module = _load_module(tmp_path, decl)

    assert module.migrate_conn(conn) is True
    row = _menu_row(conn)
    assert row['icon'] == 'Files'
    assert row['color'] == '#10b981'
    assert row['description'] == '演示：列表 / 详情'
    assert row['sort_order'] == 40
    assert row['show_in_sidebar'] == 0
    assert row['auto_generated'] == 0
    assert row['is_active'] == 1
    assert str(row['required_any_permission']) == '0'
    assert json.loads(row['data_permission_hint']) == {'level': 'tenant'}
    assert json.loads(row['required_permissions']) == ['demo_obj:read']

    assert module.migrate_conn(conn) is True
    total = conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0]
    errors = [item for item in check_declaration(decl, conn)
              if item.level == 'ERROR']
    assert total == 1
    assert errors == []


def test_required_any_permission_list_is_dumped(tmp_path):
    menu = dict(MENU, menu_code='demo-menu-any',
                required_any_permission=['demo_obj:read', 'demo_obj:update'])
    decl = _decl(menus=(menu,))
    conn = _make_conn(tmp_path)
    module = _load_module(tmp_path, decl, name='seed_demo_any')
    assert module.migrate_conn(conn) is True

    row = conn.execute('SELECT required_any_permission FROM menus '
                       'WHERE menu_code=?', ('demo-menu-any',)).fetchone()
    assert json.loads(row['required_any_permission']) == [
        'demo_obj:read', 'demo_obj:update']


def test_missing_required_permission_reports_error(tmp_path):
    conn = _make_conn(tmp_path)
    _load_module(tmp_path, _decl()).migrate_conn(conn)

    menu = dict(MENU, required_permissions=['demo_obj:read', 'demo_obj:publish'])
    errors = [item for item in check_declaration(_decl(menus=(menu,)), conn)
              if item.level == 'ERROR']
    assert len(errors) == 1
    assert errors[0].item.endswith('required_permissions.demo_obj:publish')


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
