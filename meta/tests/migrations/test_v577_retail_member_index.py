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


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
