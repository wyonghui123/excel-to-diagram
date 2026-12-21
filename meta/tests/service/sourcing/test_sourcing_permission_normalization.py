# -*- coding: utf-8 -*-
"""[TP-31 2026-11-21] 存量寻源菜单权限单段归一（v342）回归。

用 v107 的模块函数预置历史双段数据，测试文件内不直接写 raw SQL。
"""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / 'migrations'

DDL = """
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
    resource_type TEXT, action TEXT);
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
"""


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(
        name, MIGRATIONS_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


v107 = _load('v107_menu', 'v107__sourcing_rule_menu.py')
v342 = _load('v342_single_segment', 'v342__sourcing_permission_single_segment.py')

MENU_CODES = ('sourcing-rule-management', 'sourcing-mode-policy-management')
EXPECTED = {
    'sourcing-rule-management': [
        'sourcing_rule:create', 'sourcing_rule:read',
        'sourcing_rule:update', 'sourcing_rule:delete'],
    'sourcing-mode-policy-management': [
        'sourcing_mode_policy:create', 'sourcing_mode_policy:read',
        'sourcing_mode_policy:update', 'sourcing_mode_policy:delete'],
}

# v107 预置的 10 条双段码（归一后必须仍然保留）
LEGACY_CODES = (
    'sourcing_rule:sourcing_rule_create', 'sourcing_rule:sourcing_rule_read',
    'sourcing_rule:sourcing_rule_update', 'sourcing_rule:sourcing_rule_delete',
    'sourcing_rule:sourcing_rule_list',
    'sourcing_mode_policy:sourcing_mode_policy_create',
    'sourcing_mode_policy:sourcing_mode_policy_read',
    'sourcing_mode_policy:sourcing_mode_policy_update',
    'sourcing_mode_policy:sourcing_mode_policy_delete',
    'sourcing_mode_policy:sourcing_mode_policy_list',
)


def _prepare_db(tmp_path):
    db_path = tmp_path / 'sourcing.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    assert v107.migrate(db_path) is True
    return db_path


def _menu_json(db_path, table, menu_code):
    conn = sqlite3.connect(str(db_path))
    try:
        raw = conn.execute(
            'SELECT required_permissions FROM {0} WHERE menu_code=?'.format(table),
            (menu_code,)).fetchone()[0]
    finally:
        conn.close()
    return json.loads(raw)


@pytest.mark.parametrize('code,expected', [
    ('sourcing_rule:sourcing_rule_create', 'sourcing_rule:create'),
    ('sourcing_rule:sourcing_rule_read', 'sourcing_rule:read'),
    ('sourcing_rule:sourcing_rule_update', 'sourcing_rule:update'),
    ('sourcing_rule:sourcing_rule_delete', 'sourcing_rule:delete'),
    ('sourcing_rule:sourcing_rule_list', 'sourcing_rule:read'),
    ('sourcing_mode_policy:sourcing_mode_policy_list', 'sourcing_mode_policy:read'),
    ('sourcing_rule:create', 'sourcing_rule:create'),
    ('supplier_negotiation:read', 'supplier_negotiation:read'),
])
def test_normalize_code_is_idempotent(code, expected):
    assert v342.normalize_code(code) == expected
    assert v342.normalize_code(expected) == expected


def test_normalize_permissions_dedupes_list_alias():
    raw = json.dumps([
        'sourcing_rule:sourcing_rule_read',
        'sourcing_rule:sourcing_rule_list',
        'sourcing_rule:sourcing_rule_create',
    ])
    assert json.loads(v342.normalize_required_permissions(raw)) == [
        'sourcing_rule:read', 'sourcing_rule:create']


def test_migrate_normalizes_menus_and_keeps_double_segment(tmp_path):
    db_path = _prepare_db(tmp_path)

    assert v342.migrate(db_path) is True
    assert v342.migrate(db_path) is True  # 双跑幂等

    for table in ('menus', 'menu_permissions'):
        for menu_code in MENU_CODES:
            assert _menu_json(db_path, table, menu_code) == EXPECTED[menu_code]

    conn = sqlite3.connect(str(db_path))
    try:
        single = conn.execute(
            "SELECT code FROM permissions WHERE code IN (?,?,?,?,?,?,?,?)",
            tuple(code for codes in EXPECTED.values() for code in codes)
        ).fetchall()
        placeholders = ','.join('?' * len(LEGACY_CODES))
        legacy = conn.execute(
            'SELECT COUNT(*) FROM permissions WHERE code IN ({0})'.format(
                placeholders), LEGACY_CODES).fetchone()[0]
    finally:
        conn.close()
    assert len(single) == 8
    assert legacy == 10  # 双段码保留，不删除


def test_verify_fails_before_normalization(tmp_path):
    db_path = _prepare_db(tmp_path)
    assert v342.verify(db_path) is False
    assert v342.migrate(db_path) is True
    assert v342.verify(db_path) is True


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
