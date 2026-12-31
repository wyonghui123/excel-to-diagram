# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移用例在用例级隔离库自建迁移前最小旧表并直连验证。
# ALLOW_RAW_SQL: 迁移用例在隔离库自建迁移前最小旧表，验证 v628 稳定引用快照列/回填/幂等/回滚。
"""v628 迁移测试：属性字典稳定业务引用快照（CD-6b）。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v628__attribute_dictionary_stable_refs as v628
from meta.tests.test_db_support import new_compat_conn


_BASE_DDL = (
    """
    CREATE TABLE attribute_definitions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 0,
        code VARCHAR(60) NOT NULL
    )""",
    """
    CREATE TABLE attribute_scopes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 0,
        attribute_id INTEGER NOT NULL,
        scope_type VARCHAR(20) NOT NULL DEFAULT 'object',
        scope_ref VARCHAR(120) NOT NULL
    )""",
    """
    CREATE TABLE item_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        code VARCHAR(50) NOT NULL
    )""",
    """
    CREATE TABLE item_group_attributes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        item_group_id INTEGER NOT NULL,
        attribute_code VARCHAR(60) NOT NULL
    )""",
)


def _make_db(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in _BASE_DDL:
        conn.execute(ddl)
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
    return conn


def test_migrate_adds_columns_and_backfills(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v628.verify_conn(conn) is False

        assert v628.migrate_conn(conn) is True
        assert v628.verify_conn(conn) is True

        scope_rows = conn.execute(
            'SELECT scope_type, attribute_code FROM attribute_scopes ORDER BY id'
        ).fetchall()
        assert scope_rows == [('object', 'COLOR'), ('item_group', 'SIZE')]
        group_rows = conn.execute(
            'SELECT item_group_code FROM item_group_attributes').fetchall()
        assert group_rows == [('RAW',)]

        # 幂等：第二遍不改变结构与数据
        assert v628.migrate_conn(conn) is True
        assert conn.execute(
            'SELECT attribute_code FROM attribute_scopes ORDER BY id').fetchall() == [
                ('COLOR',), ('SIZE',)]
        assert conn.execute(
            'SELECT item_group_code FROM item_group_attributes').fetchall() == [('RAW',)]
    finally:
        conn.close()


def test_migrate_repairs_drifted_snapshot(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v628.migrate_conn(conn) is True
        conn.execute(
            "UPDATE attribute_scopes SET attribute_code = '' WHERE attribute_id = 10")
        conn.commit()
        assert v628.verify_conn(conn) is False
        assert v628.migrate_conn(conn) is True
        assert v628.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_missing_tables_skips(tmp_path):
    conn = new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v628.migrate_conn(conn) is True
        assert v628.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_missing_db_fails(tmp_path):
    assert v628.migrate(tmp_path / 'none.db') is False
    assert v628.verify(tmp_path / 'none.db') is False


def test_rollback_keeps_snapshot_columns(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v628.migrate_conn(conn) is True
        assert v628.rollback_conn(conn) is True
        assert v628.verify_conn(conn) is True
    finally:
        conn.close()
