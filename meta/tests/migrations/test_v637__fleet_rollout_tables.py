# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v637 迁移测试：rollout_plans / rollout_steps。"""
from __future__ import annotations

import pytest

from meta.migrations import v637__fleet_rollout_tables as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _assert_unique(exc):
    msg = str(exc.value).lower()
    assert 'unique' in msg or 'duplicate' in msg


def test_migrate_verify_idempotent_and_rollback(tmp_path):
    conn = new_compat_conn('v637.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


def test_unique_constraints_and_indexes(tmp_path):
    conn = new_compat_conn('v637.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        conn.execute(
            'INSERT INTO rollout_plans (change_request_id, strategy, status, '
            'created_at) VALUES (1, ?, ?, ?)', ('rings', 'draft', 'now'))
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO rollout_plans (change_request_id, strategy, '
                'status, created_at) VALUES (1, ?, ?, ?)',
                ('rings', 'draft', 'now'))
        _assert_unique(exc)
        conn.rollback()
        conn.execute(
            "INSERT INTO rollout_steps (rollout_plan_id, sequence, ring_code, "
            "tenant_id, env, status) VALUES (1, 1, 'canary', 101, "
            "'production', 'pending')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO rollout_steps (rollout_plan_id, sequence, "
                "ring_code, tenant_id, env, status) VALUES (1, 1, 'canary', "
                "102, 'production', 'pending')")
        _assert_unique(exc)
        conn.rollback()
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO rollout_steps (rollout_plan_id, sequence, "
                "ring_code, tenant_id, env, status) VALUES (1, 2, 'canary', "
                "101, 'production', 'pending')")
        _assert_unique(exc)
        conn.rollback()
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
