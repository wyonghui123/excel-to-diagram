# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按平台既有口径直写 DDL/索引并回填 provenance（CD-6 / spec §9 决策 6）。
"""v626 — 属性字典 provenance 与三层来源唯一键（spec-layered-config-delivery CD-6）。

覆盖:
  1. attribute_definitions / attribute_scopes / item_group_attributes 补宿主 provenance 字段：
     origin / source_package_code / source_package_version（默认 tenant / '' / ''）；
  2. 平台行（tenant_id = 0）回填 origin = 'platform'；
  3. 唯一键加入 origin / source_package_code 维度（同租户同 code 允许 baseline 与 override 并存）：
     - idx_attribute_definition_tenant_code: (tenant_id, code, origin, source_package_code)
     - idx_attribute_scope_tenant_attr_scope:
       (tenant_id, attribute_id, scope_type, scope_ref, origin, source_package_code)
     - uq_item_group_attribute:
       (item_group_id, attribute_code, origin, source_package_code)
  4. 枚举/优先级/宿主字段集合由 meta/core/attribute_origin.py 声明，本迁移不复制枚举。

幂等: 列按探测补齐；索引 DROP/CREATE；回填 UPDATE 可重跑。
回滚: 删除新索引并尝试恢复旧唯一索引（多层同 code 并存时不恢复）；保留 provenance 列。
PG: migrate_pg 以 ADD COLUMN IF NOT EXISTS / 索引幂等兜底并回填平台行。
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

DEFINITION_TABLE = 'attribute_definitions'
SCOPE_TABLE = 'attribute_scopes'
ITEM_GROUP_TABLE = 'item_group_attributes'

TABLES: Tuple[str, ...] = (DEFINITION_TABLE, SCOPE_TABLE, ITEM_GROUP_TABLE)

PROVENANCE_COLUMNS: Tuple[str, ...] = (
    'origin', 'source_package_code', 'source_package_version')

EXPECTED_INDEXES = {
    DEFINITION_TABLE: ('idx_attribute_definition_tenant_code',),
    SCOPE_TABLE: ('idx_attribute_scope_tenant_attr_scope',),
    ITEM_GROUP_TABLE: ('uq_item_group_attribute',),
}

_NEW_UNIQUE_INDEX_SQL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_attribute_definition_tenant_code '
    'ON attribute_definitions(tenant_id, code, origin, source_package_code)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_attribute_scope_tenant_attr_scope '
    'ON attribute_scopes(tenant_id, attribute_id, scope_type, scope_ref, '
    'origin, source_package_code)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_group_attribute '
    'ON item_group_attributes(tenant_id, item_group_id, attribute_code, '
    'origin, source_package_code)',
)

_OLD_UNIQUE_INDEX_SQL = (
    (
        'DROP INDEX IF EXISTS idx_attribute_definition_tenant_code',
        'CREATE UNIQUE INDEX IF NOT EXISTS idx_attribute_definition_tenant_code '
        'ON attribute_definitions(tenant_id, code)',
    ),
    (
        'DROP INDEX IF EXISTS idx_attribute_scope_tenant_attr_scope',
        'CREATE UNIQUE INDEX IF NOT EXISTS idx_attribute_scope_tenant_attr_scope '
        'ON attribute_scopes(tenant_id, attribute_id, scope_type, scope_ref)',
    ),
    (
        'DROP INDEX IF EXISTS uq_item_group_attribute',
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_group_attribute '
        'ON item_group_attributes(tenant_id, item_group_id, attribute_code)',
    ),
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _ensure_provenance_columns(conn) -> None:
    for table in TABLES:
        if not _ms_has_table(conn, table):
            continue
        columns = set(_ms_table_columns(conn, table))
        if 'origin' not in columns:
            conn.execute(
                "ALTER TABLE {0} ADD COLUMN origin VARCHAR(20) NOT NULL "
                "DEFAULT 'tenant'".format(table))
        if 'source_package_code' not in columns:
            conn.execute(
                "ALTER TABLE {0} ADD COLUMN source_package_code VARCHAR(128) NOT NULL "
                "DEFAULT ''".format(table))
        if 'source_package_version' not in columns:
            conn.execute(
                "ALTER TABLE {0} ADD COLUMN source_package_version VARCHAR(40) NOT NULL "
                "DEFAULT ''".format(table))


def _backfill_platform_origin(conn) -> None:
    for table in TABLES:
        if not _ms_has_table(conn, table):
            continue
        conn.execute(
            "UPDATE {0} SET origin = 'platform' "
            "WHERE tenant_id = 0 AND origin <> 'platform'".format(table))


def _rebuild_unique_indexes(conn) -> None:
    if _ms_has_table(conn, DEFINITION_TABLE):
        conn.execute('DROP INDEX IF EXISTS idx_attribute_definition_tenant_code')
    if _ms_has_table(conn, SCOPE_TABLE):
        conn.execute('DROP INDEX IF EXISTS idx_attribute_scope_tenant_attr_scope')
    if _ms_has_table(conn, ITEM_GROUP_TABLE):
        conn.execute('DROP INDEX IF EXISTS uq_item_group_attribute')
    for sql in _NEW_UNIQUE_INDEX_SQL:
        table = sql.split(' ON ')[1].split('(')[0].strip()
        if _ms_has_table(conn, table):
            conn.execute(sql)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v626] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        existing = [t for t in TABLES if _ms_has_table(conn, t)]
        if not existing:
            print('[v626] SKIP: 属性字典三表均不存在')
            return True
        _ensure_provenance_columns(conn)
        _backfill_platform_origin(conn)
        _rebuild_unique_indexes(conn)
        conn.commit()
        print('[v626] 完成: 属性字典 provenance 与三层来源唯一键 {0}'.format(
            ','.join(existing)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v626 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        checked = 0
        for table in TABLES:
            if not _ms_has_table(conn, table):
                continue
            checked += 1
            columns = set(_ms_table_columns(conn, table))
            missing = [c for c in PROVENANCE_COLUMNS if c not in columns]
            if missing:
                print('[v626 verify] FAIL: {0} 缺列 {1}'.format(
                    table, ', '.join(missing)))
                return False
            indexes = set(_ms_index_names(conn, table))
            missing_idx = [
                idx for idx in EXPECTED_INDEXES[table] if idx not in indexes]
            if missing_idx:
                print('[v626 verify] FAIL: {0} 缺索引 {1}'.format(
                    table, ', '.join(missing_idx)))
                return False
        print('[v626 verify] PASS ({0} 表)'.format(checked))
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        for table, (drop_sql, create_old_sql) in zip(TABLES, _OLD_UNIQUE_INDEX_SQL):
            if not _ms_has_table(conn, table):
                continue
            conn.execute(drop_sql)
            try:
                conn.execute(create_old_sql)
            except sqlite3.IntegrityError:
                print('[v626 rollback] {0} 存在多层同 code 行，保留新唯一索引'.format(table))
                index_name = EXPECTED_INDEXES[table][0]
                conn.execute('DROP INDEX IF EXISTS {0}'.format(index_name))
                sql = next(
                    item for item in _NEW_UNIQUE_INDEX_SQL
                    if index_name in item)
                conn.execute(sql)
        conn.commit()
        print('[v626 rollback] 完成（provenance 列保留）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：ADD COLUMN IF NOT EXISTS / 索引 DROP-CREATE / 平台行回填。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    for table in TABLES:
        conn.execute(
            "ALTER TABLE {0} ADD COLUMN IF NOT EXISTS origin "
            "VARCHAR(20) NOT NULL DEFAULT 'tenant'".format(table))
        conn.execute(
            "ALTER TABLE {0} ADD COLUMN IF NOT EXISTS source_package_code "
            "VARCHAR(128) NOT NULL DEFAULT ''".format(table))
        conn.execute(
            "ALTER TABLE {0} ADD COLUMN IF NOT EXISTS source_package_version "
            "VARCHAR(40) NOT NULL DEFAULT ''".format(table))
        conn.execute(
            "UPDATE {0} SET origin = 'platform' "
            "WHERE tenant_id = 0 AND origin <> 'platform'".format(table))
    conn.execute('DROP INDEX IF EXISTS idx_attribute_definition_tenant_code')
    conn.execute('DROP INDEX IF EXISTS idx_attribute_scope_tenant_attr_scope')
    conn.execute('DROP INDEX IF EXISTS uq_item_group_attribute')
    for sql in _NEW_UNIQUE_INDEX_SQL:
        conn.execute(sql)
    return True


downgrade = rollback
