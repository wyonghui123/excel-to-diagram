# -*- coding: utf-8 -*-
"""v463 - G4 工程变更单：到期自动应用标志（P2-1）

依据: docs/specs/spec-project-g4-engineering-bom-2026-11-03.md §9 / §9.4.3

背景:
  spec v1.8 引入 opt-in 的「到期自动应用」：变更单在 approved 后勾选
  `is_auto_apply`，由外部计划任务调用 `apply_due()` 在生效日到达时应用。
  字段真源是 `meta/schemas/engineering_change.yaml`；本迁移只桥接存量库。

动作:
  1. PRAGMA 判列；缺则 ALTER TABLE ADD COLUMN（is_auto_apply INTEGER DEFAULT 0）
  2. 不回填：存量单维持 NULL，视为未勾选（候选条件为 = 1）

回滚:
  列保留（SQLite 删列需重建表）；不改存量值，避免丢失用户 opt-in 记录。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v463__engineering_change_auto_apply'

HEADER_TABLE = 'engineering_changes'

#: 增量列 DDL（与 sync_schema 快照一致）
COLUMNS = {
    HEADER_TABLE: {
        'is_auto_apply': 'INTEGER DEFAULT 0',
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
    print('[v463] 工程变更单到期自动应用标志')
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
    print('[v463 rollback] 列保留（SQLite 删列需重建表）；不改存量值')
    return True


downgrade = rollback