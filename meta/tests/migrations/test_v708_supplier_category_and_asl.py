# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查列。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建最小基线表。
"""v708：采购品类树 + ASL + 授权事件 + 两项既有表扩展（供应商分类与品类 P0）."""
from __future__ import annotations

from meta.migrations import v708__supplier_category_and_asl as v708
from meta.migrations._migration_schema import all_index_names, has_table
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path):
    conn = new_compat_conn('v708.db', tmp_path=tmp_path)
    conn.execute('CREATE TABLE item_groups (id INTEGER PRIMARY KEY, code TEXT, name TEXT)')
    conn.execute('CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, name TEXT)')
    conn.execute('CREATE TABLE party_relations (id INTEGER PRIMARY KEY)')
    conn.commit()
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def test_migrate_creates_tables_columns_and_indexes(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v708.migrate_conn(conn) is None
        assert v708.verify_conn(conn) is True

        for table in v708.NEW_TABLES:
            assert has_table(conn, table), table
        assert 'supplier_category_id' in _columns(conn, 'item_groups')
        assert 'supplier_type' in _columns(conn, 'vendor_accounts')

        indexes = set(all_index_names(conn))
        for name, _sql in v708.INDEXES:
            assert name in indexes, name

        # 幂等：第二次仍成功，表/列不重复
        assert v708.migrate_conn(conn) is None
        assert v708.verify_conn(conn) is True
    finally:
        conn.close()


def test_verify_false_when_base_table_missing(tmp_path):
    conn = new_compat_conn('v708_empty.db', tmp_path=tmp_path)
    try:
        assert v708.verify_conn(conn) is False
    finally:
        conn.close()


def test_rollback_drops_new_tables_keeps_columns(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v708.migrate_conn(conn) is None
        assert v708.rollback_conn(conn) is True
        for table in v708.NEW_TABLES:
            assert not has_table(conn, table), table
        # 旧 SQLite 不支持 DROP COLUMN：既有表新增列保留（可空无副作用）
        assert 'supplier_category_id' in _columns(conn, 'item_groups')
        assert 'supplier_type' in _columns(conn, 'vendor_accounts')
    finally:
        conn.close()
