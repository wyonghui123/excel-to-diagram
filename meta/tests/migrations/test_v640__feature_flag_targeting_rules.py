# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v640 迁移测试：feature_flag_targeting_rules。"""
from __future__ import annotations

import pytest

from meta.migrations import v640__feature_flag_targeting_rules as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def test_migrate_verify_idempotent_and_rollback(tmp_path):
    conn = new_compat_conn('v640.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


def test_unique_flag_priority_and_indexes(tmp_path):
    conn = new_compat_conn('v640.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        conn.execute(
            'INSERT INTO feature_flag_targeting_rules (flag_name, priority, '
            "clauses_json, rollout_percentage, enabled) VALUES ('F', 10, "
            "'[]', 0, 1)")
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO feature_flag_targeting_rules (flag_name, '
                "priority, clauses_json, rollout_percentage, enabled) "
                "VALUES ('F', 10, '[]', 0, 1)")
        msg = str(exc.value).lower()
        assert 'unique' in msg or 'duplicate' in msg
        conn.rollback()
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
