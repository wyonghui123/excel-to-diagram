# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v667 迁移测试：agent_principals / agent_runs / agent_tool_invocations。"""
from __future__ import annotations

import pytest

from meta.migrations import v667__agent_governance_tables as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _assert_unique(exc):
    msg = str(exc.value).lower()
    assert 'unique' in msg or 'duplicate' in msg


def test_migrate_verify_idempotent_and_rollback(tmp_path):
    conn = new_compat_conn('v667.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


def test_unique_and_indexes(tmp_path):
    conn = new_compat_conn('v667.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        conn.execute(
            "INSERT INTO agent_principals (principal_code) VALUES ('a1')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO agent_principals (principal_code) VALUES ('a1')")
        _assert_unique(exc)
        conn.rollback()
        conn.execute(
            "INSERT INTO agent_runs (run_code, agent_principal_id) "
            "VALUES ('r1', 1)")
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO agent_runs (run_code, agent_principal_id) "
                "VALUES ('r1', 1)")
        _assert_unique(exc)
        conn.rollback()
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(agent_runs)')}
        assert set(mig.EXPECTED_INDEXES_BY_TABLE[mig.TABLE_RUNS]) <= indexes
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
        assert set(mig.REQUIRED_COLUMNS_BY_TABLE[table]) == declared
        for item in fields:
            assert not item.get('enum_values')
