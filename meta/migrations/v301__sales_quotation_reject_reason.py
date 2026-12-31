# -*- coding: utf-8 -*-
"""[v301 2026-11-18] 销售报价：拒绝原因列

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §15.3:
  reject 动作声明「拒绝原因（必填）」，抬头需要落盘展示。

幂等:
  PRAGMA table_info 先查后加（新库由 generated_schema.sql 已含此列时直接跳过）。

回滚:
  SQLite 不支持 DROP COLUMN（旧版本），保留列 stub。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v301__sales_quotation_reject_reason'

TABLE = 'sales_quotations'
COLUMN = 'reject_reason'
COLUMN_DDL = 'TEXT'


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate_conn(conn) -> bool:
    """在已打开连接上加列（事务由调用方控制）。"""
    print('[v301] 开始: 销售报价拒绝原因列')
    columns = _columns(conn, TABLE)
    if not columns:
        raise RuntimeError('缺少表 %s' % TABLE)
    if COLUMN in columns:
        print('[v301] SKIP: 列 %s.%s 已存在' % (TABLE, COLUMN))
        return True
    conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                 % (TABLE, COLUMN, COLUMN_DDL))
    print('[v301] CREATE: 列 %s.%s' % (TABLE, COLUMN))
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if COLUMN not in _columns(conn, TABLE):
        print('[v301 verify] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
        return False
    print('[v301 verify] OK: %s.%s' % (TABLE, COLUMN))
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v301] 回滚：保留 %s.%s（SQLite 禁止 DROP COLUMN）' % (TABLE, COLUMN))
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    rollback_conn(None)
    return True
