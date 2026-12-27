# -*- coding: utf-8 -*-
"""v709：临时供应商有效期两列 + 到期扫描索引（FR-P2-03）。"""

# ALLOW_SQLITE_SYNTAX: 迁移函数仅接受 sqlite 文件路径，测试在 tmp_path 临时库直连验证（已登记 SQLITE_ONLY_TESTS）
# ALLOW_RAW_SQL: 迁移测试只在 tmp_path 临时库上直接建表。

import sqlite3

from meta.migrations import v709__party_relation_temporary_validity as v709


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE party_relations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party1_id INTEGER,
            party2_id INTEGER,
            role TEXT,
            lifecycle_stage TEXT,
            status TEXT,
            temporary_valid_to TEXT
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


def _columns(db_path):
    return {row[1] for row in _query(db_path, 'PRAGMA table_info(party_relations)')}


def test_migrate_adds_columns_and_index(tmp_path):
    db_path = _make_db(tmp_path)

    assert v709.migrate(db_path) is True
    assert v709.verify(db_path) is True

    columns = _columns(db_path)
    assert {'temporary_valid_from', 'temporary_valid_to'} <= columns
    indexes = {row[0] for row in _query(
        db_path, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert v709.INDEX_NAME in indexes

    # 幂等：第二次仍成功且列不重复
    assert v709.migrate(db_path) is True
    assert _columns(db_path) == columns


def test_migrate_skips_when_table_missing(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()

    assert v709.migrate(db_path) is False
    assert v709.verify(db_path) is False


def test_rollback_drops_index_keeps_columns(tmp_path):
    db_path = _make_db(tmp_path)
    assert v709.migrate(db_path) is True

    assert v709.rollback(db_path) is True
    indexes = {row[0] for row in _query(
        db_path, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert v709.INDEX_NAME not in indexes
    # 旧 SQLite 不支持 DROP COLUMN：列保留（可空无副作用）
    assert {'temporary_valid_from', 'temporary_valid_to'} <= _columns(db_path)