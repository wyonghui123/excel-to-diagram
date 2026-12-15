# ALLOW_RAW_SQL: 迁移用例在临时库自建最小 retail_transactions 表验证 v577 索引
# -*- coding: utf-8 -*-
"""v577：会员反查索引（R-14）。"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v577__retail_member_index as v577  # noqa: E402


def _db(tmp_path):
    path = tmp_path / 'retail_member.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'CREATE TABLE retail_transactions ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, member_ref TEXT, '
            'business_date TEXT, tenant_id INTEGER DEFAULT 1)')
        conn.commit()
    finally:
        conn.close()
    return str(path)


def test_migrate_creates_member_index_idempotently(tmp_path):
    path = _db(tmp_path)
    assert v577.verify(path) is False
    assert v577.migrate(path) is True
    assert v577.verify(path) is True
    assert v577.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (v577.INDEX_NAME,)).fetchone()
        assert row and 'member_ref' in row[0] and 'business_date' in row[0]
    finally:
        conn.close()
