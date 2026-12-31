# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有 feature_flag_targeting_rules 的 DDL 与索引（runtime-managed，不进 schema 基线）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的索引/表（生产不执行 down migration）。
"""v640 — feature flag 定向规则表 feature_flag_targeting_rules（PR-1.3 / D-05）。

范围：
  1. 新建 feature_flag_targeting_rules（flag_name/priority/clauses_json/segment_code/
     variant/rollout_percentage/enabled），字段语义唯一见 spec §7.4；
  2. 索引：(flag_name, priority) 唯一 + (flag_name, enabled) 检索索引；
  3. 不改 feature_flag_overrides 语义/唯一键（v631 表保持环境级覆盖）；
  4. 与 meta/schemas/feature_flag_targeting_rules.yaml 字段声明一致；无脚本/表达式求值。

幂等：CREATE TABLE/INDEX IF NOT EXISTS。
回滚：删除索引/表（仅测试/开发库）。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

TABLE = 'feature_flag_targeting_rules'
TABLES: Tuple[str, ...] = (TABLE,)

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'flag_name', 'priority', 'clauses_json', 'segment_code', 'variant',
    'rollout_percentage', 'enabled', 'created_by', 'created_at', 'updated_at',
)
REQUIRED_COLUMNS_BY_TABLE = {TABLE: REQUIRED_COLUMNS}

EXPECTED_INDEXES_BY_TABLE = {
    TABLE: (
        'uq_feature_flag_targeting_rules_flag_priority',
        'idx_feature_flag_targeting_rules_flag_enabled',
    ),
}
EXPECTED_INDEXES: Tuple[str, ...] = tuple(
    idx for group in EXPECTED_INDEXES_BY_TABLE.values() for idx in group)

_CREATE_SQLITE = """
CREATE TABLE IF NOT EXISTS feature_flag_targeting_rules (
    id                  INTEGER PRIMARY KEY,
    flag_name           TEXT NOT NULL,
    priority            INTEGER NOT NULL DEFAULT 100,
    clauses_json        TEXT NOT NULL DEFAULT '[]',
    segment_code        TEXT,
    variant             TEXT,
    rollout_percentage  INTEGER NOT NULL DEFAULT 0,
    enabled             INTEGER NOT NULL DEFAULT 1,
    created_by          TEXT NOT NULL DEFAULT '',
    created_at          DATETIME,
    updated_at          DATETIME
)
"""

_CREATE_PG = """
CREATE TABLE IF NOT EXISTS feature_flag_targeting_rules (
    id                  BIGSERIAL PRIMARY KEY,
    flag_name           VARCHAR(64) NOT NULL,
    priority            INTEGER NOT NULL DEFAULT 100,
    clauses_json        JSONB NOT NULL DEFAULT '[]',
    segment_code        VARCHAR(64),
    variant             VARCHAR(64),
    rollout_percentage  INTEGER NOT NULL DEFAULT 0,
    enabled             SMALLINT NOT NULL DEFAULT 1,
    created_by          VARCHAR(64) NOT NULL DEFAULT '',
    created_at          TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_feature_flag_targeting_rules_flag_priority "
    "ON feature_flag_targeting_rules(flag_name, priority)",
    "CREATE INDEX IF NOT EXISTS idx_feature_flag_targeting_rules_flag_enabled "
    "ON feature_flag_targeting_rules(flag_name, enabled)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate_conn(conn) -> bool:
    if getattr(conn, 'is_pg_shim', False):
        conn.execute(_CREATE_PG)
    else:
        conn.execute(_CREATE_SQLITE)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    if not has_table(conn, TABLE):
        print('[v640 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(table_columns(conn, TABLE))
    missing = [col for col in REQUIRED_COLUMNS if col not in columns]
    if missing:
        print('[v640 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    indexes = set(index_names(conn, TABLE))
    missing_idx = [
        idx for idx in EXPECTED_INDEXES_BY_TABLE[TABLE]
        if idx not in indexes]
    if missing_idx:
        print('[v640 verify] FAIL: 缺索引 {0}'.format(
            ', '.join(missing_idx)))
        return False
    print('[v640 verify] PASS')
    return True


def rollback_conn(conn) -> bool:
    for index_name in EXPECTED_INDEXES:
        conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
    conn.execute("DROP TABLE IF EXISTS {0}".format(TABLE))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v640] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v640] 完成: feature_flag_targeting_rules 就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v640 verify] FAIL: DB 不存在')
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
        print('[v640 rollback] 完成（删除定向规则表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建定向规则表与索引。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
