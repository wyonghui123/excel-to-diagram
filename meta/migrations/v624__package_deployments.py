# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有运行期账本表 package_deployments 的 DDL 与索引（不进 schema 基线）。
"""v624 — 包部署账本表 package_deployments（CD-4 / spec-layered §9 决策 8）。

范围：
  1. 新建独立账本表 package_deployments（与 app_deployments 分离，通过
     plan_hash / code_release_id 关联环境发布），含 component 结果明细 JSON；
  2. 建幂等唯一键 uq_package_deployments_release（同租户/环境下同包同版本
     同摘要收敛为一条账本记录）与检索索引；
  3. 与 meta/schemas/package_deployments.yaml 元数据声明保持一致（运行期表，
     schema 基线不预建，由本迁移建表）。

幂等：CREATE TABLE/INDEX IF NOT EXISTS。
回滚：删除账本表与索引。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

TABLE = 'package_deployments'

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'tenant_id', 'env', 'package_code', 'package_type', 'version',
    'package_sha256', 'plan_hash', 'status', 'previous_version',
    'rollback_ref', 'approval', 'operator', 'code_release_id',
    'components_json', 'created_at', 'updated_at',
)

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_package_deployments_release',
    'idx_package_deployments_plan_hash',
    'idx_package_deployments_tenant_status',
)

_CREATE_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS package_deployments (
    id              INTEGER PRIMARY KEY,
    tenant_id       INTEGER NOT NULL DEFAULT 0,
    env             TEXT NOT NULL DEFAULT 'default',
    package_code    TEXT NOT NULL,
    package_type    TEXT NOT NULL,
    version         TEXT NOT NULL,
    package_sha256  TEXT NOT NULL,
    plan_hash       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    previous_version TEXT NOT NULL DEFAULT '',
    rollback_ref    TEXT NOT NULL DEFAULT '',
    approval        TEXT NOT NULL DEFAULT '',
    operator        TEXT NOT NULL DEFAULT '',
    code_release_id TEXT NOT NULL DEFAULT '',
    components_json TEXT NOT NULL DEFAULT '[]',
    created_at      DATETIME,
    updated_at      DATETIME
)
"""

_CREATE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS package_deployments (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL DEFAULT 0,
    env             VARCHAR(32) NOT NULL DEFAULT 'default',
    package_code    VARCHAR(128) NOT NULL,
    package_type    VARCHAR(32) NOT NULL,
    version         VARCHAR(32) NOT NULL,
    package_sha256  VARCHAR(64) NOT NULL,
    plan_hash       VARCHAR(64) NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'pending',
    previous_version VARCHAR(32) NOT NULL DEFAULT '',
    rollback_ref    VARCHAR(128) NOT NULL DEFAULT '',
    approval        VARCHAR(128) NOT NULL DEFAULT '',
    operator        VARCHAR(128) NOT NULL DEFAULT '',
    code_release_id VARCHAR(128) NOT NULL DEFAULT '',
    components_json JSONB NOT NULL DEFAULT '[]',
    created_at      TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_package_deployments_release "
    "ON package_deployments(tenant_id, env, package_code, version, package_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_package_deployments_plan_hash "
    "ON package_deployments(plan_hash)",
    "CREATE INDEX IF NOT EXISTS idx_package_deployments_tenant_status "
    "ON package_deployments(tenant_id, status)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v624] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        conn.execute(_CREATE_TABLE_SQLITE)
        for index_sql in _INDEX_SQL:
            conn.execute(index_sql)
        conn.commit()
        print('[v624] 完成: package_deployments 账本表与索引就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v624 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        from meta.migrations._migration_schema import (
            has_table, index_names, table_columns,
        )
        if not has_table(conn, TABLE):
            print('[v624 verify] FAIL: 缺表 {0}'.format(TABLE))
            return False
        columns = set(table_columns(conn, TABLE))
        missing = [col for col in REQUIRED_COLUMNS if col not in columns]
        if missing:
            print('[v624 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
            return False
        indexes = set(index_names(conn, TABLE))
        missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
        if missing_idx:
            print('[v624 verify] FAIL: 缺索引 {0}'.format(', '.join(missing_idx)))
            return False
        print('[v624 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        for index_name in EXPECTED_INDEXES:
            conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
        conn.execute("DROP TABLE IF EXISTS {0}".format(TABLE))
        conn.commit()
        print('[v624 rollback] 完成（删除 package_deployments 账本表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建账本表与索引（运行期表不进 PG 基线，冷建由此兜底）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    conn.execute(_CREATE_TABLE_PG)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    return True


downgrade = rollback
