# -*- coding: utf-8 -*-
"""v543 —— `fulfillment_orders.workflow_run_id` 类型对齐：INTEGER → VARCHAR(200)。

依据:
  docs/specs/spec-fulfillment-orchestration-wiring-2026-12-12.md §8-V1 / §0 契约

为什么需要:
  `workflow_runs.id` 是 `uuid4().hex`（TEXT），而 v164 把「单 ↔ run」锚点列建成了 INTEGER。
  SQLite 亲和性会把 hex 文本原样存下（属「能跑但声明撒谎」），MySQL 严格模式则直接写入失败。
  故按 §8-V1 决议新增本迁移，只改列类型，不改任何数据语义。

范围（严格限定）:
  · 只重建 `fulfillment_orders`，把 `workflow_run_id` 换成 VARCHAR(200)（= `tasks.workflow_run_id` 同型）；
  · 复用 `rebuild_table_with_checks`：保留既有列定义 / CHECK / 索引 / 引用视图；
  · 已对齐（TEXT 亲和性）时 [SKIP]。

幂等: 重建前比较归一化类型，一致即返回。
回滚: 同法重建回 INTEGER（文本值在 SQLite 仍可存，属尽力而为）。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import rebuild_table_with_checks, sqlite_type_affinity

MIGRATION_NAME = 'v543__fulfillment_order_run_id_type'

TABLE = 'fulfillment_orders'
COLUMN = 'workflow_run_id'
TARGET_TYPE = 'VARCHAR(200)'
LEGACY_TYPE = 'INTEGER'


def _column_type(conn, table, column):
    from meta.migrations import _migration_schema as _ms
    if _ms._is_pg(conn):
        for row in conn.execute(
                'SELECT column_name, data_type FROM information_schema.columns '
                'WHERE table_name=%s AND table_schema=current_schema()',
                (table,)):
            if str(row[0]).lower() == column.lower():
                return row[1] or ''
        return ''
    for row in conn.execute('PRAGMA table_info("%s")' % table):
        if row[1] == column:
            return row[2] or ''
    return ''


def migrate_conn(conn):
    """在 autocommit 连接（isolation_level=None）上重建；事务由 rebuild 自管。"""
    from meta.migrations import _migration_schema as _ms
    current = _column_type(conn, TABLE, COLUMN)
    if not current:
        print('  - [SKIP] %s.%s 不存在' % (TABLE, COLUMN))
        return True
    if sqlite_type_affinity(current) == sqlite_type_affinity(TARGET_TYPE):
        print('  - [SKIP] %s.%s 已是 %s' % (TABLE, COLUMN, current))
        return True
    if _ms._is_pg(conn):
        conn.execute(
            'ALTER TABLE %s ALTER COLUMN %s TYPE %s USING CAST(%s AS TEXT)'
            % (TABLE, COLUMN, TARGET_TYPE, COLUMN))
        conn.commit()
        print('  + ALTER %s: %s.%s %s → %s'
              % (TABLE, TABLE, COLUMN, current, TARGET_TYPE))
        return True
    rebuilt = rebuild_table_with_checks(
        '', TABLE, {}, types={COLUMN: TARGET_TYPE}, conn=conn)
    print('  + REBUILD %s: %s.%s %s → %s'
          % (TABLE, TABLE, COLUMN, current, TARGET_TYPE))
    return rebuilt


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v543] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        print('[v543] 开始: fulfillment_orders.workflow_run_id 类型对齐')
        migrate_conn(conn)
        print('[v543] 迁移完成')
        return True
    finally:
        conn.close()


def verify_conn(conn):
    current = _column_type(conn, TABLE, COLUMN)
    if not current:
        print('[v543 verify] [SKIP] 表 / 列不存在（新库走 v164 建表）')
        return True
    if sqlite_type_affinity(current) != sqlite_type_affinity(TARGET_TYPE):
        print('[v543 verify] FAIL: %s.%s 仍为 %s' % (TABLE, COLUMN, current))
        return False
    print('[v543 verify] OK（%s.%s=%s）' % (TABLE, COLUMN, current))
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v543 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    from meta.migrations import _migration_schema as _ms
    current = _column_type(conn, TABLE, COLUMN)
    if not current or sqlite_type_affinity(current) == sqlite_type_affinity(LEGACY_TYPE):
        return True
    if _ms._is_pg(conn):
        conn.execute(
            'ALTER TABLE %s ALTER COLUMN %s TYPE %s USING %s::integer'
            % (TABLE, COLUMN, LEGACY_TYPE, COLUMN))
        conn.commit()
        return True
    rebuild_table_with_checks('', TABLE, {}, types={COLUMN: LEGACY_TYPE}, conn=conn)
    return True


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v543 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback