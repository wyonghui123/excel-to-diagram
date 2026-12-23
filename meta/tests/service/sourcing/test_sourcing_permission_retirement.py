# -*- coding: utf-8 -*-
"""[TP-33 2026-11-21] 双段权限码退役（v343）回归。"""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

# 仅用于预置一条历史角色授权（ORM 无对应入口），守卫放行仅限本文件。
ALLOW_RAW_SQL = True

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / 'migrations'

DDL = """
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
    resource_type TEXT, action TEXT, description TEXT, resource_id INTEGER,
    scope TEXT, created_by TEXT, updated_by TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE menus (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, bo_bindings TEXT,
    required_permissions TEXT, parent_menu TEXT, icon TEXT, color TEXT,
    description TEXT, sort_order INTEGER, is_active INTEGER,
    show_in_sidebar INTEGER, auto_generated INTEGER);
CREATE TABLE menu_permissions (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, required_any_permission INTEGER,
    parent_menu TEXT, icon TEXT, sort_order INTEGER, is_active INTEGER,
    data_permission_hint TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE role_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, role_id INTEGER, permission_id INTEGER,
    granted INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, permission_set_id INTEGER,
    permission_id INTEGER, granted INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE permission_bundles (
    bundle_code TEXT PRIMARY KEY, bundle_name TEXT, description TEXT,
    menu_permissions TEXT, function_permissions TEXT,
    data_permission_template TEXT, is_active INTEGER, is_system INTEGER,
    created_at TEXT, updated_at TEXT);
"""

EXPECTED = {
    'sourcing-rule-management': [
        'sourcing_rule:create', 'sourcing_rule:read',
        'sourcing_rule:update', 'sourcing_rule:delete'],
    'sourcing-mode-policy-management': [
        'sourcing_mode_policy:create', 'sourcing_mode_policy:read',
        'sourcing_mode_policy:update', 'sourcing_mode_policy:delete'],
}


def _load(filename, name):
    spec = importlib.util.spec_from_file_location(name, MIGRATIONS_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


v107 = _load('v107__sourcing_rule_menu.py', 'v107_retire')
v343 = _load('v343__sourcing_permission_retirement.py', 'v343_retire')


def _prepare_db(tmp_path):
    db_path = tmp_path / 'retire.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    assert v107.migrate(db_path) is True
    return db_path


def _scalar(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def _menu_codes(db_path, table, menu_code):
    conn = sqlite3.connect(str(db_path))
    try:
        raw = conn.execute(
            'SELECT required_permissions FROM {0} WHERE menu_code=?'.format(table),
            (menu_code,)).fetchone()[0]
    finally:
        conn.close()
    return json.loads(raw)


def test_retire_removes_legacy_and_keeps_single(tmp_path):
    db_path = _prepare_db(tmp_path)
    assert v343.verify(db_path) is False

    assert v343.migrate(db_path) is True
    assert v343.migrate(db_path) is True  # 双跑幂等
    assert v343.verify(db_path) is True

    assert _scalar(db_path, 'SELECT COUNT(*) FROM permissions') == 8
    for table in ('menus', 'menu_permissions'):
        for menu_code, expected in EXPECTED.items():
            assert _menu_codes(db_path, table, menu_code) == expected


def test_retire_remaps_role_grant(tmp_path):
    db_path = _prepare_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        legacy_id = conn.execute(
            "SELECT id FROM permissions WHERE code='sourcing_rule:sourcing_rule_create'"
        ).fetchone()[0]
        conn.execute(
            'INSERT INTO role_permissions (role_id, permission_id, granted) '
            'VALUES (?, ?, 1)', (99, legacy_id))
        conn.commit()
    finally:
        conn.close()

    assert v343.migrate(db_path) is True

    rows = sqlite3.connect(str(db_path)).execute(
        'SELECT p.code, rp.granted FROM role_permissions rp '
        'JOIN permissions p ON p.id = rp.permission_id').fetchall()
    assert ('sourcing_rule:create', 1) in rows
    assert _scalar(db_path, 'SELECT COUNT(*) FROM permissions') == 8


def test_retire_rewrites_permission_bundle_text(tmp_path):
    db_path = _prepare_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO permission_bundles (bundle_code, bundle_name, "
            "function_permissions) VALUES (?, ?, ?)",
            ('sourcing_bundle', '寻源权限包',
             '["sourcing_rule:sourcing_rule_create","sourcing_rule:sourcing_rule_list"]'))
        conn.commit()
    finally:
        conn.close()

    assert v343.migrate(db_path) is True
    text = _scalar(db_path, 'SELECT function_permissions FROM permission_bundles')
    assert 'sourcing_rule:create' in text
    assert 'sourcing_rule:sourcing_rule_' not in text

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
