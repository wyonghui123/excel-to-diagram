# -*- coding: utf-8 -*-
"""[v303 2026-11-18] 费率类型条件值上下限（对标 SAP OVB2）

背景:
  SAP 可在条件类型上设上下限（OVB2），用于保护极端折扣/异常费率；
  Fusion 侧等价能力是折扣限额 + 审批。本迁移只补数据列，裁剪逻辑在
  `meta/services/pricing_service.py`（`_clamp_condition_value`）。

内容:
  rate_types 增列:
    lower_limit REAL  条件值下限（含）；NULL = 不限
    upper_limit REAL  条件值上限（含）；NULL = 不限

幂等:
  PRAGMA table_info 先查后加，重复执行打印 [SKIP]。

回滚:
  SQLite 老版本不支持 DROP COLUMN，列保留并清空取值。
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v303__rate_type_condition_limits'

TABLE = 'rate_types'
COLUMNS = (
    ('lower_limit', 'REAL'),
    ('upper_limit', 'REAL'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return _ms_has_table(conn, table)


def _columns(conn: sqlite3.Connection) -> set:
    if not _table_exists(conn, TABLE):
        return set()
    return set(_ms_table_columns(conn, TABLE))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v303] SKIP: %s 表不存在（未加列）' % TABLE)
        return True
    existing = _columns(conn)
    for column, column_type in COLUMNS:
        if column in existing:
            print('[v303] SKIP: %s.%s 已存在' % (TABLE, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (TABLE, column, column_type))
        print('[v303] ALTER: %s 新增 %s' % (TABLE, column))
    print('[v303] 完成: 条件值上下限')
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v303] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as exc:
        conn.rollback()
        print('[v303] 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify_conn(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v303 verify] SKIP: %s 表不存在' % TABLE)
        return True
    existing = _columns(conn)
    missing = [c for c, _t in COLUMNS if c not in existing]
    if missing:
        print('[v303 verify] FAIL: 缺列 %s' % ', '.join(missing))
        return False
    print('[v303 verify] OK')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v303 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn: sqlite3.Connection) -> bool:
    if _table_exists(conn, TABLE):
        existing = _columns(conn)
        for column, _t in COLUMNS:
            if column in existing:
                conn.execute('UPDATE %s SET %s = NULL' % (TABLE, column))
    print('[v303] 回滚: 已清空上下限取值（列保留）')
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    finally:
        conn.close()
