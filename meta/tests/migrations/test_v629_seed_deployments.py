# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库建 permissions 表并用 PRAGMA 查列/索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建 permissions 表并插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v629 迁移测试：seed_deployments 独立账本表/索引/权限码（AI-L4r）。"""
from __future__ import annotations

import pytest

from meta.migrations import v629__seed_deployments as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _make_conn(tmp_path, with_permissions=True):
    conn = new_compat_conn('v629.db', tmp_path=tmp_path)
    if with_permissions:
        conn.execute(
            'CREATE TABLE permissions (code TEXT PRIMARY KEY, name TEXT)')
    conn.commit()
    return conn


def _raise_has_unique(exc):
    msg = str(exc.value).lower()
    assert 'unique' in msg or 'duplicate' in msg


def test_migrate_creates_table_indexes_and_permissions_idempotently(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        # 幂等重跑
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True

        cols = [row[1] for row in conn.execute(
            'PRAGMA table_info(seed_deployments)')]
        assert cols == list(mig.REQUIRED_COLUMNS)
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(seed_deployments)')}
        assert set(mig.EXPECTED_INDEXES) <= indexes
        perms = {row[0] for row in conn.execute('SELECT code FROM permissions')}
        assert {'master_data:read', 'master_data:write'} <= perms
        # 唯一键防止同发布键重复
        conn.execute(
            'INSERT INTO seed_deployments (tenant_id, env, seed_code, version, '
            'seed_sha256, plan_hash, status, applied_by) '
            "VALUES (101, 'staging', 'acme.rating_levels', '1.0.0', ?, ?, "
            "'applied', 'tester')", ('a' * 64, 'b' * 64))
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO seed_deployments (tenant_id, env, seed_code, '
                'version, seed_sha256, plan_hash, status, applied_by) '
                "VALUES (101, 'staging', 'acme.rating_levels', '1.0.0', ?, ?, "
                "'applied', 'tester')", ('a' * 64, 'c' * 64))
        _raise_has_unique(exc)
        conn.rollback()
    finally:
        conn.close()


def test_migrate_without_permissions_table_and_rollback(tmp_path):
    conn = _make_conn(tmp_path, with_permissions=False)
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

    assert 'seed_deployments' in RUNTIME_MANAGED_TABLES
    doc = schema_metadata.load_schema_document('seed_deployments')
    fields = schema_metadata.schema_fields('seed_deployments')
    declared = {str(item.get('db_column') or item.get('id')) for item in fields}
    assert set(mig.REQUIRED_COLUMNS) == declared
    assert doc.get('table_name') == 'seed_deployments'
    semantics = doc.get('semantics') or {}
    assert semantics.get('category') == 'business_config'
