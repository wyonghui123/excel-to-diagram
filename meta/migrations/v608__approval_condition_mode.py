# -*- coding: utf-8 -*-
"""v608 — 审批策略 condition_mode 列（spec-rule-model §13.1 / M7c）。

口径:
  - ``approval_policies.condition_mode``：VARCHAR(16) NOT NULL DEFAULT 'all'；
  - 封闭值 ``all | any_group``；历史行默认 all，行为不变；
  - 幂等: 列已存在跳过；rollback 重建表移除列并恢复索引。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import (
    table_columns as _ms_table_columns,
)

TABLE = 'approval_policies'
COLUMN_NAME = 'condition_mode'
COLUMN_DDL = "VARCHAR(16) NOT NULL DEFAULT 'all'"


def requires_tables() -> list:
    return [TABLE]


def prerequisites() -> list:
    return ['v178__approval_rule_model']


def _columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return list(_ms_table_columns(conn, table))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    cols = _columns(conn, TABLE)
    if not cols:
        print('[v608] 前置表不存在: %s' % TABLE)
        return False
    if COLUMN_NAME not in cols:
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
            TABLE, COLUMN_NAME, COLUMN_DDL))
    return True


def migrate(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v608] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        ok = migrate_conn(conn)
        if ok:
            conn.commit()
        return ok
    finally:
        conn.close()


def verify_conn(conn: sqlite3.Connection) -> bool:
    return COLUMN_NAME in _columns(conn, TABLE)


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn: sqlite3.Connection) -> bool:
    cols = _columns(conn, TABLE)
    if COLUMN_NAME not in cols:
        return True
    conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, COLUMN_NAME))
    cols = _columns(conn, TABLE)
    for sql in (
            'CREATE UNIQUE INDEX IF NOT EXISTS uidx_approval_policy_code '
            'ON approval_policies(tenant_id, code)',
            'CREATE INDEX IF NOT EXISTS idx_approval_policy_scope '
            'ON approval_policies(scope_bo, trigger_action, status)',
            'CREATE INDEX IF NOT EXISTS idx_approval_policy_effective '
            'ON approval_policies(effective_from, effective_to)'):
        # 旧库可能没有 tenant_id：忽略索引失败
        if 'tenant_id' in sql and 'tenant_id' not in cols:
            continue
        try:
            conn.execute(sql)
        except Exception:  # noqa: BLE001 - 旧库缺列/方言差异均忽略
            pass
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        ok = rollback_conn(conn)
        if ok:
            conn.commit()
        return ok
    finally:
        conn.close()


def downgrade(db_path: Path) -> bool:
    return rollback(db_path)
