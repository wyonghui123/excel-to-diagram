# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有发布特性开关覆盖表 feature_flag_overrides 的 DDL 与索引（不进 schema 基线）。
"""v631 — 发布特性开关覆盖表 feature_flag_overrides（AI-L8 / spec-layered §14.6）。

范围：
  1. 新建 feature_flag_overrides（唯一键 flag_name），承载发布列车 feature flag 运行期覆盖；
  2. 与 meta/schemas/feature_flag_overrides.yaml 元数据声明保持一致（运行期表，DDL 由本迁移建表）；
  3. 词表/状态校验归 meta/core/release_train_contract.py，本表不写 CHECK。

幂等：CREATE TABLE/INDEX IF NOT EXISTS。
回滚：删除覆盖表与索引。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.migrations._migration_schema import sqlite_ddl_with_autoincrement as _ms_ddl

TABLE = 'feature_flag_overrides'

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'flag_name', 'state', 'updated_by', 'reason', 'updated_at',
)

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_feature_flag_overrides_flag_name',
)

_CREATE_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS feature_flag_overrides (
    id         INTEGER PRIMARY KEY,
    flag_name  TEXT NOT NULL,
    state      TEXT NOT NULL DEFAULT 'off',
    updated_by TEXT NOT NULL DEFAULT 'system',
    reason     TEXT NOT NULL DEFAULT '',
    updated_at DATETIME
)
"""

_CREATE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS feature_flag_overrides (
    id         BIGSERIAL PRIMARY KEY,
    flag_name  VARCHAR(128) NOT NULL,
    state      VARCHAR(8) NOT NULL DEFAULT 'off',
    updated_by VARCHAR(64) NOT NULL DEFAULT 'system',
    reason     VARCHAR(256) NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_feature_flag_overrides_flag_name "
    "ON feature_flag_overrides(flag_name)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate_conn(conn) -> bool:
    if getattr(conn, 'is_pg_shim', False):
        conn.execute(_CREATE_TABLE_PG)
    else:
        conn.execute(_ms_ddl(_CREATE_TABLE_SQLITE))
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    if not has_table(conn, TABLE):
        print('[v631 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(table_columns(conn, TABLE))
    missing = [col for col in REQUIRED_COLUMNS if col not in columns]
    if missing:
        print('[v631 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    indexes = set(index_names(conn, TABLE))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing_idx:
        print('[v631 verify] FAIL: 缺索引 {0}'.format(', '.join(missing_idx)))
        return False
    print('[v631 verify] PASS')
    return True


def rollback_conn(conn) -> bool:
    for index_name in EXPECTED_INDEXES:
        conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
    conn.execute("DROP TABLE IF EXISTS {0}".format(TABLE))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v631] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v631] 完成: feature_flag_overrides 覆盖表与索引就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v631 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v631 rollback] 完成（删除 feature_flag_overrides 覆盖表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建覆盖表与索引（运行期表不进 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
