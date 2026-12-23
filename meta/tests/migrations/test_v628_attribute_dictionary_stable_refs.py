# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移用例在临时库自建迁移前最小旧表，验证 v628 稳定引用快照列/回填/幂等/回滚。
"""v628 迁移测试：属性字典稳定业务引用快照（CD-6b）。"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v628__attribute_dictionary_stable_refs as v628


_BASE_DDL = """
CREATE TABLE attribute_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 0,
    code VARCHAR(60) NOT NULL
);
CREATE TABLE attribute_scopes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 0,
    attribute_id INTEGER NOT NULL,
    scope_type VARCHAR(20) NOT NULL DEFAULT 'object',
    scope_ref VARCHAR(120) NOT NULL
);
CREATE TABLE item_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(50) NOT NULL
);
CREATE TABLE item_group_attributes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    item_group_id INTEGER NOT NULL,
    attribute_code VARCHAR(60) NOT NULL
);
"""


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(_BASE_DDL)
        conn.execute(
            'INSERT INTO attribute_definitions (id, tenant_id, code) '
            "VALUES (10, 0, 'COLOR'), (11, 101, 'SIZE')")
        conn.execute(
            'INSERT INTO attribute_scopes (tenant_id, attribute_id, scope_type, scope_ref) '
            "VALUES (0, 10, 'object', 'item'), (101, 11, 'item_group', 'RAW')")
        conn.execute(
            "INSERT INTO item_groups (id, tenant_id, code) VALUES (20, 1, 'RAW')")
        conn.execute(
            'INSERT INTO item_group_attributes (tenant_id, item_group_id, attribute_code) '
            "VALUES (1, 20, 'COLOR')")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _q(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_migrate_adds_columns_and_backfills(tmp_path):
    db_path = _make_db(tmp_path)
    assert v628.verify(db_path) is False

    assert v628.migrate(db_path) is True
    assert v628.verify(db_path) is True

    scope_rows = _q(
        db_path,
        'SELECT scope_type, attribute_code FROM attribute_scopes ORDER BY id')
    assert scope_rows == [('object', 'COLOR'), ('item_group', 'SIZE')]
    group_rows = _q(
        db_path, 'SELECT item_group_code FROM item_group_attributes')
    assert group_rows == [('RAW',)]

    # 幂等：第二遍不改变结构与数据
    assert v628.migrate(db_path) is True
    assert _q(
        db_path,
        'SELECT attribute_code FROM attribute_scopes ORDER BY id') == [
            ('COLOR',), ('SIZE',)]
    assert _q(
        db_path,
        'SELECT item_group_code FROM item_group_attributes') == [('RAW',)]


def test_migrate_repairs_drifted_snapshot(tmp_path):
    db_path = _make_db(tmp_path)
    assert v628.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE attribute_scopes SET attribute_code = '' WHERE attribute_id = 10")
        conn.commit()
    finally:
        conn.close()
    assert v628.verify(db_path) is False
    assert v628.migrate(db_path) is True
    assert v628.verify(db_path) is True


def test_migrate_missing_tables_skips(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()
    assert v628.migrate(db_path) is True
    assert v628.verify(db_path) is True


def test_migrate_missing_db_fails(tmp_path):
    assert v628.migrate(tmp_path / 'none.db') is False
    assert v628.verify(tmp_path / 'none.db') is False


def test_rollback_keeps_snapshot_columns(tmp_path):
    db_path = _make_db(tmp_path)
    assert v628.migrate(db_path) is True
    assert v628.rollback(db_path) is True
    assert v628.downgrade(db_path) is True
    assert v628.verify(db_path) is True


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
