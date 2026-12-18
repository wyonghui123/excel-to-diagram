# -*- coding: utf-8 -*-
"""v608 — 审批策略 condition_mode 列（spec-rule-model §13.1 / M7c）。

口径:
  - ``approval_policies.condition_mode``：VARCHAR(16) NOT NULL DEFAULT 'all'；
  - 封闭值 ``all | any_group``；历史行默认 all，行为不变；
  - 幂等: 列已存在跳过；rollback 重建表移除列并恢复索引。
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import List

TABLE = 'approval_policies'
COLUMN_NAME = 'condition_mode'
COLUMN_DDL = "VARCHAR(16) NOT NULL DEFAULT 'all'"


def requires_tables() -> list:
    return [TABLE]


def prerequisites() -> list:
    return ['v178__approval_rule_model']


def _columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table.replace('"', '""')).fetchall()]


def migrate(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v608] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        cols = _columns(conn, TABLE)
        if not cols:
            print('[v608] 前置表不存在: %s' % TABLE)
            return False
        if COLUMN_NAME not in cols:
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
                TABLE, COLUMN_NAME, COLUMN_DDL))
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
        return COLUMN_NAME in _columns(conn, TABLE)
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        cols = _columns(conn, TABLE)
        if COLUMN_NAME not in cols:
            return True
        table_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE,)).fetchone()[0]
        temp = TABLE + '__v608_rollback'
        # 去掉列定义后重建临时表，再回拷其余列
        new_sql = re.sub(
            r',\s*condition_mode\s+VARCHAR\(16\)\s+NOT NULL\s+DEFAULT\s+\'all\'',
            '', table_sql, flags=re.IGNORECASE)
        if 'condition_mode' in new_sql.lower():
            new_sql = re.sub(
                r'\s*condition_mode\s+VARCHAR\(16\)[^,\n]*',
                '', new_sql, flags=re.IGNORECASE)
        new_sql = re.sub(
            r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"?approval_policies"?',
            'CREATE TABLE "%s"' % temp, new_sql, count=1, flags=re.IGNORECASE)
        keep = [col for col in cols if col != COLUMN_NAME]
        conn.execute('DROP TABLE IF EXISTS "%s"' % temp)
        conn.execute(new_sql)
        quoted = ', '.join('"%s"' % col for col in keep)
        conn.execute('INSERT INTO "%s" (%s) SELECT %s FROM "%s"'
                     % (temp, quoted, quoted, TABLE))
        conn.execute('DROP TABLE "%s"' % TABLE)
        conn.execute('ALTER TABLE "%s" RENAME TO "%s"' % (temp, TABLE))
        for sql in (
                'CREATE UNIQUE INDEX IF NOT EXISTS uidx_approval_policy_code '
                'ON approval_policies(tenant_id, code)',
                'CREATE INDEX IF NOT EXISTS idx_approval_policy_scope '
                'ON approval_policies(scope_bo, trigger_action, status)',
                'CREATE INDEX IF NOT EXISTS idx_approval_policy_effective '
                'ON approval_policies(effective_from, effective_to)'):
            # 旧库可能没有 tenant_id：忽略索引失败
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass
        conn.commit()
    finally:
        conn.close()
    return True


def downgrade(db_path: Path) -> bool:
    return rollback(db_path)
