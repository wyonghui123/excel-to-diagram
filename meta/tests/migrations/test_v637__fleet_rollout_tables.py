# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/索引。
"""v637 迁移测试：rollout_plans / rollout_steps。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v637__fleet_rollout_tables as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v637.db'
    sqlite3.connect(str(db_path)).close()
    return db_path


def test_migrate_verify_idempotent_and_rollback(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


def test_unique_constraints_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO rollout_plans (change_request_id, strategy, status, '
            'created_at) VALUES (1, ?, ?, ?)', ('rings', 'draft', 'now'))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO rollout_plans (change_request_id, strategy, '
                'status, created_at) VALUES (1, ?, ?, ?)',
                ('rings', 'draft', 'now'))
        conn.execute(
            "INSERT INTO rollout_steps (rollout_plan_id, sequence, ring_code, "
            "tenant_id, env, status) VALUES (1, 1, 'canary', 101, "
            "'production', 'pending')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO rollout_steps (rollout_plan_id, sequence, "
                "ring_code, tenant_id, env, status) VALUES (1, 1, 'canary', "
                "102, 'production', 'pending')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO rollout_steps (rollout_plan_id, sequence, "
                "ring_code, tenant_id, env, status) VALUES (1, 2, 'canary', "
                "101, 'production', 'pending')")
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(rollout_steps)')}
        assert set(mig.EXPECTED_INDEXES_BY_TABLE[mig.TABLE_STEPS]) <= indexes
    finally:
        conn.close()


def test_metadata_schema_matches_runtime_columns():
    from meta.core import schema_metadata
    from meta.core.schema_generator import RUNTIME_MANAGED_TABLES

    for table in mig.TABLES:
        assert table in RUNTIME_MANAGED_TABLES
        fields = schema_metadata.schema_fields(table)
        declared = {
            str(item.get('db_column') or item.get('id')) for item in fields}
        # 后续 additive 迁移（如 v671）会在 YAML 追加列；本迁移列集合必须是子集
        assert set(mig.REQUIRED_COLUMNS_BY_TABLE[table]) <= declared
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
