# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库、插重复键并查表/权限码。
"""v629 迁移测试：seed_deployments 独立账本表/索引/权限码（AI-L4r）。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v629__seed_deployments as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path, with_permissions=True):
    db_path = tmp_path / 'v629.db'
    conn = sqlite3.connect(str(db_path))
    if with_permissions:
        conn.execute(
            'CREATE TABLE permissions (code TEXT PRIMARY KEY, name TEXT)')
    conn.commit()
    conn.close()
    return db_path


def test_migrate_creates_table_indexes_and_permissions_idempotently(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    # 幂等重跑
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        cols = [row[1] for row in conn.execute('PRAGMA table_info(seed_deployments)')]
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
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO seed_deployments (tenant_id, env, seed_code, '
                'version, seed_sha256, plan_hash, status, applied_by) '
                "VALUES (101, 'staging', 'acme.rating_levels', '1.0.0', ?, ?, "
                "'applied', 'tester')", ('a' * 64, 'c' * 64))
    finally:
        conn.close()


def test_migrate_without_permissions_table_and_rollback(tmp_path):
    db_path = _make_db(tmp_path, with_permissions=False)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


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
