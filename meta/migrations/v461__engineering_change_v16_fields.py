# -*- coding: utf-8 -*-
"""v461 - G4 工程变更单 v1.6 字段补齐

依据: docs/specs/spec-project-g4-engineering-bom-2026-11-03.md §5.2 / §5.3 / §9

背景:
  spec v1.6 要求 `engineering_change` 增加审批留痕 3 列，
  `engineering_change_line` 增加匹配键显式列与固定用量 / 可选件固化列 6 列。
  `v200` 仅建表且不可回改，增量列在本迁移中 ALTER 补齐（spec §9）。

动作:
  1. PRAGMA 判列；缺则 ALTER TABLE ADD COLUMN（头表 3 列 + 明细 6 列）
  2. 存量明细按 source_structure_line_id / structure_line_id 回填
     operation_seq / substitute_group_code / old-new fixed_qty / old-new optional_flag
     （只填 NULL，幂等）

回滚:
  列保留（SQLite 删列需重建表）；回填值不清空，避免破坏业务数据。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v461__engineering_change_v16_fields'

HEADER_TABLE = 'engineering_changes'
LINE_TABLE = 'engineering_change_lines'

#: 增量列 DDL（与 schema_generator 的字符串列宽对齐）
COLUMNS = {
    HEADER_TABLE: {
        'submitted_at': 'DATETIME NULL',
        'approved_at': 'DATETIME NULL',
        'approved_by': 'VARCHAR(40) NULL',
    },
    LINE_TABLE: {
        'operation_seq': 'INTEGER NULL',
        'substitute_group_code': 'VARCHAR(40) NULL',
        'old_fixed_qty': 'REAL NULL',
        'new_fixed_qty': 'REAL NULL',
        'old_optional_flag': 'INTEGER NULL',
        'new_optional_flag': 'INTEGER NULL',
    },
}

#: 回填语句：只填 NULL；来源行优先，目标行兜底
BACKFILL_SQL = (
    """
    UPDATE engineering_change_lines
    SET operation_seq = COALESCE(operation_seq, (
            SELECT sl.operation_seq FROM item_structure_lines sl
            WHERE sl.id = COALESCE(engineering_change_lines.source_structure_line_id,
                                   engineering_change_lines.structure_line_id))),
        substitute_group_code = COALESCE(substitute_group_code, (
            SELECT sl.substitute_group_code FROM item_structure_lines sl
            WHERE sl.id = COALESCE(engineering_change_lines.source_structure_line_id,
                                   engineering_change_lines.structure_line_id)))
    WHERE operation_seq IS NULL OR substitute_group_code IS NULL
    """,
    """
    UPDATE engineering_change_lines
    SET old_fixed_qty = COALESCE(old_fixed_qty, (
            SELECT sl.fixed_qty FROM item_structure_lines sl
            WHERE sl.id = engineering_change_lines.structure_line_id)),
        old_optional_flag = COALESCE(old_optional_flag, (
            SELECT sl.optional_flag FROM item_structure_lines sl
            WHERE sl.id = engineering_change_lines.structure_line_id))
    WHERE structure_line_id IS NOT NULL
      AND (old_fixed_qty IS NULL OR old_optional_flag IS NULL)
    """,
    """
    UPDATE engineering_change_lines
    SET new_fixed_qty = COALESCE(new_fixed_qty, (
            SELECT sl.fixed_qty FROM item_structure_lines sl
            WHERE sl.id = engineering_change_lines.source_structure_line_id)),
        new_optional_flag = COALESCE(new_optional_flag, (
            SELECT sl.optional_flag FROM item_structure_lines sl
            WHERE sl.id = engineering_change_lines.source_structure_line_id))
    WHERE source_structure_line_id IS NOT NULL
      AND (new_fixed_qty IS NULL OR new_optional_flag IS NULL)
    """,
)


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


def _do_backfill(conn):
    if not _table_exists(conn, LINE_TABLE) or \
            not _table_exists(conn, 'item_structure_lines'):
        print('  - [SKIP] 缺表，跳过回填')
        return 0
    info = _column_info(conn, LINE_TABLE)
    if any(name not in info for name in COLUMNS[LINE_TABLE]):
        print('  - [SKIP] 增量列缺失，跳过回填')
        return 0
    updated = 0
    for sql in BACKFILL_SQL:
        updated += conn.execute(sql).rowcount or 0
    print('  - [UPDATE] 明细固化列回填 %s 行' % updated)
    return updated


def migrate(db_path, skip_backup=False):
    print('[v461] 工程变更单 v1.6 字段补齐')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        _do_columns(conn)
        _do_backfill(conn)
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
    print('[v461 rollback] 列保留（SQLite 删列需重建表）；回填值不清空')
    return True


downgrade = rollback