# ALLOW_RAW_SQL: 迁移用例在用例级隔离库自建迁移前最小旧表
# ALLOW_SQLITE_SYNTAX: 旧基线 DDL 用 AUTOINCREMENT（按 is_pg_shim 换 BIGSERIAL），并用 PRAGMA table_info 校验列
# -*- coding: utf-8 -*-
"""v599 迁移测试：技能与能力 5 表 + 3 表扩展列 + 7 枚举 + 3 权限 + 3 菜单。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §10.1 / AC12
"""
import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v599__hcm_skills_metadata as v599
from meta.migrations._migration_schema import has_table
from meta.tests.test_db_support import new_compat_conn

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


def _make_conn(tmp_path):
    conn = new_compat_conn('skills_v599.db', tmp_path=tmp_path)
    ddl = _OLD_DDL
    if getattr(conn, 'is_pg_shim', False):
        ddl = ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    for stmt in ddl.split(';'):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute(
        "INSERT INTO skills (id, code, name) VALUES (1, 'OLD', '旧技能')")
    conn.execute(
        "INSERT INTO person_skills (id, holder_party_id, skill_id, acquired_date) "
        "VALUES (1, 1, 1, '2026-01-01')")
    conn.execute(
        "INSERT INTO skill_requirements (id, skill_id, scope_type, scope_id, "
        "effective_start_date) VALUES (1, 1, 'job', 1, '2026-01-01')")
    if getattr(conn, 'is_pg_shim', False):
        for table in ('skills', 'person_skills', 'skill_requirements'):
            conn.execute(
                "SELECT setval(pg_get_serial_sequence('%s', 'id'), "
                "(SELECT COALESCE(MAX(id), 1) FROM %s))" % (table, table))
    conn.commit()
    return conn


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def test_migrate_verify_and_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v599.migrate_conn(conn) is True
        conn.commit()
        assert v599.verify_conn(conn) is True

        for table in v599.TABLE_NAMES:
            assert has_table(conn, table)
        for table, columns in v599.EXTEND_COLUMNS.items():
            existing = _columns(conn, table)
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

        # 幂等重跑
        assert v599.migrate_conn(conn) is True
        conn.commit()
        assert v599.verify_conn(conn) is True
    finally:
        conn.close()


def test_rollback_refuses_when_new_table_non_empty(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v599.migrate_conn(conn) is True
        conn.commit()
        conn.execute(
            "INSERT INTO skill_aliases (skill_id, alias, normalized_alias) "
            "VALUES (1, 'x', 'x')")
        conn.commit()
        assert v599.rollback_conn(conn) is False
        conn.rollback()
        assert v599.verify_conn(conn) is True
    finally:
        conn.close()


def test_rollback_cleans_metadata_when_empty(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v599.migrate_conn(conn) is True
        conn.commit()
        assert v599.rollback_conn(conn) is True
        conn.commit()
        for table in v599.TABLE_NAMES:
            assert not has_table(conn, table)
        assert conn.execute(
            'SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
    finally:
        conn.close()
