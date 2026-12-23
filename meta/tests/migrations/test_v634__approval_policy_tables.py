# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/索引。
"""v634 迁移测试：governance_approval_requests / governance_approval_decisions / governance_policy_decisions。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v634__approval_policy_tables as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v634.db'
    conn = sqlite3.connect(str(db_path))
    conn.commit()
    conn.close()
    return db_path


def test_migrate_creates_tables_indexes_idempotently(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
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
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO governance_approval_decisions (approval_request_id, approver_id, "
                "decision) VALUES (1, 'bob', 'reject')")
        # governance_policy_decisions decision_code 唯一
        conn.execute(
            "INSERT INTO governance_policy_decisions (decision_code, action, effect) "
            "VALUES ('PD-20261220-00000001', 'apply', 'allow')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO governance_policy_decisions (decision_code, action, effect) "
                "VALUES ('PD-20261220-00000001', 'apply', 'deny')")
    finally:
        conn.close()


def test_rollback_removes_tables(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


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
