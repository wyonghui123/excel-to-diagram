# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建最小 retail_transactions 表验证 v577 索引。
"""v577：会员反查索引（R-14）。"""
from __future__ import annotations

import pytest

from meta.migrations import v577__retail_member_index as v577
from meta.migrations._migration_schema import all_index_names
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _make_conn(tmp_path):
    conn = new_compat_conn('v577.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE retail_transactions (id INTEGER PRIMARY KEY, '
        'member_ref TEXT, business_date TEXT, tenant_id INTEGER DEFAULT 1)')
    conn.commit()
    return conn


def test_migrate_creates_member_index_idempotently(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v577.verify_conn(conn) is False
        assert v577.migrate_conn(conn) is True
        assert v577.verify_conn(conn) is True
        assert v577.migrate_conn(conn) is True
        assert v577.INDEX_NAME in set(all_index_names(conn))
        assert v577.rollback_conn(conn) is True
        assert v577.verify_conn(conn) is False
    finally:
        conn.close()
