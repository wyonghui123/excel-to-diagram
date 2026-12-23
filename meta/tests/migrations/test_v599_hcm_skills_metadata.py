# ALLOW_RAW_SQL: 迁移用例在临时库自建迁移前最小旧表
# -*- coding: utf-8 -*-
"""v599 迁移测试：技能与能力 5 表 + 3 表扩展列 + 7 枚举 + 3 权限 + 3 菜单。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §10.1 / AC12
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v599__hcm_skills_metadata as v599

_OLD_DDL = """
CREATE TABLE skills (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL, name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'trade',
    parent_id INTEGER,
    requires_certification INTEGER NOT NULL DEFAULT 0,
    default_validity_months INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    description TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (tenant_id, code)
);
CREATE TABLE person_skills (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL, holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL, level INTEGER NOT NULL DEFAULT 1,
    acquired_date TEXT NOT NULL, expiry_date TEXT,
    status TEXT NOT NULL DEFAULT 'unverified',
    verification_status TEXT NOT NULL DEFAULT 'not_verified',
    verification_source TEXT, verified_at TEXT, verified_by INTEGER,
    next_review_date TEXT,
    source TEXT NOT NULL DEFAULT 'self_report', evidence_ref TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (holder_party_id, skill_id, acquired_date)
);
CREATE TABLE skill_requirements (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL, scope_type TEXT NOT NULL, scope_id INTEGER NOT NULL,
    min_level INTEGER, is_mandatory INTEGER DEFAULT 1,
    is_require_valid INTEGER DEFAULT 1,
    effective_start_date TEXT NOT NULL, effective_end_date TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (skill_id, scope_type, scope_id, effective_start_date)
);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT,
    sort_order INTEGER, is_active INTEGER, is_system INTEGER, created_at TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, required_permissions TEXT,
    parent_menu TEXT, icon TEXT, description TEXT, sort_order INTEGER,
    is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER);
CREATE TABLE menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, parent_menu TEXT, icon TEXT,
    sort_order INTEGER, is_active INTEGER);
"""


def _db(tmp_path):
    path = tmp_path / 'skills_v599.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_OLD_DDL)
    conn.execute(
        "INSERT INTO skills (code, name) VALUES ('OLD', '旧技能')")
    conn.execute(
        "INSERT INTO person_skills (holder_party_id, skill_id, acquired_date) "
        "VALUES (1, 1, '2026-01-01')")
    conn.execute(
        "INSERT INTO skill_requirements (skill_id, scope_type, scope_id, "
        "effective_start_date) VALUES (1, 'job', 1, '2026-01-01')")
    conn.commit()
    conn.close()
    return str(path)


def _columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}
    finally:
        conn.close()


def test_migrate_verify_and_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v599.migrate(path) is True
    assert v599.verify(path) is True

    conn = sqlite3.connect(path)
    try:
        for table in v599.TABLE_NAMES:
            assert conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
        for table, columns in v599.EXTEND_COLUMNS.items():
            existing = _columns(path, table)
            for name, _ddl in columns:
                assert name in existing
        # 存量行取默认值
        assert conn.execute(
            "SELECT skill_type FROM skills WHERE code='OLD'").fetchone()[0] == \
            'specialist'
        assert conn.execute(
            'SELECT is_critical FROM skill_requirements').fetchone()[0] == 0
        # 枚举
        assert conn.execute(
            'SELECT COUNT(*) FROM enum_types WHERE id IN (%s)'
            % ', '.join('?' for _ in v599.NEW_ENUMS),
            [item[0] for item in v599.NEW_ENUMS]).fetchone()[0] == len(v599.NEW_ENUMS)
        codes = {r[0] for r in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id='skill_evidence_type'")}
        assert {'certificate', 'assessment', 'course',
                'endorsement_peer'} <= codes
        # 权限与菜单
        perms = {r[0] for r in conn.execute('SELECT code FROM permissions')}
        assert perms == {'skill:manage', 'skill:verify', 'skill:read'}
        menus = {r[0]: (r[1], r[2]) for r in conn.execute(
            'SELECT menu_code, parent_menu, is_active FROM menus')}
        assert set(menus) == {'skill-requirements', 'skill-verification',
                              'skill-my-skills', 'skill-team-overview'}
        assert all(parent == 'hr-core' and active == 1
                   for parent, active in menus.values())
        overview = conn.execute(
            "SELECT required_permissions FROM menus "
            "WHERE menu_code='skill-team-overview'").fetchone()
        assert 'skill:read' in overview[0]
        assert conn.execute(
            'SELECT COUNT(*) FROM menu_permissions').fetchone()[0] == 4
    finally:
        conn.close()

    # 幂等重跑
    assert v599.migrate(path) is True
    assert v599.verify(path) is True


def test_rollback_refuses_when_new_table_non_empty(tmp_path):
    path = _db(tmp_path)
    assert v599.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO skill_aliases (skill_id, alias, normalized_alias) "
            "VALUES (1, 'x', 'x')")
        conn.commit()
    finally:
        conn.close()
    assert v599.rollback(path) is False
    assert v599.verify(path) is True


def test_rollback_cleans_metadata_when_empty(tmp_path):
    path = _db(tmp_path)
    assert v599.migrate(path) is True
    assert v599.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        for table in v599.TABLE_NAMES:
            assert conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone() is None
        assert conn.execute(
            'SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
    finally:
        conn.close()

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
