# -*- coding: utf-8 -*-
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
    required_permissions TEXT, required_any_permission INTEGER,
    data_permission_hint TEXT, page_config TEXT, parent_menu TEXT,
    icon TEXT, color TEXT, description TEXT, sort_order INTEGER,
    is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER);
"""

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


def _make_db(tmp_path):
    db_path = tmp_path / 'demo.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _menu_row(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute('SELECT * FROM menus WHERE menu_code=?',
                            ('demo-menu',)).fetchone()
    finally:
        conn.close()


def test_menu_fields_written_and_idempotent(tmp_path):
    decl = _decl()
    db_path = _make_db(tmp_path)
    module = _load_module(tmp_path, decl)

    assert module.migrate(db_path) is True
    row = _menu_row(db_path)
    assert row['icon'] == 'Files'
    assert row['color'] == '#10b981'
    assert row['description'] == '演示：列表 / 详情'
    assert row['sort_order'] == 40
    assert row['show_in_sidebar'] == 0
    assert row['auto_generated'] == 0
    assert row['is_active'] == 1
    assert row['required_any_permission'] == 0
    assert json.loads(row['data_permission_hint']) == {'level': 'tenant'}
    assert json.loads(row['required_permissions']) == ['demo_obj:read']

    assert module.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        total = conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0]
        errors = [item for item in check_declaration(decl, conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
    assert total == 1
    assert errors == []


def test_required_any_permission_list_is_dumped(tmp_path):
    menu = dict(MENU, menu_code='demo-menu-any',
                required_any_permission=['demo_obj:read', 'demo_obj:update'])
    decl = _decl(menus=(menu,))
    db_path = _make_db(tmp_path)
    assert _load_module(tmp_path, decl, name='seed_demo_any').migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute('SELECT required_any_permission FROM menus '
                           'WHERE menu_code=?', ('demo-menu-any',)).fetchone()
    finally:
        conn.close()
    assert json.loads(row['required_any_permission']) == [
        'demo_obj:read', 'demo_obj:update']


def test_missing_required_permission_reports_error(tmp_path):
    db_path = _make_db(tmp_path)
    _load_module(tmp_path, _decl()).migrate(db_path)

    menu = dict(MENU, required_permissions=['demo_obj:read', 'demo_obj:publish'])
    conn = sqlite3.connect(str(db_path))
    try:
        errors = [item for item in check_declaration(_decl(menus=(menu,)), conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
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
