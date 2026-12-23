# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/索引/权限种子。
"""v633 迁移测试：governance_change_requests / governance_change_request_targets 与治理权限/角色种子。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v633__change_control_tables as mig
from meta.core import governance_permissions_contract as gov_perm

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v633.db'
    conn = sqlite3.connect(str(db_path))
    conn.commit()
    conn.close()
    return db_path


def _seed_permission_tables(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL
            );
            CREATE TABLE permission_sets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                is_active INTEGER DEFAULT 1,
                is_system INTEGER DEFAULT 0,
                created_at DATETIME,
                created_by VARCHAR(200)
            );
            CREATE TABLE permission_set_permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                permission_set_id INTEGER NOT NULL,
                permission_id INTEGER NOT NULL,
                granted INTEGER NOT NULL DEFAULT 1,
                created_at DATETIME
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_migrate_creates_tables_indexes_idempotently(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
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
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO governance_change_requests (change_code, change_type, title, '
                "tenant_id, env, requested_by) VALUES ('CR-production-20261220-abc123', "
                "'extension_package', 't', 1, 'production', 'alice')")
        conn.execute(
            'INSERT INTO governance_change_requests (change_code, change_type, title, '
            "tenant_id, env, requested_by, request_idempotency_key) "
            "VALUES ('CR-production-20261220-abc124', 'extension_package', 't', "
            "1, 'production', 'alice', 'k1')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO governance_change_requests (change_code, change_type, title, '
                "tenant_id, env, requested_by, request_idempotency_key) "
                "VALUES ('CR-production-20261220-abc125', 'extension_package', 't', "
                "1, 'production', 'alice', 'k1')")
    finally:
        conn.close()


def test_permissions_and_release_approver_role_seeded(tmp_path):
    db_path = _make_db(tmp_path)
    _seed_permission_tables(db_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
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
    finally:
        conn.close()
    # 幂等重跑与回滚
    assert mig.migrate(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


def test_rollback_removes_tables(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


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
