# -*- coding: utf-8 -*-
"""v530：计件跨期补发字段 `piece_rate_records.retro_of_id`。

依据: docs/specs/spec-hcm-piece-rate-2026-12-11.md §12.8.3 补发
      · 补发用显式 retro_of_id 指向原记录，替代 origin_key 前缀语义；
      · 正/负两行落在新期间（历史期间不改数），source_type=RETRO；
      · 本迁移只加 nullable 列，存量记录保持 NULL，行为不变。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations.v528__hcm_piece_rate_rule import (
    _column_names,
    _rebuild_without_columns,
)

MIGRATION_NAME = 'v530__hcm_piece_rate_retro_of_id'
PARAMS = {}

RECORD_TABLE = 'piece_rate_records'
#: 新增列 (列名, 类型定义)；nullable 无默认值，存量行保持 NULL
RECORD_COLUMNS = [
    ('retro_of_id', 'INTEGER'),
]


def migrate_conn(conn):
    """在已打开连接上加列（不提交，事务由调用方控制）。"""
    existing = set(_column_names(conn, RECORD_TABLE))
    for column, ddl in RECORD_COLUMNS:
        if column in existing:
            continue
        conn.execute(
            'ALTER TABLE %s ADD COLUMN %s %s' % (RECORD_TABLE, column, ddl))
    return True


def verify_conn(conn):
    """校验新列存在。"""
    columns = set(_column_names(conn, RECORD_TABLE))
    return all(column in columns for column, _ddl in RECORD_COLUMNS)


def rollback_conn(conn):
    """在已打开连接上移除新列（不提交，事务由调用方控制）。"""
    if getattr(conn, 'is_pg_shim', False):
        existing = set(_column_names(conn, RECORD_TABLE))
        for column, _ddl in RECORD_COLUMNS:
            if column in existing:
                conn.execute(
                    'ALTER TABLE %s DROP COLUMN %s' % (RECORD_TABLE, column))
        return True
    _rebuild_without_columns(
        conn, RECORD_TABLE, [column for column, _ddl in RECORD_COLUMNS])
    return True


def migrate(db_path):
    """加列（幂等：按 PRAGMA table_info 判重）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v530 migrate] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v530 migrate] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    """校验新列存在。"""
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    """移除新列（整表重建，幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v530 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        rollback_conn(conn)
        print('[v530 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target)