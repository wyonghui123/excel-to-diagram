# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/权限种子。
"""v666 迁移测试：package_registry_artifacts + registry:publish 权限种子。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v666__package_registry_tables as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v666.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT UNIQUE, '
        'name TEXT, description TEXT, category TEXT)')
    conn.commit()
    conn.close()
    return db_path


def test_migrate_verify_idempotent_and_rollback(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


def test_unique_version_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO package_registry_artifacts (publisher, namespace, '
            'package_code, package_version, package_sha256) VALUES '
            "('acme','acme.industry','acme.industry.erp','1.0.0', ?)",
            ('a' * 64,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO package_registry_artifacts (publisher, namespace, '
                'package_code, package_version, package_sha256) VALUES '
                "('acme','acme.industry','acme.industry.erp','1.0.0', ?)",
                ('b' * 64,))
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


# --- P2 PG 兼容（批 67）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
