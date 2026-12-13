# -*- coding: utf-8 -*-
"""v551 —— 商品 / 换算表新增列（M-7 分批加列）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §3 / §8
  · items: is_weighted（称重标识，T1）/ near_expiry_days / min_remaining_shelf_life_days /
    style_code（款式编码）；
  · item_uom_conversions: level_no（包装层级，默认 1）/ is_sales_uom（销售单位标志）。
    level_no 唯一索引不在此处创建 —— 存量行默认同为 1，需先回填（v553）再建索引。

幂等: PRAGMA table_info 判列存在后再 ALTER TABLE ADD COLUMN。
回滚: 不删列（SQLite 删列需重建表，按 Expand-Contract 保留）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v551__item_master_data_columns'

ITEM_TABLE = 'items'
CONV_TABLE = 'item_uom_conversions'

#: (表, 列, 列定义) —— 与 generated_schema.sql 逐字一致
COLUMNS = (
    (ITEM_TABLE, 'is_weighted', 'INTEGER NOT NULL DEFAULT 0'),
    (ITEM_TABLE, 'near_expiry_days', 'INTEGER'),
    (ITEM_TABLE, 'min_remaining_shelf_life_days', 'INTEGER'),
    (ITEM_TABLE, 'style_code', 'VARCHAR(40)'),
    (CONV_TABLE, 'level_no', 'INTEGER NOT NULL DEFAULT 1'),
    (CONV_TABLE, 'is_sales_uom', 'INTEGER NOT NULL DEFAULT 0'),
)

STYLE_INDEX = 'CREATE INDEX IF NOT EXISTS idx_item_style_code ON items(style_code)'


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def migrate_conn(conn):
    """在已打开连接上逐列补齐（缺表跳过，列已存在跳过）。"""
    added = 0
    for table, column, definition in COLUMNS:
        if not _has_table(conn, table):
            print('  - [SKIP] 表 %s 不存在' % table)
            continue
        if column in _column_names(conn, table):
            print('  - [SKIP] %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE "%s" ADD COLUMN "%s" %s'
                     % (table, column, definition))
        added += 1
        print('  + ALTER %s ADD %s' % (table, column))
    if _has_table(conn, ITEM_TABLE):
        conn.execute(STYLE_INDEX)
    print('  + 新增列 %d 个' % added)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v551] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v551] 开始: 商品 / 换算表新增列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v551] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, ITEM_TABLE):
            print('[v551 verify] [SKIP] items 不存在（快照库走 schema 建表）')
            return True
        problems = []
        for table, column, _ in COLUMNS:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            if column not in _column_names(conn, table):
                problems.append('缺列: %s.%s' % (table, column))
        if problems:
            print('[v551 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v551 verify] OK: 6 列')
        return True
    finally:
        conn.close()


def rollback(db_path):
    print('[v551 rollback] 不删列（Expand-Contract 保留）；如需回退请重建表')
    return True


downgrade = rollback