# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按平台既有口径重建 doc_flow_lookup（租户覆盖键 + 平台默认回填 tenant_id=0）。
# [ALLOW_DESTRUCTIVE] rollback/重建主键仅用于测试/开发库回退本迁移结构（生产不执行 down migration）。
"""v672 — doc_flow_lookup 租户覆盖（L25 S3）。

内容:
  1. doc_flow_lookup 补 tenant_id（0=平台默认，存量行回填 0）；
  2. 主键/唯一键改为 (tenant_id, lookup_code, source_value)；
  3. 建索引 idx_doc_flow_lookup_tenant_code；
  4. 与 meta/schemas/doc_flow_lookup.yaml 元数据声明一致。

幂等: 已有 tenant_id 列时只补索引/列，不重建。
回滚: 保留 tenant_id=0 平台行，重建旧主键 (lookup_code, source_value)。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.migrations._migration_schema import (
    has_table,
    index_names,
    set_legacy_alter_table,
    table_columns,
)

MIGRATION_NAME = 'v672__doc_flow_lookup_tenant_overrides'
TABLE = 'doc_flow_lookup'
NEW_TABLE = 'doc_flow_lookup__v672'

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_doc_flow_lookup_tenant_code_source',
    'idx_doc_flow_lookup_tenant_code',
)

_NEW_TABLE_DDL = """
CREATE TABLE doc_flow_lookup__v672 (
    tenant_id    INTEGER NOT NULL DEFAULT 0,
    lookup_code  TEXT NOT NULL,
    source_value TEXT NOT NULL,
    target_value TEXT,
    description  TEXT NOT NULL DEFAULT '',
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT,
    updated_at   TEXT,
    PRIMARY KEY (tenant_id, lookup_code, source_value)
)
"""

_OLD_TABLE_DDL = """
CREATE TABLE doc_flow_lookup__v672_old (
    lookup_code  TEXT NOT NULL,
    source_value TEXT NOT NULL,
    target_value TEXT,
    description  TEXT NOT NULL DEFAULT '',
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT,
    updated_at   TEXT,
    PRIMARY KEY (lookup_code, source_value)
)
"""

_OLD_COLUMNS = (
    'lookup_code', 'source_value', 'target_value', 'description',
    'is_active', 'created_at', 'updated_at',
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _ensure_indexes(conn) -> None:
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_flow_lookup_tenant_code_source "
        "ON doc_flow_lookup(tenant_id, lookup_code, source_value)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_lookup_tenant_code "
        "ON doc_flow_lookup(tenant_id, lookup_code)")


def migrate_conn(conn) -> bool:
    set_legacy_alter_table(conn, True)
    if not has_table(conn, TABLE):
        conn.execute(_NEW_TABLE_DDL)
    columns = set(table_columns(conn, TABLE))
    if 'tenant_id' not in columns:
        conn.execute("DROP TABLE IF EXISTS %s" % NEW_TABLE)
        conn.execute(_NEW_TABLE_DDL)
        present = [col for col in _OLD_COLUMNS if col in columns]
        target_cols = ['tenant_id'] + present
        source_cols = ['0'] + present
        conn.execute(
            "INSERT INTO {0} ({1}) SELECT {2} FROM {3}".format(
                NEW_TABLE, ', '.join(target_cols),
                ', '.join(source_cols), TABLE))
        old_count = conn.execute(
            "SELECT COUNT(*) FROM %s" % TABLE).fetchone()[0]
        new_count = conn.execute(
            "SELECT COUNT(*) FROM %s" % NEW_TABLE).fetchone()[0]
        if old_count != new_count:
            raise RuntimeError(
                'v672 迁移行数不一致: %s != %s' % (old_count, new_count))
        conn.execute("DROP TABLE %s" % TABLE)
        conn.execute("ALTER TABLE %s RENAME TO %s" % (NEW_TABLE, TABLE))
    else:
        conn.execute(
            "UPDATE doc_flow_lookup SET tenant_id = 0 WHERE tenant_id IS NULL")
    _ensure_indexes(conn)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v672] DB 不存在: %s' % path)
        return False
    conn = _connect(path)
    try:
        print('[v672] 开始: doc_flow_lookup 租户覆盖')
        if not has_table(conn, TABLE):
            print('[v672] SKIP: doc_flow_lookup 不存在（由 schema 同步/启动期建表）')
            return True
        migrate_conn(conn)
        conn.commit()
        print('[v672] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    """在既有连接上校验 v672（不 close）。"""
    if not has_table(conn, TABLE):
        print('[v672 verify] FAIL: 表不存在')
        return False
    columns = set(table_columns(conn, TABLE))
    if 'tenant_id' not in columns:
        print('[v672 verify] FAIL: 缺 tenant_id 列')
        return False
    indexes = set(index_names(conn, TABLE))
    missing = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing:
        print('[v672 verify] FAIL: 缺索引 %s' % missing)
        return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v672 verify] FAIL: DB 不存在')
        return False
    conn = _connect(path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """在既有连接上回滚 v672（不 commit / 不 close）。"""
    try:
        set_legacy_alter_table(conn, True)
        if not has_table(conn, TABLE):
            return True
        columns = set(table_columns(conn, TABLE))
        if 'tenant_id' in columns:
            conn.execute("DROP TABLE IF EXISTS doc_flow_lookup__v672_old")
            conn.execute(_OLD_TABLE_DDL)
            conn.execute(
                "INSERT INTO doc_flow_lookup__v672_old (%s) "
                "SELECT %s FROM doc_flow_lookup WHERE tenant_id = 0" % (
                    ', '.join(_OLD_COLUMNS), ', '.join(_OLD_COLUMNS)))
            conn.execute("DROP TABLE doc_flow_lookup")
            conn.execute(
                "ALTER TABLE doc_flow_lookup__v672_old RENAME TO doc_flow_lookup")
        conn.execute("DROP INDEX IF EXISTS idx_doc_flow_lookup_tenant_code")
        conn.execute("DROP INDEX IF EXISTS uq_doc_flow_lookup_tenant_code_source")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_doc_flow_lookup_code "
            "ON doc_flow_lookup(lookup_code)")
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = _connect(path)
    try:
        if not rollback_conn(conn):
            return False
        conn.commit()
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：补列/重建主键/索引。"""
    data_source.execute(
        "ALTER TABLE doc_flow_lookup ADD COLUMN IF NOT EXISTS tenant_id INTEGER NOT NULL DEFAULT 0")
    data_source.execute(
        "ALTER TABLE doc_flow_lookup DROP CONSTRAINT IF EXISTS doc_flow_lookup_pkey")
    try:
        data_source.execute(
            "ALTER TABLE doc_flow_lookup ADD PRIMARY KEY "
            "(tenant_id, lookup_code, source_value)")
    except Exception:  # noqa: BLE001 - 约束已存在/并发幂等
        pass
    data_source.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_flow_lookup_tenant_code_source "
        "ON doc_flow_lookup(tenant_id, lookup_code, source_value)")
    data_source.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_lookup_tenant_code "
        "ON doc_flow_lookup(tenant_id, lookup_code)")
    return True
