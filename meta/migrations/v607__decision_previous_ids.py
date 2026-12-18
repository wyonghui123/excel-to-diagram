# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: ALTER TABLE 追加 previous_ids 别名列，与 generated_schema.sql 一致。
"""v607 — 决策表/命名决策 previous_ids 别名列（spec-rule-model §4 键复用约束）。

口径:
  - 旧 code/key 不得复用；重命名时新记录在 previous_ids 声明旧键别名；
  - 目录/服务/runtime 查找旧键时解析到别名目标；
  - 幂等: 列已存在则跳过。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, Tuple

TABLES: Tuple[str, ...] = ('decision_tables', 'decision_definitions')

COLUMN_NAME = 'previous_ids'
COLUMN_DDL = 'JSON'


def requires_tables() -> list:
    return ['decision_tables', 'decision_definitions']


def prerequisites() -> list:
    return ['v605__decision_table_tables', 'v606__decision_definition_tables']


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def migrate(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v607] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for table in TABLES:
            cols = _columns(conn, table)
            if not cols:
                print('[v607] 前置表不存在: %s' % table)
                return False
            if COLUMN_NAME not in cols:
                conn.execute(
                    'ALTER TABLE %s ADD COLUMN %s %s' % (
                        table, COLUMN_NAME, COLUMN_DDL))
        conn.commit()
    finally:
        conn.close()
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for table in TABLES:
            if COLUMN_NAME not in _columns(conn, table):
                return False
        return True
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    """SQLite 旧版本不支持 DROP COLUMN，按重建表回滚；仅当列存在时执行。"""
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for table in TABLES:
            cols = _columns(conn, table)
            if COLUMN_NAME not in cols:
                continue
            keep = [col for col in (
                'created_at', 'created_by', 'updated_by', 'id', 'code', 'key',
                'name', 'object_id', 'decision_type', 'hit_policy', 'status',
                'version', 'effective_from', 'effective_to', 'owner',
                'description', 'source_kind', 'source_table_code',
                'source_object_id', 'source_rule_type',
                'source_rule_key_prefix', 'tenant_id',
            ) if col in cols]
            table_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()[0]
            temp = table + '__rollback_tmp'
            # SQLite 旧版本不支持 DROP COLUMN：按原 DDL 重建临时表
            sql = table_sql.replace(
                'CREATE TABLE IF NOT EXISTS %s' % table,
                'CREATE TABLE %s' % temp).replace(
                'CREATE TABLE %s' % table, 'CREATE TABLE %s' % temp)
            conn.execute('DROP TABLE IF EXISTS %s' % temp)
            conn.execute(sql)
            conn.execute(
                'INSERT INTO %s (%s) SELECT %s FROM %s' % (
                    temp, ', '.join(keep), ', '.join(keep), table))
            conn.execute('DROP TABLE %s' % table)
            conn.execute('ALTER TABLE %s RENAME TO %s' % (temp, table))
        conn.commit()
    finally:
        conn.close()
    return True


def downgrade(db_path: Path) -> bool:
    return rollback(db_path)
