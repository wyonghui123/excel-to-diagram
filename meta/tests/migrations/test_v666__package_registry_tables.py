# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库建 permissions 表并用 PRAGMA 查索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v666 迁移测试：package_registry_artifacts + registry:publish 权限种子。"""
from __future__ import annotations

import pytest

from meta.migrations import v666__package_registry_tables as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _make_conn(tmp_path):
    conn = new_compat_conn('v666.db', tmp_path=tmp_path)
    pk = ('BIGSERIAL PRIMARY KEY' if getattr(conn, 'is_pg_shim', False)
          else 'INTEGER PRIMARY KEY AUTOINCREMENT')
    conn.execute(
        'CREATE TABLE permissions (id %s, code TEXT UNIQUE, '
        'name TEXT, description TEXT, category TEXT)' % pk)
    conn.commit()
    return conn


def test_migrate_verify_idempotent_and_rollback(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


def test_unique_version_and_indexes(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        conn.execute(
            'INSERT INTO package_registry_artifacts (publisher, namespace, '
            'package_code, package_version, package_sha256) VALUES '
            "('acme','acme.industry','acme.industry.erp','1.0.0', ?)",
            ('a' * 64,))
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO package_registry_artifacts (publisher, namespace, '
                'package_code, package_version, package_sha256) VALUES '
                "('acme','acme.industry','acme.industry.erp','1.0.0', ?)",
                ('b' * 64,))
        msg = str(exc.value).lower()
        assert 'unique' in msg or 'duplicate' in msg
        conn.rollback()
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(package_registry_artifacts)')}
        assert set(mig.EXPECTED_INDEXES_BY_TABLE[mig.TABLE]) <= indexes
        row = conn.execute(
            'SELECT code FROM permissions WHERE code = ?',
            ('registry:publish',)).fetchone()
        assert row is not None
    finally:
        conn.close()


def test_metadata_schema_matches_runtime_columns():
    from meta.core import schema_metadata
    from meta.core.schema_generator import RUNTIME_MANAGED_TABLES

    assert mig.TABLE in RUNTIME_MANAGED_TABLES
    fields = schema_metadata.schema_fields(mig.TABLE)
    declared = {
        str(item.get('db_column') or item.get('id')) for item in fields}
    assert set(mig.REQUIRED_COLUMNS) == declared
    for item in fields:
        assert not item.get('enum_values')
