# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/索引。
"""v640 迁移测试：feature_flag_targeting_rules。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v640__feature_flag_targeting_rules as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v640.db'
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


def test_unique_flag_priority_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO feature_flag_targeting_rules (flag_name, priority, '
            "clauses_json, rollout_percentage, enabled) VALUES ('F', 10, "
            "'[]', 0, 1)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO feature_flag_targeting_rules (flag_name, '
                "priority, clauses_json, rollout_percentage, enabled) "
                "VALUES ('F', 10, '[]', 0, 1)")
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(feature_flag_targeting_rules)')}
        assert set(mig.EXPECTED_INDEXES_BY_TABLE[mig.TABLE]) <= indexes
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
