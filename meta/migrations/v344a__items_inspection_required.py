# -*- coding: utf-8 -*-
"""[Quality P0 2026-11-22] items.inspection_required 物理列（additive）

背景:
  质量检验 P0 需要按物料开关决定收货是否建检验单（spec §17.15.9-3）。
  平台既有 `item_attribute_values.inspection_required` 是通用参数位，
  但收货建检发生在库存分录之前、且需要可索引的高频筛选，故在 items 表
  增加物理列（与 spec D-plan 一致）。

本迁移:
  1. `ALTER TABLE items ADD COLUMN inspection_required INTEGER NOT NULL DEFAULT 0`；
  2. 建 `idx_items_inspection_required`；
  3. 幂等：列/索引已存在则跳过。
"""
import sqlite3
from pathlib import Path

TABLE = 'items'
COLUMN = 'inspection_required'
INDEX = 'idx_items_inspection_required'


def _columns(conn: sqlite3.Connection):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE).fetchall()}


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone() is not None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v344a] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        cols = _columns(conn)
        if not cols:
            print('[v344a] 缺少 items 表，跳过')
            return False
        if COLUMN in cols:
            print('  SKIP column %s.%s' % (TABLE, COLUMN))
        else:
            conn.execute(
                'ALTER TABLE %s ADD COLUMN %s INTEGER NOT NULL DEFAULT 0'
                % (TABLE, COLUMN))
            print('  + ADD COLUMN %s.%s' % (TABLE, COLUMN))
        if _index_exists(conn, INDEX):
            print('  SKIP index %s' % INDEX)
        else:
            conn.execute(
                'CREATE INDEX %s ON %s(%s)' % (INDEX, TABLE, COLUMN))
            print('  + CREATE INDEX %s' % INDEX)
        conn.commit()
        print('[v344a] 完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[v344a] 失败: %s' % error)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        cols = _columns(conn)
        return COLUMN in cols and _index_exists(conn, INDEX)
    finally:
        conn.close()
