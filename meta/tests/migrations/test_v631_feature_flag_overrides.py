# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查列/索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v631 迁移测试：feature_flag_overrides 覆盖表/唯一索引（AI-L8）。"""
from __future__ import annotations

import pytest

from meta.migrations import v631__feature_flag_overrides as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def test_migrate_creates_table_indexes_idempotently(tmp_path):
    conn = new_compat_conn('v631.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True

        cols = [row[1] for row in conn.execute(
            'PRAGMA table_info(feature_flag_overrides)')]
        assert cols == list(mig.REQUIRED_COLUMNS)
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(feature_flag_overrides)')}
        assert set(mig.EXPECTED_INDEXES) <= indexes
        conn.execute(
            "INSERT INTO feature_flag_overrides (flag_name, state, updated_by, "
            "reason) VALUES ('ENABLE_RELEASE_TRAIN_GATES', 'on', 'ops', '灰度')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO feature_flag_overrides (flag_name, state) "
                "VALUES ('ENABLE_RELEASE_TRAIN_GATES', 'off')")
        msg = str(exc.value).lower()
        assert 'unique' in msg or 'duplicate' in msg
        conn.rollback()
    finally:
        conn.close()


def test_rollback_removes_table(tmp_path):
    conn = new_compat_conn('v631.db', tmp_path=tmp_path)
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

    assert 'feature_flag_overrides' in RUNTIME_MANAGED_TABLES
    doc = schema_metadata.load_schema_document('feature_flag_overrides')
    fields = schema_metadata.schema_fields('feature_flag_overrides')
    declared = {str(item.get('db_column') or item.get('id')) for item in fields}
    assert set(mig.REQUIRED_COLUMNS) == declared
    assert doc.get('table_name') == 'feature_flag_overrides'
    semantics = doc.get('semantics') or {}
    assert semantics.get('business_key') == ['flag_name']
    state_field = next(item for item in fields if item.get('id') == 'state')
    assert not state_field.get('enum_values')
