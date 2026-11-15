# -*- coding: utf-8 -*-
"""销售合同续签链（Wave B）。

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md §7 OQ-5

范围:
  1. sales_contracts 增列 previous_contract_id（INTEGER，可空，自引用）；
  2. 索引 idx_sales_contract_previous。

幂等: 列 / 索引先查后用；重复执行打印 [SKIP]。
回滚: SQLite 不支持 DROP COLUMN，列保留；索引删除。
"""
import sqlite3
import sys
from pathlib import Path

CONTRACT_TABLE = 'sales_contracts'

COLUMN = 'previous_contract_id'
COLUMN_TYPE = 'INTEGER'
INDEX = 'idx_sales_contract_previous'
INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS idx_sales_contract_previous '
    'ON sales_contracts(previous_contract_id)')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone() is not None


def _do_column(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, CONTRACT_TABLE):
        print(f'  - [SKIP] 表 {CONTRACT_TABLE} 不存在')
        return
    if COLUMN in _columns(conn, CONTRACT_TABLE):
        print(f'  - [SKIP] 列 {CONTRACT_TABLE}.{COLUMN} 已存在')
        return
    conn.execute(f'ALTER TABLE {CONTRACT_TABLE} ADD COLUMN {COLUMN} {COLUMN_TYPE}')
    print(f'  - [ADD] 列 {CONTRACT_TABLE}.{COLUMN} {COLUMN_TYPE}')


def _do_index(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, CONTRACT_TABLE):
        return
    if _index_exists(conn, INDEX):
        print(f'  - [SKIP] 索引 {INDEX} 已存在')
        return
    conn.execute(INDEX_SQL)
    print(f'  - [ADD] 索引 {INDEX}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v282] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v282] 开始: 销售合同续签链')
        _do_column(conn)
        _do_index(conn)
        conn.commit()
        print('[v282] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v282] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v282 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if COLUMN not in _columns(conn, CONTRACT_TABLE):
            print(f'[v282 verify] FAIL: 缺列 {CONTRACT_TABLE}.{COLUMN}')
            ok = False
        if not _index_exists(conn, INDEX):
            print(f'[v282 verify] FAIL: 缺索引 {INDEX}')
            ok = False
        if ok:
            print('[v282 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        conn.execute(f'DROP INDEX IF EXISTS {INDEX}')
        conn.commit()
        print(f'[v282] 回滚完成（列 {COLUMN} 保留）')
        return True
    finally:
        conn.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v282__sales_contract_previous_contract.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)