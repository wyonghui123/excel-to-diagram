# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按平台既有口径直写 DDL 并回填稳定业务引用快照（CD-6b / spec §14.2）。
"""v628 — 属性字典稳定业务引用快照（CD-6b，spec-layered-config-delivery §14.2）。

覆盖:
  1. attribute_scopes 补导出字段 attribute_code（attribute_definitions.code 快照，
     VARCHAR(60) NOT NULL DEFAULT ''）；
  2. item_group_attributes 补导出字段 item_group_code（item_groups.code 快照，
     VARCHAR(64) NOT NULL DEFAULT ''）；
  3. 回填存量行：attribute_code 按 attribute_id 关联定义编码；item_group_code 按
     item_group_id 关联类目编码（幂等，仅修正缺失/漂移）；
  4. 物理唯一索引/业务键不变（仍由 attribute_id/item_group_id 承担），本迁移只加
     跨实例稳定引用快照列，旧包仍可按 id 回退。

幂等: 列按探测补齐；回填 UPDATE 可重跑。
回滚: 保留稳定引用快照列（纯增量且向后兼容；旧代码忽略新列即可）。
PG: migrate_pg 以 ADD COLUMN IF NOT EXISTS 与相关子查询回填兜底。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

DEFINITION_TABLE = 'attribute_definitions'
SCOPE_TABLE = 'attribute_scopes'
ITEM_GROUP_TABLE = 'item_group_attributes'
GROUPS_TABLE = 'item_groups'

#: 新增快照列：{表: (列名, SQLite 加列 DDL, PG 加列 DDL)}
STABLE_COLUMNS = {
    SCOPE_TABLE: (
        'attribute_code',
        "ALTER TABLE attribute_scopes ADD COLUMN attribute_code "
        "VARCHAR(60) NOT NULL DEFAULT ''",
        "ALTER TABLE attribute_scopes ADD COLUMN IF NOT EXISTS "
        "attribute_code VARCHAR(60) NOT NULL DEFAULT ''",
    ),
    ITEM_GROUP_TABLE: (
        'item_group_code',
        "ALTER TABLE item_group_attributes ADD COLUMN item_group_code "
        "VARCHAR(64) NOT NULL DEFAULT ''",
        "ALTER TABLE item_group_attributes ADD COLUMN IF NOT EXISTS "
        "item_group_code VARCHAR(64) NOT NULL DEFAULT ''",
    ),
}

TABLES: Tuple[str, ...] = (SCOPE_TABLE, ITEM_GROUP_TABLE)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _ensure_columns(conn) -> None:
    is_pg = bool(getattr(conn, 'is_pg_shim', False))
    for table, (column, sqlite_ddl, pg_ddl) in STABLE_COLUMNS.items():
        if not _ms_has_table(conn, table):
            continue
        columns = set(_ms_table_columns(conn, table))
        if column not in columns:
            conn.execute(pg_ddl if is_pg else sqlite_ddl)


def _backfill(conn) -> None:
    if (_ms_has_table(conn, SCOPE_TABLE)
            and _ms_has_table(conn, DEFINITION_TABLE)):
        conn.execute(
            "UPDATE attribute_scopes SET attribute_code = ("
            "SELECT d.code FROM attribute_definitions d "
            "WHERE d.id = attribute_scopes.attribute_id"
            ") WHERE EXISTS ("
            "SELECT 1 FROM attribute_definitions d "
            "WHERE d.id = attribute_scopes.attribute_id "
            "AND COALESCE(d.code, '') <> COALESCE(attribute_scopes.attribute_code, '')"
            ")")
    if (_ms_has_table(conn, ITEM_GROUP_TABLE)
            and _ms_has_table(conn, GROUPS_TABLE)):
        conn.execute(
            "UPDATE item_group_attributes SET item_group_code = ("
            "SELECT g.code FROM item_groups g "
            "WHERE g.id = item_group_attributes.item_group_id"
            ") WHERE EXISTS ("
            "SELECT 1 FROM item_groups g "
            "WHERE g.id = item_group_attributes.item_group_id "
            "AND COALESCE(g.code, '') <> COALESCE(item_group_attributes.item_group_code, '')"
            ")")


def migrate_conn(conn) -> bool:
    existing = [t for t in TABLES if _ms_has_table(conn, t)]
    if not existing:
        print('[v628] SKIP: 属性字典快照表均不存在')
        return True
    _ensure_columns(conn)
    _backfill(conn)
    print('[v628] 完成: 属性字典稳定引用快照 {0}'.format(','.join(existing)))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v628] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    checked = 0
    for table, (column, _sqlite_ddl, _pg_ddl) in STABLE_COLUMNS.items():
        if not _ms_has_table(conn, table):
            continue
        checked += 1
        columns = set(_ms_table_columns(conn, table))
        if column not in columns:
            print('[v628 verify] FAIL: {0} 缺列 {1}'.format(table, column))
            return False
    if (_ms_has_table(conn, SCOPE_TABLE)
            and _ms_has_table(conn, DEFINITION_TABLE)):
        drifted = conn.execute(
            "SELECT COUNT(*) FROM attribute_scopes s "
            "JOIN attribute_definitions d ON d.id = s.attribute_id "
            "WHERE COALESCE(s.attribute_code, '') <> COALESCE(d.code, '')"
        ).fetchone()[0]
        if drifted:
            print('[v628 verify] FAIL: attribute_scopes 快照未回填 {0} 行'.format(
                drifted))
            return False
    if (_ms_has_table(conn, ITEM_GROUP_TABLE)
            and _ms_has_table(conn, GROUPS_TABLE)):
        drifted = conn.execute(
            "SELECT COUNT(*) FROM item_group_attributes a "
            "JOIN item_groups g ON g.id = a.item_group_id "
            "WHERE COALESCE(a.item_group_code, '') <> COALESCE(g.code, '')"
        ).fetchone()[0]
        if drifted:
            print(
                '[v628 verify] FAIL: item_group_attributes 快照未回填 {0} 行'
                .format(drifted))
            return False
    print('[v628 verify] PASS ({0} 表)'.format(checked))
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v628 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v628 rollback] 完成（稳定引用快照列保留，兼容旧包 id 回退）')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    return rollback_conn(None)


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：ADD COLUMN IF NOT EXISTS + 相关子查询回填快照。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    for _table, (_column, _sqlite_ddl, pg_ddl) in STABLE_COLUMNS.items():
        conn.execute(pg_ddl)
    conn.execute(
        "UPDATE attribute_scopes s SET attribute_code = d.code "
        "FROM attribute_definitions d "
        "WHERE d.id = s.attribute_id "
        "AND COALESCE(s.attribute_code, '') <> COALESCE(d.code, '')")
    conn.execute(
        "UPDATE item_group_attributes a SET item_group_code = g.code "
        "FROM item_groups g "
        "WHERE g.id = a.item_group_id "
        "AND COALESCE(a.item_group_code, '') <> COALESCE(g.code, '')")
    return True


downgrade = rollback
