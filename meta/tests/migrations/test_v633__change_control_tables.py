# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查列/索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建权限表并查表/唯一键/权限种子。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v633 迁移测试：governance_change_requests / governance_change_request_targets 与治理权限/角色种子。"""
from __future__ import annotations

import pytest

from meta.migrations import v633__change_control_tables as mig
from meta.core import governance_permissions_contract as gov_perm
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _assert_unique(exc):
    msg = str(exc.value).lower()
    assert 'unique' in msg or 'duplicate' in msg


def _make_conn(tmp_path):
    conn = new_compat_conn('v633.db', tmp_path=tmp_path)
    conn.commit()
    return conn


def _seed_permission_tables(conn):
    pk = ('BIGSERIAL PRIMARY KEY' if getattr(conn, 'is_pg_shim', False)
          else 'INTEGER PRIMARY KEY AUTOINCREMENT')
    conn.execute(
        'CREATE TABLE permissions (id %s, code TEXT UNIQUE NOT NULL, '
        'name TEXT NOT NULL)' % pk)
    conn.execute(
        'CREATE TABLE permission_sets (id %s, code TEXT UNIQUE NOT NULL, '
        'name TEXT NOT NULL, description TEXT, is_active INTEGER DEFAULT 1, '
        'is_system INTEGER DEFAULT 0, created_at DATETIME, '
        'created_by VARCHAR(200))' % pk)
    conn.execute(
        'CREATE TABLE permission_set_permissions (id %s, '
        'permission_set_id INTEGER NOT NULL, permission_id INTEGER NOT NULL, '
        'granted INTEGER NOT NULL DEFAULT 1, created_at DATETIME)' % pk)
    conn.commit()


def test_migrate_creates_tables_indexes_idempotently(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True

        cols = [row[1] for row in conn.execute(
            'PRAGMA table_info(governance_change_requests)')]
        assert cols == list(mig.REQUIRED_COLUMNS)
        target_cols = [row[1] for row in conn.execute(
            'PRAGMA table_info(governance_change_request_targets)')]
        assert target_cols == list(mig.REQUIRED_COLUMNS_TARGETS)
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(governance_change_requests)')}
        assert set(mig.EXPECTED_INDEXES_BY_TABLE[mig.TABLE]) <= indexes
        target_indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(governance_change_request_targets)')}
        assert set(
            mig.EXPECTED_INDEXES_BY_TABLE[mig.TABLE_TARGETS]) <= target_indexes

        conn.execute(
            'INSERT INTO governance_change_requests (change_code, change_type, title, '
            "tenant_id, env, requested_by) VALUES ('CR-production-20261220-abc123', "
            "'extension_package', 't', 1, 'production', 'alice')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO governance_change_requests (change_code, change_type, title, '
                "tenant_id, env, requested_by) VALUES ('CR-production-20261220-abc123', "
                "'extension_package', 't', 1, 'production', 'alice')")
        _assert_unique(exc)
        conn.rollback()
        conn.execute(
            'INSERT INTO governance_change_requests (change_code, change_type, title, '
            "tenant_id, env, requested_by, request_idempotency_key) "
            "VALUES ('CR-production-20261220-abc124', 'extension_package', 't', "
            "1, 'production', 'alice', 'k1')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO governance_change_requests (change_code, change_type, title, '
                "tenant_id, env, requested_by, request_idempotency_key) "
                "VALUES ('CR-production-20261220-abc125', 'extension_package', 't', "
                "1, 'production', 'alice', 'k1')")
        _assert_unique(exc)
        conn.rollback()
    finally:
        conn.close()


def test_permissions_and_release_approver_role_seeded(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        _seed_permission_tables(conn)
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True

        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions')}
        assert {'governance:approve', 'governance:admin'} <= codes
        assert 'registry:publish' not in codes
        role = conn.execute(
            'SELECT id, name, is_active FROM permission_sets WHERE code = ?',
            (mig.ROLE_CODE,)).fetchone()
        assert role is not None and int(role[2]) == 1
        assert role[1] == mig.ROLE_NAME
        grants = {row[0] for row in conn.execute(
            'SELECT p.code FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id = psp.permission_id '
            'WHERE psp.permission_set_id = ?', (role[0],))}
        assert grants == set(gov_perm.GOVERNANCE_ROLE_PERMISSIONS['release_approver'])
        # 幂等重跑与回滚
        assert mig.migrate_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


def test_rollback_removes_tables(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


def test_metadata_schema_matches_runtime_columns():
    from meta.core import schema_metadata
    from meta.core.schema_generator import RUNTIME_MANAGED_TABLES

    for table in mig.TABLES:
        assert table in RUNTIME_MANAGED_TABLES
        doc = schema_metadata.load_schema_document(table)
        fields = schema_metadata.schema_fields(table)
        declared = {str(item.get('db_column') or item.get('id')) for item in fields}
        # 后续 additive 迁移（如 v671）会在 YAML 追加列；本迁移列集合必须是子集
        assert set(mig.REQUIRED_COLUMNS_BY_TABLE[table]) <= declared
        assert doc.get('table_name') == table
        for item in fields:
            assert not item.get('enum_values')
