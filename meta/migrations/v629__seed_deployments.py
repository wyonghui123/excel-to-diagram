# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有运行期账本表 seed_deployments 的 DDL 与索引（不进 schema 基线）。
"""v629 — 主数据种子部署账本表 seed_deployments 与 master_data 权限码（AI-L4r / spec-layered §14.4）。

范围：
  1. 新建独立账本表 seed_deployments（与 package_deployments 分账本），含行级结果
     JSON 与可空 code_release_id；
  2. 建幂等唯一键 uq_seed_deployments_release（同租户/环境下同种子同版本同摘要
     收敛为一条账本记录）与检索索引；
  3. 播种 master_data:read / master_data:write 权限码（种子导入 API 鉴权沿用）；
  4. 与 meta/schemas/seed_deployments.yaml 元数据声明保持一致（运行期表，
     schema 基线不预建，由本迁移建表）。

幂等：CREATE TABLE/INDEX IF NOT EXISTS；权限码按 code 幂等补种。
回滚：删除账本表/索引与本次新增的权限码。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.migrations import _seed_helper as seed_helper
from meta.migrations._migration_schema import sqlite_ddl_with_autoincrement as _ms_ddl

TABLE = 'seed_deployments'

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'tenant_id', 'env', 'seed_code', 'version', 'seed_sha256',
    'plan_hash', 'status', 'approval', 'applied_by', 'applied_at',
    'result_json', 'code_release_id', 'created_at', 'updated_at',
)

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_seed_deployments_release',
    'idx_seed_deployments_plan_hash',
    'idx_seed_deployments_tenant_status',
)

PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ('master_data:read', '主数据种子只读/计划'),
    ('master_data:write', '主数据种子导入/账本写入'),
)

_CREATE_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS seed_deployments (
    id              INTEGER PRIMARY KEY,
    tenant_id       INTEGER NOT NULL DEFAULT 0,
    env             TEXT NOT NULL DEFAULT 'default',
    seed_code       TEXT NOT NULL,
    version         TEXT NOT NULL,
    seed_sha256     TEXT NOT NULL,
    plan_hash       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'applied',
    approval        TEXT NOT NULL DEFAULT '',
    applied_by      TEXT NOT NULL DEFAULT '',
    applied_at      DATETIME,
    result_json     TEXT NOT NULL DEFAULT '{}',
    code_release_id TEXT,
    created_at      DATETIME,
    updated_at      DATETIME
)
"""

_CREATE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS seed_deployments (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL DEFAULT 0,
    env             VARCHAR(32) NOT NULL DEFAULT 'default',
    seed_code       VARCHAR(64) NOT NULL,
    version         VARCHAR(32) NOT NULL,
    seed_sha256     VARCHAR(64) NOT NULL,
    plan_hash       VARCHAR(64) NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'applied',
    approval        VARCHAR(128) NOT NULL DEFAULT '',
    applied_by      VARCHAR(128) NOT NULL DEFAULT '',
    applied_at      TIMESTAMPTZ,
    result_json     JSONB NOT NULL DEFAULT '{}',
    code_release_id VARCHAR(128),
    created_at      TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_seed_deployments_release "
    "ON seed_deployments(tenant_id, env, seed_code, version, seed_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_seed_deployments_plan_hash "
    "ON seed_deployments(plan_hash)",
    "CREATE INDEX IF NOT EXISTS idx_seed_deployments_tenant_status "
    "ON seed_deployments(tenant_id, status)",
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
    seed_helper.ensure_permissions(conn, PERMISSIONS)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    if not has_table(conn, TABLE):
        print('[v629 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(table_columns(conn, TABLE))
    missing = [col for col in REQUIRED_COLUMNS if col not in columns]
    if missing:
        print('[v629 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    indexes = set(index_names(conn, TABLE))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing_idx:
        print('[v629 verify] FAIL: 缺索引 {0}'.format(', '.join(missing_idx)))
        return False
    perm_problems = seed_helper.verify_permissions(
        conn, [code for code, _ in PERMISSIONS])
    if perm_problems:
        print('[v629 verify] FAIL: {0}'.format('; '.join(perm_problems)))
        return False
    print('[v629 verify] PASS')
    return True


def rollback_conn(conn) -> bool:
    for index_name in EXPECTED_INDEXES:
        conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
    conn.execute("DROP TABLE IF EXISTS {0}".format(TABLE))
    seed_helper.delete_permissions(conn, [code for code, _ in PERMISSIONS])
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v629] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v629] 完成: seed_deployments 账本表、索引与 master_data 权限码就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v629 verify] FAIL: DB 不存在')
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
        print('[v629 rollback] 完成（删除 seed_deployments 账本表与权限码）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建账本表与索引并补种权限码（运行期表不进 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
