# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有 rollout_plans / rollout_steps 的 DDL 与索引（runtime-managed，不进 schema 基线）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的索引/表（生产不执行 down migration）。
"""v637 — 舰队发布表 rollout_plans / rollout_steps（PR-1.3 / TG-1.2）。

范围：
  1. 新建 rollout_plans（1:1 变更发布计划：策略/状态/自动回退/健康门控引用/当前环）；
  2. 新建 rollout_steps（按环/租户/env 的有序步骤、尝试次数、错误码、健康摘要白名单）；
  3. 唯一/索引契约见 spec §4.3.5：
     rollout_plans.change_request_id 唯一；rollout_steps(rollout_plan_id, sequence) 唯一；
     rollout_steps(rollout_plan_id, tenant_id, env) 唯一；(status, sequence) 索引；
  4. 与 meta/schemas/{rollout_plans,rollout_steps}.yaml 字段声明一致；状态词表 owner
     meta/core/fleet_rollout_contract.py，本表不写枚举 CHECK。

幂等：CREATE TABLE/INDEX IF NOT EXISTS。
回滚：删除索引/表（仅测试/开发库）。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

TABLE = 'rollout_plans'
TABLE_STEPS = 'rollout_steps'
TABLES: Tuple[str, ...] = (TABLE, TABLE_STEPS)

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'change_request_id', 'strategy', 'status', 'auto_rollback',
    'health_gate_ref', 'current_ring', 'created_by', 'paused_reason',
    'created_at', 'started_at', 'finished_at', 'updated_at',
)

REQUIRED_COLUMNS_STEPS: Tuple[str, ...] = (
    'id', 'rollout_plan_id', 'sequence', 'ring_code', 'tenant_id', 'env',
    'status', 'change_target_id', 'attempt_count', 'last_error_code',
    'health_json', 'started_at', 'finished_at',
)

REQUIRED_COLUMNS_BY_TABLE = {
    TABLE: REQUIRED_COLUMNS,
    TABLE_STEPS: REQUIRED_COLUMNS_STEPS,
}

EXPECTED_INDEXES_BY_TABLE = {
    TABLE: (
        'uq_rollout_plans_change_request',
        'idx_rollout_plans_status_updated',
    ),
    TABLE_STEPS: (
        'uq_rollout_steps_plan_sequence',
        'uq_rollout_steps_plan_target',
        'idx_rollout_steps_status_sequence',
        'idx_rollout_steps_plan_status',
    ),
}
EXPECTED_INDEXES: Tuple[str, ...] = tuple(
    idx for group in EXPECTED_INDEXES_BY_TABLE.values() for idx in group)

_CREATE_PLANS_SQLITE = """
CREATE TABLE IF NOT EXISTS rollout_plans (
    id                 INTEGER PRIMARY KEY,
    change_request_id  INTEGER NOT NULL,
    strategy           TEXT NOT NULL DEFAULT 'all_at_once',
    status             TEXT NOT NULL DEFAULT 'draft',
    auto_rollback      INTEGER NOT NULL DEFAULT 1,
    health_gate_ref    TEXT NOT NULL DEFAULT '',
    current_ring       TEXT,
    created_by         TEXT NOT NULL DEFAULT '',
    paused_reason      TEXT NOT NULL DEFAULT '',
    created_at         DATETIME,
    started_at         DATETIME,
    finished_at        DATETIME,
    updated_at         DATETIME
)
"""

_CREATE_STEPS_SQLITE = """
CREATE TABLE IF NOT EXISTS rollout_steps (
    id               INTEGER PRIMARY KEY,
    rollout_plan_id  INTEGER NOT NULL,
    sequence         INTEGER NOT NULL,
    ring_code        TEXT NOT NULL,
    tenant_id        INTEGER NOT NULL DEFAULT 0,
    env              TEXT NOT NULL DEFAULT 'default',
    status           TEXT NOT NULL DEFAULT 'pending',
    change_target_id INTEGER,
    attempt_count    INTEGER NOT NULL DEFAULT 0,
    last_error_code  TEXT,
    health_json      TEXT NOT NULL DEFAULT '{}',
    started_at       DATETIME,
    finished_at      DATETIME
)
"""

_CREATE_PLANS_PG = """
CREATE TABLE IF NOT EXISTS rollout_plans (
    id                 BIGSERIAL PRIMARY KEY,
    change_request_id  BIGINT NOT NULL,
    strategy           VARCHAR(16) NOT NULL DEFAULT 'all_at_once',
    status             VARCHAR(20) NOT NULL DEFAULT 'draft',
    auto_rollback      SMALLINT NOT NULL DEFAULT 1,
    health_gate_ref    VARCHAR(128) NOT NULL DEFAULT '',
    current_ring       VARCHAR(24),
    created_by         VARCHAR(64) NOT NULL DEFAULT '',
    paused_reason      VARCHAR(500) NOT NULL DEFAULT '',
    created_at         TIMESTAMPTZ,
    started_at         TIMESTAMPTZ,
    finished_at        TIMESTAMPTZ,
    updated_at         TIMESTAMPTZ
)
"""

_CREATE_STEPS_PG = """
CREATE TABLE IF NOT EXISTS rollout_steps (
    id               BIGSERIAL PRIMARY KEY,
    rollout_plan_id  BIGINT NOT NULL,
    sequence         INTEGER NOT NULL,
    ring_code        VARCHAR(24) NOT NULL,
    tenant_id        INTEGER NOT NULL DEFAULT 0,
    env              VARCHAR(16) NOT NULL DEFAULT 'default',
    status           VARCHAR(20) NOT NULL DEFAULT 'pending',
    change_target_id BIGINT,
    attempt_count    INTEGER NOT NULL DEFAULT 0,
    last_error_code  VARCHAR(48),
    health_json      TEXT NOT NULL DEFAULT '{}',
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_rollout_plans_change_request "
    "ON rollout_plans(change_request_id)",
    "CREATE INDEX IF NOT EXISTS idx_rollout_plans_status_updated "
    "ON rollout_plans(status, updated_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_rollout_steps_plan_sequence "
    "ON rollout_steps(rollout_plan_id, sequence)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_rollout_steps_plan_target "
    "ON rollout_steps(rollout_plan_id, tenant_id, env)",
    "CREATE INDEX IF NOT EXISTS idx_rollout_steps_status_sequence "
    "ON rollout_steps(status, sequence)",
    "CREATE INDEX IF NOT EXISTS idx_rollout_steps_plan_status "
    "ON rollout_steps(rollout_plan_id, status)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate_conn(conn) -> bool:
    if getattr(conn, 'is_pg_shim', False):
        ddls = (_CREATE_PLANS_PG, _CREATE_STEPS_PG)
    else:
        ddls = (_CREATE_PLANS_SQLITE, _CREATE_STEPS_SQLITE)
    for ddl in ddls:
        conn.execute(ddl)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    for table in TABLES:
        if not has_table(conn, table):
            print('[v637 verify] FAIL: 缺表 {0}'.format(table))
            return False
        columns = set(table_columns(conn, table))
        missing = [
            col for col in REQUIRED_COLUMNS_BY_TABLE[table]
            if col not in columns]
        if missing:
            print('[v637 verify] FAIL: {0} 缺列 {1}'.format(
                table, ', '.join(missing)))
            return False
        indexes = set(index_names(conn, table))
        missing_idx = [
            idx for idx in EXPECTED_INDEXES_BY_TABLE[table]
            if idx not in indexes]
        if missing_idx:
            print('[v637 verify] FAIL: {0} 缺索引 {1}'.format(
                table, ', '.join(missing_idx)))
            return False
    print('[v637 verify] PASS')
    return True


def rollback_conn(conn) -> bool:
    for index_name in EXPECTED_INDEXES:
        conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
    for table in reversed(TABLES):
        conn.execute("DROP TABLE IF EXISTS {0}".format(table))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v637] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v637] 完成: rollout_plans/rollout_steps 就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v637 verify] FAIL: DB 不存在')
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
        print('[v637 rollback] 完成（删除舰队发布表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建 rollout_plans/rollout_steps 与索引。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
