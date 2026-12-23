# -*- coding: utf-8 -*-
"""v605/v606 决策表 + 命名决策迁移三件套（migrate → 重复 migrate → verify → rollback）。"""
import sqlite3

import pytest

from meta.migrations import (
    v605__decision_table_tables as v605,
    v606__decision_definition_tables as v606,
    v607__decision_previous_ids as v607,
)

pytestmark = pytest.mark.unit


def _tables(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()


def test_v605_v606_migrate_idempotent_verify_and_rollback(tmp_path):
    db_path = tmp_path / 'decision_tables.db'
    sqlite3.connect(str(db_path)).close()

    assert v605.migrate(db_path) is True
    assert v605.migrate(db_path) is True  # 幂等
    assert v605.verify(db_path) is True
    assert v606.migrate(db_path) is True
    assert v606.migrate(db_path) is True
    assert v606.verify(db_path) is True

    tables = _tables(db_path)
    assert {'decision_tables', 'decision_table_entries',
            'decision_definitions', 'decision_dependencies'} <= tables

    assert v606.rollback(db_path) is True
    assert v605.rollback(db_path) is True
    remaining = _tables(db_path)
    assert not ({'decision_tables', 'decision_table_entries',
                 'decision_definitions', 'decision_dependencies'} & remaining)


def test_v607_previous_ids_migrate_idempotent_verify(tmp_path):
    db_path = tmp_path / 'decision_previous_ids.db'
    sqlite3.connect(str(db_path)).close()
    assert v605.migrate(db_path) is True
    assert v606.migrate(db_path) is True
    assert v607.migrate(db_path) is True
    assert v607.migrate(db_path) is True
    assert v607.verify(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        for table in v607.TABLES:
            cols = {row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table).fetchall()}
            assert 'previous_ids' in cols
    finally:
        conn.close()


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
