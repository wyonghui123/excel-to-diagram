# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移索引（生产不执行 down migration）。
"""v673：party_relations 补跨实例身份列 uid + 唯一索引。

依据：docs/specs/spec-masterdata-target-dependency-2026-12-23.md §4.2
（party_relation 纳管为 core/party 主数据后，生成器为其合成 uid 列；存量库补齐列与索引）
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import has_table, index_names, table_columns

MIGRATION_NAME = 'v673__party_relation_uid'
TABLE = 'party_relations'
UID_INDEX = 'ux_party_relations_uid'


def _columns(conn) -> set:
    return set(table_columns(conn, TABLE))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    if not has_table(conn, TABLE):
        return True
    if 'uid' not in _columns(conn):
        conn.execute('ALTER TABLE %s ADD COLUMN uid TEXT(40)' % TABLE)
        print('  + ALTER TABLE %s ADD COLUMN uid' % TABLE)
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(uid)' % (UID_INDEX, TABLE))
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v673] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v673] 开始: party_relations.uid')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v673] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not has_table(conn, TABLE):
            return True
        if 'uid' not in _columns(conn):
            print('[v673 verify] FAIL: party_relations 缺 uid 列')
            return False
        if UID_INDEX not in set(index_names(conn, TABLE)):
            print('[v673 verify] FAIL: party_relations 缺唯一索引 %s' % UID_INDEX)
            return False
        print('[v673 verify] OK: party_relations.uid 与索引就绪')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    # SQLite 不支持 DROP COLUMN 的历史版本；仅删索引，列保留（无破坏性）。
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('DROP INDEX IF EXISTS %s' % UID_INDEX)
        conn.commit()
        print('[v673 rollback] 完成（保留 uid 列）')
        return True
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
