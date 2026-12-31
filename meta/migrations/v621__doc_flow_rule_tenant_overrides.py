# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按平台既有口径重建 doc_flow_rule 表（租户覆盖键 + 声明字段）。
"""v621 — doc_flow_rule 租户覆盖与声明字段（spec-rule-model-evolution §15.15.4 / CD-3）。

覆盖:
  1. doc_flow_rule 补 tenant_id（0=平台默认规则，存量行回填 0）与声明式字段：
     direction / source_doc_type / target_doc_type / source_line_type /
     target_line_type / merge_key / merge_strategy；
  2. 唯一键改 (tenant_id, rule_id)（uq_doc_flow_rule_tenant_rule），
     租户可保存同 rule_id 覆盖行；
  3. 建 idx_doc_flow_rule_source_target 支撑租户解析/目录过滤；
  4. 与 meta/schemas/doc_flow_rule.yaml 元数据声明保持一致。

幂等: 已有 tenant_id 列（新库由 schema 同步创建）时只补索引，不重建。
回滚: 删除租户覆盖行（tenant_id>0）与新索引；保留列与平台默认行。
PG: migrate_pg 以 ADD COLUMN IF NOT EXISTS / DROP CONSTRAINT IF EXISTS / 索引幂等兜底。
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

TABLE = 'doc_flow_rule'
NEW_TABLE = 'doc_flow_rule__v621'

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'tenant_id', 'rule_id', 'source_bo', 'target_bo', 'direction',
    'source_doc_type', 'target_doc_type', 'source_line_type', 'target_line_type',
    'merge_key', 'merge_strategy',
)

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_doc_flow_rule_tenant_rule',
    'idx_doc_flow_rule_source_target',
)

_OLD_COLUMNS: Tuple[str, ...] = (
    'rule_id', 'source_bo', 'target_bo', 'source_qty_field', 'target_qty_field',
    'pool', 'status', 'check_hook', 'map_hook', 'create_hook', 'field_map',
    'copied_fields', 'condition', 'transform', 'lookup_ref', 'split_key',
    'target_line_bo', 'head_fk_field', 'display_fields', 'created_at', 'updated_at',
)

_NEW_TABLE_DDL = """
CREATE TABLE doc_flow_rule__v621 (
    tenant_id       INTEGER NOT NULL DEFAULT 0,
    rule_id         TEXT NOT NULL,
    source_bo       TEXT NOT NULL,
    target_bo       TEXT NOT NULL,
    source_qty_field TEXT NOT NULL DEFAULT 'quantity',
    target_qty_field TEXT NOT NULL DEFAULT '',
    pool            TEXT NOT NULL DEFAULT 'default',
    direction       TEXT NOT NULL DEFAULT 'push',
    source_doc_type TEXT NOT NULL DEFAULT '',
    target_doc_type TEXT NOT NULL DEFAULT '',
    source_line_type TEXT NOT NULL DEFAULT '',
    target_line_type TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'active',
    check_hook      TEXT,
    map_hook        TEXT,
    create_hook     TEXT,
    field_map       TEXT NOT NULL DEFAULT '{}',
    copied_fields   TEXT NOT NULL DEFAULT '[]',
    condition       TEXT NOT NULL DEFAULT '',
    transform       TEXT NOT NULL DEFAULT '{}',
    lookup_ref      TEXT NOT NULL DEFAULT '{}',
    split_key       TEXT NOT NULL DEFAULT '[]',
    merge_key       TEXT NOT NULL DEFAULT '[]',
    merge_strategy  TEXT NOT NULL DEFAULT 'sum',
    target_line_bo  TEXT NOT NULL DEFAULT '',
    head_fk_field   TEXT NOT NULL DEFAULT '',
    display_fields  TEXT NOT NULL DEFAULT '[]',
    created_at      TEXT,
    updated_at      TEXT,
    PRIMARY KEY (tenant_id, rule_id)
)
"""


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _ensure_indexes(conn) -> None:
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_flow_rule_tenant_rule "
        "ON doc_flow_rule(tenant_id, rule_id)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_rule_source_target "
        "ON doc_flow_rule(tenant_id, source_bo, target_bo, status)")


def migrate_conn(conn) -> bool:
    """在既有连接上执行 v621（不 commit / 不 close）。"""
    try:
        from meta.migrations._migration_schema import set_legacy_alter_table
        set_legacy_alter_table(conn, True)
        if not _ms_has_table(conn, TABLE):
            print('[v621] SKIP: {0} 不存在（由 schema 同步/启动期建表）'.format(TABLE))
            return True
        columns = set(_ms_table_columns(conn, TABLE))
        if 'tenant_id' not in columns:
            # 存量表：rule_id 单列主键需重建为 (tenant_id, rule_id) 复合键
            conn.execute("DROP TABLE IF EXISTS {0}".format(NEW_TABLE))
            conn.execute(_NEW_TABLE_DDL)
            present = [col for col in _OLD_COLUMNS if col in columns]
            target_cols = ['tenant_id'] + present
            source_cols = ['0'] + present
            conn.execute(
                "INSERT INTO {0} ({1}) SELECT {2} FROM {3}".format(
                    NEW_TABLE, ', '.join(target_cols),
                    ', '.join(source_cols), TABLE))
            old_count = conn.execute(
                "SELECT COUNT(*) FROM {0}".format(TABLE)).fetchone()[0]
            new_count = conn.execute(
                "SELECT COUNT(*) FROM {0}".format(NEW_TABLE)).fetchone()[0]
            if old_count != new_count:
                raise RuntimeError(
                    'v621 迁移行数不一致: {0} != {1}'.format(old_count, new_count))
            conn.execute("DROP TABLE {0}".format(TABLE))
            conn.execute("ALTER TABLE {0} RENAME TO {1}".format(NEW_TABLE, TABLE))
        else:
            for col, ddl in (
                ('direction', "TEXT NOT NULL DEFAULT 'push'"),
                ('source_doc_type', "TEXT NOT NULL DEFAULT ''"),
                ('target_doc_type', "TEXT NOT NULL DEFAULT ''"),
                ('source_line_type', "TEXT NOT NULL DEFAULT ''"),
                ('target_line_type', "TEXT NOT NULL DEFAULT ''"),
                ('merge_key', "TEXT NOT NULL DEFAULT '[]'"),
                ('merge_strategy', "TEXT NOT NULL DEFAULT 'sum'"),
            ):
                if col not in columns:
                    conn.execute(
                        "ALTER TABLE {0} ADD COLUMN {1} {2}".format(TABLE, col, ddl))
            conn.execute(
                "UPDATE {0} SET tenant_id = 0 WHERE tenant_id IS NULL".format(TABLE))
        _ensure_indexes(conn)
        print('[v621] 完成: doc_flow_rule 租户覆盖键与声明字段就绪')
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v621] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        if not migrate_conn(conn):
            return False
        conn.commit()
        return True
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    """在既有连接上校验 v621（不 close）。"""
    if not _ms_has_table(conn, TABLE):
        print('[v621 verify] FAIL: 缺表 {0}'.format(TABLE))
        return False
    columns = set(_ms_table_columns(conn, TABLE))
    missing = [col for col in REQUIRED_COLUMNS if col not in columns]
    if missing:
        print('[v621 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    indexes = set(_ms_index_names(conn, TABLE))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in indexes]
    if missing_idx:
        print('[v621 verify] FAIL: 缺索引 {0}'.format(', '.join(missing_idx)))
        return False
    print('[v621 verify] PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v621 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """在既有连接上回滚 v621（不 commit / 不 close）。"""
    if not _ms_has_table(conn, TABLE):
        print('[v621 rollback] 表不存在，跳过')
        return True
    columns = set(_ms_table_columns(conn, TABLE))
    if 'tenant_id' in columns:
        conn.execute("DELETE FROM {0} WHERE tenant_id <> 0".format(TABLE))
    conn.execute("DROP INDEX IF EXISTS uq_doc_flow_rule_tenant_rule")
    conn.execute("DROP INDEX IF EXISTS idx_doc_flow_rule_source_target")
    print('[v621 rollback] 完成（保留列与平台默认行）')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        if not rollback_conn(conn):
            return False
        conn.commit()
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：补列 + 释放旧单列主键 + 建租户复合唯一键。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    # PG 基线不含运行期表（schema_generator RUNTIME_MANAGED_TABLES）；冷建时由此兜底建表
    conn.execute(
        "CREATE TABLE IF NOT EXISTS doc_flow_rule ("
        " tenant_id INTEGER NOT NULL DEFAULT 0,"
        " rule_id VARCHAR(80) NOT NULL,"
        " source_bo VARCHAR(64) NOT NULL,"
        " target_bo VARCHAR(64) NOT NULL,"
        " direction VARCHAR(16) NOT NULL DEFAULT 'push',"
        " source_qty_field VARCHAR(64) NOT NULL DEFAULT 'quantity',"
        " target_qty_field VARCHAR(64) NOT NULL DEFAULT '',"
        " source_doc_type VARCHAR(64) NOT NULL DEFAULT '',"
        " target_doc_type VARCHAR(64) NOT NULL DEFAULT '',"
        " source_line_type VARCHAR(64) NOT NULL DEFAULT '',"
        " target_line_type VARCHAR(64) NOT NULL DEFAULT '',"
        " pool VARCHAR(32) NOT NULL DEFAULT 'default',"
        " condition TEXT NOT NULL DEFAULT '',"
        " field_map JSONB NOT NULL DEFAULT '{}',"
        " copied_fields JSONB NOT NULL DEFAULT '[]',"
        " transform JSONB NOT NULL DEFAULT '{}',"
        " lookup_ref JSONB NOT NULL DEFAULT '{}',"
        " split_key JSONB NOT NULL DEFAULT '[]',"
        " merge_key JSONB NOT NULL DEFAULT '[]',"
        " merge_strategy VARCHAR(16) NOT NULL DEFAULT 'sum',"
        " target_line_bo VARCHAR(64) NOT NULL DEFAULT '',"
        " head_fk_field VARCHAR(64) NOT NULL DEFAULT '',"
        " display_fields JSONB NOT NULL DEFAULT '[]',"
        " check_hook VARCHAR(128),"
        " map_hook VARCHAR(128),"
        " create_hook VARCHAR(128),"
        " status VARCHAR(16) NOT NULL DEFAULT 'active',"
        " created_at TIMESTAMPTZ,"
        " updated_at TIMESTAMPTZ,"
        " PRIMARY KEY (tenant_id, rule_id))"
    )
    for col, ddl in (
        ('tenant_id', 'INTEGER NOT NULL DEFAULT 0'),
        ('direction', "VARCHAR(16) NOT NULL DEFAULT 'push'"),
        ('source_doc_type', "VARCHAR(64) NOT NULL DEFAULT ''"),
        ('target_doc_type', "VARCHAR(64) NOT NULL DEFAULT ''"),
        ('source_line_type', "VARCHAR(64) NOT NULL DEFAULT ''"),
        ('target_line_type', "VARCHAR(64) NOT NULL DEFAULT ''"),
        ('merge_key', "TEXT NOT NULL DEFAULT '[]'"),
        ('merge_strategy', "VARCHAR(16) NOT NULL DEFAULT 'sum'"),
    ):
        conn.execute(
            "ALTER TABLE {0} ADD COLUMN IF NOT EXISTS {1} {2}".format(
                TABLE, col, ddl))
    conn.execute("UPDATE {0} SET tenant_id = 0 WHERE tenant_id IS NULL".format(TABLE))
    # 旧表 rule_id 单列主键阻止跨租户同 rule_id 覆盖；释放之，改由唯一索引约束
    conn.execute("ALTER TABLE {0} DROP CONSTRAINT IF EXISTS {0}_pkey".format(TABLE))
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_flow_rule_tenant_rule "
        "ON {0}(tenant_id, rule_id)".format(TABLE))
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_flow_rule_source_target "
        "ON {0}(tenant_id, source_bo, target_bo, status)".format(TABLE))
    return True


downgrade = rollback
