# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有运行期安装态表 extension_package_installations 的 DDL 与索引（不进 schema 基线）。
"""v630 — 扩展包安装态表 extension_package_installations（AI-L6r / spec-layered §14.5）。

范围：
  1. 新建扩展包安装态表（唯一键 tenant_id+publisher+namespace+package_code），
     记录 installed_version/status/managed_json/source_deployment_id；
  2. 建来源账本关联与租户状态检索索引；
  3. 与 meta/schemas/extension_package_installations.yaml 元数据声明保持一致
     （运行期表，schema 基线不预建，由本迁移建表）。

幂等：CREATE TABLE/INDEX IF NOT EXISTS。
回滚：删除安装态表与索引。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.migrations._migration_schema import sqlite_ddl_with_autoincrement as _ms_ddl

TABLE = 'extension_package_installations'

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'tenant_id', 'publisher', 'namespace', 'package_code',
    'installed_version', 'package_type', 'status', 'managed_json',
    'source_deployment_id', 'installed_at', 'updated_at',
)

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_extension_package_installations_identity',
    'idx_extension_package_installations_tenant_status',
    'idx_extension_package_installations_deployment',
)

_CREATE_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS extension_package_installations (
    id                   INTEGER PRIMARY KEY,
    tenant_id            INTEGER NOT NULL DEFAULT 0,
    publisher            TEXT NOT NULL,
    namespace            TEXT NOT NULL,
    package_code         TEXT NOT NULL,
    installed_version    TEXT NOT NULL,
    package_type         TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'installed',
    managed_json         TEXT NOT NULL DEFAULT '{}',
    source_deployment_id INTEGER,
    installed_at         DATETIME,
    updated_at           DATETIME
)
"""

_CREATE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS extension_package_installations (
    id                   BIGSERIAL PRIMARY KEY,
    tenant_id            INTEGER NOT NULL DEFAULT 0,
    publisher            VARCHAR(64) NOT NULL,
    namespace            VARCHAR(64) NOT NULL,
    package_code         VARCHAR(64) NOT NULL,
    installed_version    VARCHAR(32) NOT NULL,
    package_type         VARCHAR(16) NOT NULL,
    status               VARCHAR(16) NOT NULL DEFAULT 'installed',
    managed_json         JSONB NOT NULL DEFAULT '{}',
    source_deployment_id BIGINT,
    installed_at         TIMESTAMPTZ,
    updated_at           TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_extension_package_installations_identity "
    "ON extension_package_installations"
    "(tenant_id, publisher, namespace, package_code)",
    "CREATE INDEX IF NOT EXISTS idx_extension_package_installations_tenant_status "
    "ON extension_package_installations(tenant_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_extension_package_installations_deployment "
    "ON extension_package_installations(source_deployment_id)",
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
        print('[v630 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(table_columns(conn, TABLE))
    missing = [col for col in REQUIRED_COLUMNS if col not in columns]
    if missing:
        print('[v630 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    indexes = set(index_names(conn, TABLE))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing_idx:
        print('[v630 verify] FAIL: 缺索引 {0}'.format(', '.join(missing_idx)))
        return False
    print('[v630 verify] PASS')
    return True


def rollback_conn(conn) -> bool:
    for index_name in EXPECTED_INDEXES:
        conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
    conn.execute("DROP TABLE IF EXISTS {0}".format(TABLE))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v630] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v630] 完成: extension_package_installations 安装态表与索引就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v630 verify] FAIL: DB 不存在')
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
        print('[v630 rollback] 完成（删除 extension_package_installations 安装态表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建安装态表与索引（运行期表不进 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
