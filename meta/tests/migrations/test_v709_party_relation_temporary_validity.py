# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查列。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建 party_relations 基线表。
"""v709：临时供应商有效期两列 + 到期扫描索引（FR-P2-03）。"""
from __future__ import annotations

from meta.migrations import v709__party_relation_temporary_validity as v709
from meta.migrations._migration_schema import all_index_names
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path):
    conn = new_compat_conn('v709.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE party_relations (id INTEGER PRIMARY KEY, '
        'party1_id INTEGER, party2_id INTEGER, role TEXT, '
        'lifecycle_stage TEXT, status TEXT, temporary_valid_to TEXT)')
    conn.commit()
    return conn


def _columns(conn):
    return {row[1] for row in conn.execute('PRAGMA table_info(party_relations)')}


def test_migrate_adds_columns_and_index(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v709.migrate_conn(conn) is True
        assert v709.verify_conn(conn) is True

        columns = _columns(conn)
        assert {'temporary_valid_from', 'temporary_valid_to'} <= columns
        assert v709.INDEX_NAME in set(all_index_names(conn))

        # 幂等：第二次仍成功且列不重复
        assert v709.migrate_conn(conn) is True
        assert _columns(conn) == columns
    finally:
        conn.close()


def test_migrate_skips_when_table_missing(tmp_path):
    conn = new_compat_conn('v709_empty.db', tmp_path=tmp_path)
    try:
        assert v709.migrate_conn(conn) is False
        assert v709.verify_conn(conn) is False
    finally:
        conn.close()


def test_rollback_drops_index_keeps_columns(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v709.migrate_conn(conn) is True
        assert v709.rollback_conn(conn) is True
        assert v709.INDEX_NAME not in set(all_index_names(conn))
        # 旧 SQLite 不支持 DROP COLUMN：列保留（可空无副作用）
        assert {'temporary_valid_from', 'temporary_valid_to'} <= _columns(conn)
    finally:
        conn.close()
