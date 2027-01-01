# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按平台既有口径直写 DDL/索引并调用 owner helper 做回填与引用归一。
"""v620 — type_definitions 租户化（spec-rule-model-evolution §15.15.4 / CD-2）。

覆盖:
  1. type_definitions 补 tenant_id（存量回填 1 = 本企业）与 uid（租户身份列）；
  2. 唯一键 idx_type_definition_scope_code 改为 (tenant_id, scope_bo, level, code)；
  3. uq_type_default_role 改为 (tenant_id, scope_bo, level, document_role)
     WHERE is_default = 1；补 idx_type_definitions_tenant；
  4. 同租户引用归一：default_type_id / reversal_type_id 按同租户编码重映射，
     number_sequence_id 绑定同租户同 code 序列（跨租户/悬空引用清理）。
  5. 平台标准模板（tenant_id=0）由 type_dictionary_tenant.promote_platform_templates
     在开通/初始化时幂等提升，本迁移不自动复制模板（避免存量库重复码）。

幂等: 列按探测补齐，索引 DROP/CREATE，引用归一可重跑。
回滚: 删除新索引并恢复旧索引（跨租户重复码时不恢复旧唯一索引）；保留 tenant_id 列。
PG: 基线已含新列/索引；migrate_pg 以 IF NOT EXISTS 幂等兜底并回填 tenant_id。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    table_columns as _ms_table_columns,
)

TABLE = 'type_definitions'

EXPECTED_COLUMNS: Tuple[str, ...] = ('tenant_id', 'uid')

EXPECTED_INDEXES: Tuple[str, ...] = (
    'idx_type_definition_scope_code',
    'uq_type_default_role',
    'idx_type_definitions_tenant',
    'ux_type_definitions_uid',
)


def requires_tables() -> list:
    return [TABLE]


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate_conn(conn) -> bool:
    try:
        if not _ms_has_table(conn, TABLE):
            print('[v620] SKIP: {0} 不存在'.format(TABLE))
            return True
        columns = set(_ms_table_columns(conn, TABLE))
        if 'tenant_id' not in columns:
            conn.execute(
                "ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1".format(TABLE))
        if 'uid' not in columns:
            conn.execute(
                "ALTER TABLE {0} ADD COLUMN uid TEXT(40)".format(TABLE))
        conn.execute(
            "UPDATE {0} SET tenant_id = 1 WHERE tenant_id IS NULL".format(TABLE))

        # 唯一键/索引：按新租户键重建（旧索引同名同表，先删后建）
        conn.execute("DROP INDEX IF EXISTS idx_type_definition_scope_code")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_type_definition_scope_code "
            "ON {0}(tenant_id, scope_bo, level, code)".format(TABLE))
        conn.execute("DROP INDEX IF EXISTS uq_type_default_role")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_type_default_role "
            "ON {0}(tenant_id, scope_bo, level, document_role) "
            "WHERE is_default = 1".format(TABLE))
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_type_definitions_tenant "
            "ON {0}(tenant_id)".format(TABLE))
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_type_definitions_uid "
            "ON {0}(uid)".format(TABLE))

        # 同租户引用归一：default/reversal 重映射、序列绑定同租户
        from meta.core.type_dictionary_tenant import normalize_tenant_references
        stats = normalize_tenant_references(conn)
        conn.commit()
        print('[v620] 完成: type_definitions 租户化，归一 {0}'.format(stats))
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v620] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _ms_has_table(conn, TABLE):
        print('[v620 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(_ms_table_columns(conn, TABLE))
    missing = [col for col in EXPECTED_COLUMNS if col not in columns]
    if missing:
        print('[v620 verify] FAIL: {0} 缺列 {1}'.format(TABLE, ', '.join(missing)))
        return False
    indexes = set(_ms_index_names(conn, TABLE))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing_idx:
        print('[v620 verify] FAIL: {0} 缺索引 {1}'.format(
            TABLE, ', '.join(missing_idx)))
        return False
    print('[v620 verify] PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v620 verify] FAIL: DB 不存在')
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
        if not _ms_has_table(conn, TABLE):
            print('[v620 rollback] 表不存在，跳过')
            return True
        conn.execute("DELETE FROM {0} WHERE tenant_id = 0".format(TABLE))
        conn.execute("DROP INDEX IF EXISTS uq_type_default_role")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_type_default_role "
            "ON {0}(scope_bo, level, document_role) WHERE is_default = 1".format(TABLE))
        conn.execute("DROP INDEX IF EXISTS idx_type_definition_scope_code")
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_type_definition_scope_code "
                "ON {0}(scope_bo, level, code)".format(TABLE))
        except sqlite3.IntegrityError:
            print('[v620 rollback] 存在跨租户同码行，保留租户复合唯一索引')
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_type_definition_scope_code "
                "ON {0}(tenant_id, scope_bo, level, code)".format(TABLE))
        conn.execute("DROP INDEX IF EXISTS idx_type_definitions_tenant")
        conn.commit()
        print('[v620 rollback] 完成（tenant_id 列保留）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：基线已含 tenant_id/复合索引，仍按 IF NOT EXISTS 兜底。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    conn.execute(
        "ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1".format(TABLE))
    conn.execute(
        "ALTER TABLE {0} ADD COLUMN uid VARCHAR(40)".format(TABLE))
    conn.execute(
        "UPDATE {0} SET tenant_id = 1 WHERE tenant_id IS NULL".format(TABLE))
    conn.execute("DROP INDEX IF EXISTS idx_type_definition_scope_code")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_type_definition_scope_code "
        "ON {0}(tenant_id, scope_bo, level, code)".format(TABLE))
    conn.execute("DROP INDEX IF EXISTS uq_type_default_role")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_type_default_role "
        "ON {0}(tenant_id, scope_bo, level, document_role) "
        "WHERE is_default = 1".format(TABLE))
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_type_definitions_tenant "
        "ON {0}(tenant_id)".format(TABLE))
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_type_definitions_uid "
        "ON {0}(uid)".format(TABLE))
    return True


downgrade = rollback
