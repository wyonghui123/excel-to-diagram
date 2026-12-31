# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查列/索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v634 迁移测试：governance_approval_requests / governance_approval_decisions / governance_policy_decisions。"""
from __future__ import annotations

import pytest

from meta.migrations import v634__approval_policy_tables as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _assert_unique(exc):
    msg = str(exc.value).lower()
    assert 'unique' in msg or 'duplicate' in msg


def test_migrate_creates_tables_indexes_idempotently(tmp_path):
    conn = new_compat_conn('v634.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True

        for table in mig.TABLES:
            cols = [row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table)]
            assert cols == list(mig.REQUIRED_COLUMNS_BY_TABLE[table])
            indexes = {row[1] for row in conn.execute(
                'PRAGMA index_list(%s)' % table)}
            assert set(mig.EXPECTED_INDEXES_BY_TABLE[table]) <= indexes
        # governance_approval_decisions 同一审批人唯一
        conn.execute(
            "INSERT INTO governance_approval_decisions (approval_request_id, approver_id, "
            "decision) VALUES (1, 'bob', 'approve')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO governance_approval_decisions (approval_request_id, approver_id, "
                "decision) VALUES (1, 'bob', 'reject')")
        _assert_unique(exc)
        conn.rollback()
        # governance_policy_decisions decision_code 唯一
        conn.execute(
            "INSERT INTO governance_policy_decisions (decision_code, action, effect) "
            "VALUES ('PD-20261220-00000001', 'apply', 'allow')")
        with pytest.raises(Exception) as exc:
            conn.execute(
                "INSERT INTO governance_policy_decisions (decision_code, action, effect) "
                "VALUES ('PD-20261220-00000001', 'apply', 'deny')")
        _assert_unique(exc)
        conn.rollback()
    finally:
        conn.close()


def test_rollback_removes_tables(tmp_path):
    conn = new_compat_conn('v634.db', tmp_path=tmp_path)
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

    for table in mig.TABLES:
        assert table in RUNTIME_MANAGED_TABLES
        doc = schema_metadata.load_schema_document(table)
        fields = schema_metadata.schema_fields(table)
        declared = {str(item.get('db_column') or item.get('id')) for item in fields}
        assert set(mig.REQUIRED_COLUMNS_BY_TABLE[table]) == declared
        assert doc.get('table_name') == table
        for item in fields:
            assert not item.get('enum_values')
