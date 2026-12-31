# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有 package_registry_artifacts 的 DDL 与索引（runtime-managed，不进 schema 基线）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的索引/表与权限种子（生产不执行 down migration）。
"""v666 — 制品仓库表 package_registry_artifacts 与 registry:publish 权限种子（PR-1.4 / TG-1.3）。

范围：
  1. 新建 package_registry_artifacts（不可变制品索引：元数据/sha256/签名/SBOM/依赖摘要/状态）；
  2. 唯一/索引契约见 spec §4.3.6：
     (publisher,namespace,package_code,package_version) 唯一；
     (package_code,package_version,status) 索引；package_sha256 索引；
  3. 补种 registry:publish 权限码（owner governance_permissions_contract.py）；
  4. 与 meta/schemas/package_registry_artifacts.yaml 字段声明一致；状态词表 owner
     meta/core/package_registry_contract.py，本表不写枚举 CHECK。

幂等：CREATE TABLE/INDEX IF NOT EXISTS；权限按 code 幂等补种。
回滚：删除索引/表与权限码（仅测试/开发库）。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建并补种权限。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.core import governance_permissions_contract as gov_perm
from meta.migrations import _seed_helper as seed_helper

TABLE = 'package_registry_artifacts'
TABLES: Tuple[str, ...] = (TABLE,)

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'publisher', 'namespace', 'package_code', 'package_version',
    'package_type', 'format_version', 'platform_compat', 'manifest_sha256',
    'package_sha256', 'signature_status', 'signature_ref', 'sbom_ref',
    'provenance_ref', 'size_bytes', 'storage_uri', 'status', 'metadata_json',
    'published_at', 'verified_at', 'created_at',
)
REQUIRED_COLUMNS_BY_TABLE = {TABLE: REQUIRED_COLUMNS}

EXPECTED_INDEXES_BY_TABLE = {
    TABLE: (
        'uq_package_registry_artifacts_version',
        'idx_package_registry_artifacts_pkg_status',
        'idx_package_registry_artifacts_sha256',
        'idx_package_registry_artifacts_identity',
    ),
}
EXPECTED_INDEXES: Tuple[str, ...] = tuple(
    idx for group in EXPECTED_INDEXES_BY_TABLE.values() for idx in group)

PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    (gov_perm.PERMISSION_REGISTRY_PUBLISH, '制品仓库发布（登记/验签/发布）'),
)

_CREATE_SQLITE = """
CREATE TABLE IF NOT EXISTS package_registry_artifacts (
    id                INTEGER PRIMARY KEY,
    publisher         TEXT NOT NULL,
    namespace         TEXT NOT NULL,
    package_code      TEXT NOT NULL,
    package_version   TEXT NOT NULL,
    package_type      TEXT NOT NULL DEFAULT 'customizing',
    format_version    TEXT,
    platform_compat   TEXT,
    manifest_sha256   TEXT,
    package_sha256    TEXT NOT NULL,
    signature_status  TEXT NOT NULL DEFAULT 'unsigned',
    signature_ref     TEXT,
    sbom_ref          TEXT,
    provenance_ref    TEXT,
    size_bytes        INTEGER NOT NULL DEFAULT 0,
    storage_uri       TEXT,
    status            TEXT NOT NULL DEFAULT 'uploaded',
    metadata_json     TEXT NOT NULL DEFAULT '{}',
    published_at      DATETIME,
    verified_at       DATETIME,
    created_at        DATETIME
)
"""

_CREATE_PG = """
CREATE TABLE IF NOT EXISTS package_registry_artifacts (
    id                BIGSERIAL PRIMARY KEY,
    publisher         VARCHAR(64) NOT NULL,
    namespace         VARCHAR(64) NOT NULL,
    package_code      VARCHAR(64) NOT NULL,
    package_version   VARCHAR(32) NOT NULL,
    package_type      VARCHAR(24) NOT NULL DEFAULT 'customizing',
    format_version    VARCHAR(16),
    platform_compat   VARCHAR(32),
    manifest_sha256   VARCHAR(64),
    package_sha256    VARCHAR(64) NOT NULL,
    signature_status  VARCHAR(16) NOT NULL DEFAULT 'unsigned',
    signature_ref     VARCHAR(256),
    sbom_ref          VARCHAR(256),
    provenance_ref    VARCHAR(256),
    size_bytes        BIGINT NOT NULL DEFAULT 0,
    storage_uri       VARCHAR(512),
    status            VARCHAR(16) NOT NULL DEFAULT 'uploaded',
    metadata_json     JSONB NOT NULL DEFAULT '{}',
    published_at      TIMESTAMPTZ,
    verified_at       TIMESTAMPTZ,
    created_at        TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_package_registry_artifacts_version "
    "ON package_registry_artifacts(publisher, namespace, package_code, "
    "package_version)",
    "CREATE INDEX IF NOT EXISTS idx_package_registry_artifacts_pkg_status "
    "ON package_registry_artifacts(package_code, package_version, status)",
    "CREATE INDEX IF NOT EXISTS idx_package_registry_artifacts_sha256 "
    "ON package_registry_artifacts(package_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_package_registry_artifacts_identity "
    "ON package_registry_artifacts(publisher, namespace, package_code, status)",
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
    seed_helper.ensure_permissions(conn, PERMISSIONS)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    if not has_table(conn, TABLE):
        print('[v666 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(table_columns(conn, TABLE))
    missing = [col for col in REQUIRED_COLUMNS if col not in columns]
    if missing:
        print('[v666 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    indexes = set(index_names(conn, TABLE))
    missing_idx = [
        idx for idx in EXPECTED_INDEXES_BY_TABLE[TABLE]
        if idx not in indexes]
    if missing_idx:
        print('[v666 verify] FAIL: 缺索引 {0}'.format(
            ', '.join(missing_idx)))
        return False
    problems = seed_helper.verify_permissions(
        conn, [code for code, _ in PERMISSIONS])
    if problems:
        print('[v666 verify] FAIL: {0}'.format('; '.join(problems)))
        return False
    print('[v666 verify] PASS')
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
        print('[v666] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v666] 完成: package_registry_artifacts 与 registry:publish 就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v666 verify] FAIL: DB 不存在')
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
        print('[v666 rollback] 完成（删除制品仓库表与 registry:publish）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建制品仓库表/索引并补种 registry:publish。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
