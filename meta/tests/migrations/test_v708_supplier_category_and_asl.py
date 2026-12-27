# -*- coding: utf-8 -*-
"""v708：采购品类树 + ASL + 授权事件 + 两项既有表扩展（供应商分类与品类 P0）."""

# ALLOW_SQLITE_SYNTAX: 迁移函数仅接受 sqlite 文件路径，测试在 tmp_path 临时库直连验证（已登记 SQLITE_ONLY_TESTS）
# ALLOW_RAW_SQL: 迁移测试只在 tmp_path 临时库上直接建表。

import sqlite3

from meta.migrations import v708__supplier_category_and_asl as v708


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE item_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT,
            name TEXT
        );
        CREATE TABLE vendor_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT
        );
        """)
    conn.commit()
    conn.close()
    return db_path


def _query(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _columns(db_path, table):
    return {row[1] for row in _query(db_path, 'PRAGMA table_info(%s)' % table)}


def _tables(db_path):
    return {row[0] for row in _query(
        db_path, "SELECT name FROM sqlite_master WHERE type='table'")}


def _indexes(db_path):
    return {row[0] for row in _query(
        db_path, "SELECT name FROM sqlite_master WHERE type='index'")}


def test_migrate_creates_tables_columns_and_indexes(tmp_path):
    db_path = _make_db(tmp_path)

    assert v708.migrate(db_path) is True
    assert v708.verify(db_path) is True

    assert set(v708.NEW_TABLES) <= _tables(db_path)
    assert 'supplier_category_id' in _columns(db_path, 'item_groups')
    assert 'supplier_type' in _columns(db_path, 'vendor_accounts')

    index_names = {name for name, _sql in v708.INDEXES}
    assert index_names <= _indexes(db_path)

    # 幂等：第二次仍成功，表/列不重复
    assert v708.migrate(db_path) is True
    assert set(v708.NEW_TABLES) <= _tables(db_path)


def test_migrate_skips_when_base_table_missing(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()

    assert v708.migrate(db_path) is False
    assert v708.verify(db_path) is False


def test_rollback_drops_new_tables_keeps_columns(tmp_path):
    db_path = _make_db(tmp_path)
    assert v708.migrate(db_path) is True

    assert v708.rollback(db_path) is True
    assert set(v708.NEW_TABLES).isdisjoint(_tables(db_path))
    # 旧 SQLite 不支持 DROP COLUMN：既有表新增列保留（可空无副作用）
    assert 'supplier_category_id' in _columns(db_path, 'item_groups')
    assert 'supplier_type' in _columns(db_path, 'vendor_accounts')