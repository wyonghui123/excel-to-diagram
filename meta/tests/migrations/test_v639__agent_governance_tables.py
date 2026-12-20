# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/索引。
"""v639 迁移测试：agent_principals / agent_runs / agent_tool_invocations。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v639__agent_governance_tables as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v639.db'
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


def test_unique_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO agent_principals (principal_code) VALUES ('a1')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO agent_principals (principal_code) VALUES ('a1')")
        conn.execute(
            "INSERT INTO agent_runs (run_code, agent_principal_id) "
            "VALUES ('r1', 1)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO agent_runs (run_code, agent_principal_id) "
                "VALUES ('r1', 1)")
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
