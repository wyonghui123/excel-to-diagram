# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有 governance_execution_refs 表与变更/目标/发布步骤执行引用列（runtime-managed，不进 schema 基线）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新增的表/列/索引（生产不执行 down migration）。
"""v671 — L23 B 执行引用模型与步骤结果引用（23.4/23.5）。

范围：
  1. 新建 governance_execution_refs（不可变 ExecutionRef 索引：ref_code 唯一，
     关联 change/target/effect_kind/resolver/digest/plan_hash/metadata，只存引用与摘要）；
  2. governance_change_requests 追加 effect_kind / execution_ref_json /
     parent_change_id / compensation_plan_json（白名单 JSON，不存 payload/密钥）；
  3. governance_change_request_targets 追加 execution_ref_json / receipt_json；
  4. rollout_steps 追加 result_ref / execution_ref_json / receipt_json；
  5. 与 meta/schemas/governance_execution_refs.yaml 等字段声明一致。

幂等：CREATE TABLE/INDEX IF NOT EXISTS；ALTER TABLE 前探测列是否已存在。
回滚：删除索引/表与追加列（仅测试/开发库）。
PG：migrate_pg 走 run_pg_migration_conn（ALTER/CREATE 均幂等探测）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, List, Tuple

from meta.migrations._migration_schema import has_table, index_names, table_columns

TABLE_REFS = 'governance_execution_refs'
TABLE_SEED_BATCHES = 'seed_manifest_batches'
TABLES: Tuple[str, ...] = (TABLE_REFS, TABLE_SEED_BATCHES)

REQUIRED_COLUMNS_REFS: Tuple[str, ...] = (
    'id', 'ref_code', 'change_request_id', 'target_id', 'effect_kind',
    'tenant_id', 'env', 'resolver_type', 'resolver_ref', 'content_digest',
    'plan_hash', 'snapshot_ref', 'schema_version', 'metadata_json',
    'execution_ref_json', 'created_at',
)
REQUIRED_COLUMNS_SEED_BATCHES: Tuple[str, ...] = (
    'id', 'batch_code', 'tenant_id', 'env', 'seed_code', 'version',
    'manifest_sha256', 'content_digest', 'content_json', 'created_at',
)
REQUIRED_COLUMNS_BY_TABLE = {
    TABLE_REFS: REQUIRED_COLUMNS_REFS,
    TABLE_SEED_BATCHES: REQUIRED_COLUMNS_SEED_BATCHES,
}

EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'governance_change_requests': (
        ('effect_kind TEXT', 'effect_kind'),
        ('execution_ref_json TEXT', 'execution_ref_json'),
        ('parent_change_id INTEGER', 'parent_change_id'),
        ('compensation_plan_json TEXT', 'compensation_plan_json'),
    ),
    'governance_change_request_targets': (
        ('execution_ref_json TEXT', 'execution_ref_json'),
        ('receipt_json TEXT', 'receipt_json'),
    ),
    'rollout_steps': (
        ('result_ref TEXT', 'result_ref'),
        ('execution_ref_json TEXT', 'execution_ref_json'),
        ('receipt_json TEXT', 'receipt_json'),
    ),
}

EXPECTED_INDEXES_BY_TABLE = {
    TABLE_REFS: (
        'uq_governance_execution_refs_ref_code',
        'idx_governance_execution_refs_change',
        'idx_governance_execution_refs_target',
        'idx_governance_execution_refs_effect_kind',
    ),
    TABLE_SEED_BATCHES: (
        'uq_seed_manifest_batches_code',
        'idx_seed_manifest_batches_seed',
    ),
}
EXPECTED_INDEXES: Tuple[str, ...] = tuple(
    idx for group in EXPECTED_INDEXES_BY_TABLE.values() for idx in group)

_CREATE_REFS_SQLITE = """
CREATE TABLE IF NOT EXISTS governance_execution_refs (
    id                  INTEGER PRIMARY KEY,
    ref_code            TEXT NOT NULL,
    change_request_id   INTEGER NOT NULL,
    target_id           INTEGER,
    effect_kind         TEXT NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 0,
    env                 TEXT NOT NULL DEFAULT 'default',
    resolver_type       TEXT NOT NULL,
    resolver_ref        TEXT NOT NULL,
    content_digest      TEXT NOT NULL,
    plan_hash           TEXT,
    snapshot_ref        TEXT,
    schema_version      TEXT NOT NULL DEFAULT '1.0',
    metadata_json       TEXT NOT NULL DEFAULT '{}',
    execution_ref_json  TEXT NOT NULL,
    created_at          DATETIME
)
"""

_CREATE_REFS_PG = """
CREATE TABLE IF NOT EXISTS governance_execution_refs (
    id                  BIGSERIAL PRIMARY KEY,
    ref_code            VARCHAR(64) NOT NULL,
    change_request_id   BIGINT NOT NULL,
    target_id           BIGINT,
    effect_kind         VARCHAR(32) NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 0,
    env                 VARCHAR(16) NOT NULL DEFAULT 'default',
    resolver_type       VARCHAR(32) NOT NULL,
    resolver_ref        VARCHAR(256) NOT NULL,
    content_digest      VARCHAR(64) NOT NULL,
    plan_hash           VARCHAR(64),
    snapshot_ref        VARCHAR(256),
    schema_version      VARCHAR(16) NOT NULL DEFAULT '1.0',
    metadata_json       TEXT NOT NULL DEFAULT '{}',
    execution_ref_json  TEXT NOT NULL,
    created_at          TIMESTAMPTZ
)
"""

_CREATE_SEED_BATCHES_SQLITE = """
CREATE TABLE IF NOT EXISTS seed_manifest_batches (
    id                  INTEGER PRIMARY KEY,
    batch_code          TEXT NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 0,
    env                 TEXT NOT NULL DEFAULT 'default',
    seed_code           TEXT NOT NULL,
    version             TEXT NOT NULL,
    manifest_sha256     TEXT NOT NULL,
    content_digest      TEXT NOT NULL,
    content_json        TEXT NOT NULL,
    created_at          DATETIME
)
"""

_CREATE_SEED_BATCHES_PG = """
CREATE TABLE IF NOT EXISTS seed_manifest_batches (
    id                  BIGSERIAL PRIMARY KEY,
    batch_code          VARCHAR(64) NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 0,
    env                 VARCHAR(16) NOT NULL DEFAULT 'default',
    seed_code           VARCHAR(64) NOT NULL,
    version             VARCHAR(32) NOT NULL,
    manifest_sha256     VARCHAR(64) NOT NULL,
    content_digest      VARCHAR(64) NOT NULL,
    content_json        TEXT NOT NULL,
    created_at          TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_execution_refs_ref_code "
    "ON governance_execution_refs(ref_code)",
    "CREATE INDEX IF NOT EXISTS idx_governance_execution_refs_change "
    "ON governance_execution_refs(change_request_id)",
    "CREATE INDEX IF NOT EXISTS idx_governance_execution_refs_target "
    "ON governance_execution_refs(target_id)",
    "CREATE INDEX IF NOT EXISTS idx_governance_execution_refs_effect_kind "
    "ON governance_execution_refs(effect_kind)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_seed_manifest_batches_code "
    "ON seed_manifest_batches(batch_code)",
    "CREATE INDEX IF NOT EXISTS idx_seed_manifest_batches_seed "
    "ON seed_manifest_batches(tenant_id, env, seed_code, version)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return ['v633__change_control_tables.py', 'v637__fleet_rollout_tables.py']


def _columns(conn, table: str) -> set:
    try:
        return set(table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _has_index(conn, table: str, index_name: str) -> bool:
    try:
        return index_name in set(index_names(conn, table))
    except Exception:  # noqa: BLE001
        return False


def migrate_conn(conn) -> bool:
    conn.execute(_CREATE_REFS_SQLITE)
    conn.execute(_CREATE_SEED_BATCHES_SQLITE)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    for table, columns in EXTEND_COLUMNS.items():
        if not has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for ddl, name in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, ddl))
            print('  + ALTER TABLE %s ADD COLUMN %s' % (table, name))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v671] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v671] 完成: governance_execution_refs 与执行引用/结果列就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v671 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        problems: List[str] = []
        for table in TABLES:
            if not has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            existing = _columns(conn, table)
            for column in REQUIRED_COLUMNS_BY_TABLE[table]:
                if column not in existing:
                    problems.append('缺列: %s.%s' % (table, column))
            for index_name in EXPECTED_INDEXES_BY_TABLE.get(table, ()):
                if not _has_index(conn, table, index_name):
                    problems.append('缺索引: %s' % index_name)
        for table, columns in EXTEND_COLUMNS.items():
            if not has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name not in existing:
                    problems.append('缺列: %s.%s' % (table, name))
        if problems:
            print('[v671 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v671 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        for index_name in EXPECTED_INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % index_name)
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_SEED_BATCHES)
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_REFS)
        for table, columns in EXTEND_COLUMNS.items():
            if not has_table(conn, table):
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name not in existing:
                    continue
                try:
                    conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
                except sqlite3.OperationalError as exc:
                    print('  ! 无法删除 %s.%s（%s），保留' % (table, name, exc))
        conn.commit()
        print('[v671 rollback] 完成（删除执行引用表/列/索引）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    conn.execute(_CREATE_REFS_PG)
    conn.execute(_CREATE_SEED_BATCHES_PG)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    for table, columns in EXTEND_COLUMNS.items():
        for ddl, _name in columns:
            conn.execute('ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s'
                         % (table, ddl))
    return True


downgrade = rollback
