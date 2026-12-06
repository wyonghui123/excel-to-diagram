# -*- coding: utf-8 -*-
"""v462 - G4 工程变更单 v1.7 基线快照字段

依据: docs/specs/spec-project-g4-engineering-bom-2026-11-03.md §9 / §9.1

背景:
  spec v1.7 要求在 `engineering_change` 头表保存目标结构行签名，
  用于 `submit` 后、`approve` / `apply` 前检测目标 BOM 被并发改动
  （命中报 `EC_BASELINE_DRIFT`）。存量单保持 NULL，视为跳过比对。

动作:
  1. PRAGMA 判列；缺则 ALTER TABLE ADD COLUMN（头表 2 列）
  2. 不回填：存量单无审批基线，NULL 即「不校验」

回滚:
  列保留（SQLite 删列需重建表）；签名值不清空，避免破坏审计线索。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v462__engineering_change_baseline'

HEADER_TABLE = 'engineering_changes'

#: 增量列 DDL（与 schema_generator 的字符串列宽对齐）
COLUMNS = {
    HEADER_TABLE: {
        'baseline_hash': 'VARCHAR(64) NULL',
        'baseline_at': 'DATETIME NULL',
    },
}


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]
    ).fetchone())


def _column_info(conn, table):
    return {row[1]: row for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def _do_columns(conn):
    for table, columns in COLUMNS.items():
        if not _table_exists(conn, table):
            print('  - [SKIP] 缺表 %s，跳过补列' % table)
            continue
        info = _column_info(conn, table)
        for name, ddl in columns.items():
            if name in info:
                print('  - [SKIP] 列 %s.%s 已存在' % (table, name))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
            print('  - [ALTER] 列 %s.%s' % (table, name))


def migrate(db_path, skip_backup=False):
    print('[v462] 工程变更单基线快照字段')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        _do_columns(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        checks = {}
        for table, columns in COLUMNS.items():
            info = _column_info(conn, table)
            for name in columns:
                checks['%s.%s' % (table, name)] = name in info
        return {'ok': all(checks.values()), 'checks': checks}
    finally:
        conn.close()


def rollback(db_path):
    print('[v462 rollback] 列保留（SQLite 删列需重建表）；签名值不清空')
    return True


downgrade = rollback