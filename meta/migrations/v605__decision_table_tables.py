# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 新建 BO 表按平台既有迁移口径直写 DDL + 索引，与 generated_schema.sql 逐字一致。
"""v605 — 决策表模型两表（spec-rule-model-evolution §9.4 / FR-005 / M4）。

覆盖:
  1. decision_tables（决策表头）；
  2. decision_table_entries（决策表行，table_id 外键级联）。

幂等: CREATE TABLE/INDEX IF NOT EXISTS。
回滚: 仅当两表均为空时删除；按索引 → 子表 → 头表顺序清理。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

TABLES: Tuple[str, ...] = ('decision_tables', 'decision_table_entries')

TABLE_DDL: Dict[str, str] = {
    'decision_tables': """
CREATE TABLE IF NOT EXISTS decision_tables (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(120) NOT NULL,
    object_id VARCHAR(64) NOT NULL,
    decision_type VARCHAR(40) NOT NULL,
    hit_policy VARCHAR(16) NOT NULL DEFAULT 'first',
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    version VARCHAR(40),
    effective_from DATETIME,
    effective_to DATETIME,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)""",
    'decision_table_entries': """
CREATE TABLE IF NOT EXISTS decision_table_entries (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    condition_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME,
    effective_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (table_id) REFERENCES decision_tables(id)
)""",
}

INDEX_SQLS: Tuple[str, ...] = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_table_active "
    "ON decision_tables(tenant_id, code) WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_decision_table_lookup "
    "ON decision_tables(object_id, decision_type, status)",
    "CREATE INDEX IF NOT EXISTS idx_decision_tables_tenant "
    "ON decision_tables(tenant_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uidx_decision_table_entry_seq "
    "ON decision_table_entries(tenant_id, table_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_decision_table_entry_table "
    "ON decision_table_entries(table_id)",
    "CREATE INDEX IF NOT EXISTS idx_decision_table_entries_tenant "
    "ON decision_table_entries(tenant_id)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _ddl_for(conn, ddl: str) -> str:
    if getattr(conn, 'is_pg_shim', False):
        return ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    return ddl


def migrate_conn(conn) -> bool:
    if not getattr(conn, 'is_pg_shim', False):
        conn.execute('PRAGMA foreign_keys=OFF')
    for table in TABLES:
        conn.execute(_ddl_for(conn, TABLE_DDL[table]))
    for sql in INDEX_SQLS:
        conn.execute(sql)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v605] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v605] 完成: {0}'.format(', '.join(TABLES)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    for table in TABLES:
        if not _ms_has_table(conn, table):
            print('[v605 verify] FAIL: 缺表 {0}'.format(table))
            return False
        columns = list(_ms_table_columns(conn, table))
        if 'tenant_id' not in columns:
            print('[v605 verify] FAIL: {0} 缺 tenant_id'.format(table))
            return False
    print('[v605 verify] PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v605 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    for table in TABLES:
        if not _ms_has_table(conn, table):
            continue
        row = conn.execute(
            'SELECT COUNT(*) FROM "{0}"'.format(table)).fetchone()
        if row and int(row[0] or 0) > 0:
            print('[v605 rollback] SKIP: {0} 非空'.format(table))
            return False
    for sql in reversed(INDEX_SQLS):
        name = sql.split('INDEX IF NOT EXISTS ', 1)[1].split(' ', 1)[0]
        conn.execute('DROP INDEX IF EXISTS "{0}"'.format(name))
    conn.execute('DROP TABLE IF EXISTS decision_table_entries')
    conn.execute('DROP TABLE IF EXISTS decision_tables')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        ok = rollback_conn(conn)
        if ok:
            conn.commit()
            print('[v605 rollback] 完成')
        return ok
    finally:
        conn.close()


downgrade = rollback
