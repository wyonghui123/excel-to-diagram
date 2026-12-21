# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构迁移按平台既有口径直写 ALTER / 回填 / 索引。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移追加的列/索引（生产不执行 down migration）。
"""v670 —— 平台售后镜像补内部引用列 linked_case_id / linked_return_order_id。

依据:
  docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md §2.2 / §8 T2

变更:
  · ALTER channel_after_sales ADD COLUMN linked_case_id INTEGER
  · ALTER channel_after_sales ADD COLUMN linked_return_order_id INTEGER
  · 回填:
      linked_case_id ← 同单同外部售后单号/类型未结或已建 case（按 cases 关联关系）；
      linked_return_order_id ← 既有 internal_return_order_id（若指向退货单）；
  · 索引 idx_channel_after_sales_linked_case / idx_channel_after_sales_linked_return

说明: SQLite 无法在 ALTER 时追加外键；新建库由 generated_schema.sql 保证 FK。
幂等: 列按存在性跳过；索引 IF NOT EXISTS；回填仅处理空值行。
回滚: 删索引 + DROP COLUMN 两列（SQLite 3.35+）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v670__channel_after_sale_links'

TABLE = 'channel_after_sales'

COLUMNS = (
    ('linked_case_id',
     'ALTER TABLE channel_after_sales ADD COLUMN linked_case_id INTEGER'),
    ('linked_return_order_id',
     'ALTER TABLE channel_after_sales ADD COLUMN linked_return_order_id INTEGER'),
)

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_channel_after_sales_linked_case '
    'ON channel_after_sales(linked_case_id)',
    'CREATE INDEX IF NOT EXISTS idx_channel_after_sales_linked_return '
    'ON channel_after_sales(linked_return_order_id)',
)


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return list(_ms_table_columns(conn, table))


def _do_columns(conn):
    if not _has_table(conn, TABLE):
        print('  - [SKIP] %s 不存在，跳过列扩展' % TABLE)
        return
    existing = set(_columns(conn, TABLE))
    for column, sql in COLUMNS:
        if column in existing:
            print('  - [SKIP] %s.%s 已存在' % (TABLE, column))
            continue
        conn.execute(sql)
        print('  + ALTER %s ADD COLUMN %s' % (TABLE, column))


def _do_backfill(conn):
    if not _has_table(conn, TABLE):
        return
    cols = set(_columns(conn, TABLE))
    if 'linked_return_order_id' in cols and 'internal_return_order_id' in cols:
        conn.execute(
            'UPDATE channel_after_sales SET linked_return_order_id = '
            'internal_return_order_id '
            'WHERE linked_return_order_id IS NULL '
            'AND internal_return_order_id IS NOT NULL')
        print('  + 回填 linked_return_order_id ← internal_return_order_id')
    # linked_case_id: 若已有 linked_case_id 为空且 cases 表存在，
    # 按 cases.external_ref = external_after_sale_no 且同订单回填。
    if 'linked_case_id' in cols and _has_table(conn, 'cases'):
        case_cols = set(_columns(conn, 'cases'))
        if 'external_ref' in case_cols and 'source_object_id' in case_cols:
            conn.execute(
                "UPDATE channel_after_sales SET linked_case_id = ("
                "  SELECT c.id FROM cases c "
                "  WHERE c.tenant_id = channel_after_sales.tenant_id "
                "    AND c.external_ref = channel_after_sales.external_after_sale_no "
                "    AND c.source_object_type = 'sales_order' "
                "    AND c.source_object_id = CAST(channel_after_sales.sales_order_id AS TEXT) "
                "  ORDER BY c.id DESC LIMIT 1) "
                "WHERE linked_case_id IS NULL "
                "AND external_after_sale_no IS NOT NULL "
                "AND sales_order_id IS NOT NULL")
            print('  + 回填 linked_case_id ← cases(external_ref)')


def _do_indexes(conn):
    if not _has_table(conn, TABLE):
        return
    for sql in INDEX_SQLS:
        conn.execute(sql)


def migrate_conn(conn):
    _do_columns(conn)
    _do_backfill(conn)
    _do_indexes(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v670] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v670] 开始: channel_after_sales 内部引用列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v670] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if not _has_table(conn, TABLE):
        problems.append('缺表 %s' % TABLE)
    else:
        cols = set(_columns(conn, TABLE))
        for column, _sql in COLUMNS:
            if column not in cols:
                problems.append('缺列 %s.%s' % (TABLE, column))
    if problems:
        print('[v670 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v670 verify] OK: linked_case_id / linked_return_order_id')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v670 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP INDEX IF EXISTS idx_channel_after_sales_linked_case')
        conn.execute('DROP INDEX IF EXISTS idx_channel_after_sales_linked_return')
        if _has_table(conn, TABLE):
            existing = set(_columns(conn, TABLE))
            for column, _sql in COLUMNS:
                if column in existing:
                    conn.execute(
                        'ALTER TABLE %s DROP COLUMN %s' % (TABLE, column))
        conn.commit()
        print('[v670 rollback] 已回滚内部引用列')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
