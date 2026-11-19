# -*- coding: utf-8 -*-
"""采购合同价格阶梯接线（Wave B）。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §1.2

范围:
  1. purchase_contract_lines 增列 rate_table_id（价格阶梯表引用，可空）；
  2. 建索引 idx_purchase_contract_line_rate_table。

口径:
  · 阶梯数据复用 rate_tables / rate_records（qty_from / qty_to / rate），
    本迁移不新建任何阶梯表；
  · 列可空：为空时合同行行为与 Wave A 完全一致；
  · 档位合法性由 C-PC-18 在行写入时校验，迁移不做数据清洗。

幂等: 列 / 索引均先查后用；重复执行打印 [SKIP]。
回滚: 删索引；列保留（向后兼容）。
"""
import sqlite3
import sys
from pathlib import Path

LINE_TABLE = 'purchase_contract_lines'
COLUMN = 'rate_table_id'
COLUMN_TYPE = 'INTEGER'
INDEX_NAME = 'idx_purchase_contract_line_rate_table'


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
    if not _table_exists(conn, LINE_TABLE):
        print(f'  - [SKIP] 表 {LINE_TABLE} 不存在')
        return
    if COLUMN in _columns(conn, LINE_TABLE):
        print(f'  - [SKIP] 列 {LINE_TABLE}.{COLUMN} 已存在')
        return
    conn.execute(f'ALTER TABLE {LINE_TABLE} ADD COLUMN {COLUMN} {COLUMN_TYPE}')
    print(f'  - [ADD] 列 {LINE_TABLE}.{COLUMN} {COLUMN_TYPE}')


def _do_index(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, LINE_TABLE):
        print(f'  - [SKIP] 表 {LINE_TABLE} 不存在，跳过索引')
        return
    if _index_exists(conn, INDEX_NAME):
        print(f'  - [SKIP] 索引 {INDEX_NAME} 已存在')
        return
    conn.execute(
        f'CREATE INDEX {INDEX_NAME} ON {LINE_TABLE}({COLUMN})')
    print(f'  - [CREATE] 索引 {INDEX_NAME}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v291] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v291] 开始: 采购合同价格阶梯列')
        _do_column(conn)
        _do_index(conn)
        conn.commit()
        print('[v291] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v291] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v291 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if COLUMN not in _columns(conn, LINE_TABLE):
            print(f'[v291 verify] FAIL: 缺列 {LINE_TABLE}.{COLUMN}')
            ok = False
        if not _index_exists(conn, INDEX_NAME):
            print(f'[v291 verify] FAIL: 缺索引 {INDEX_NAME}')
            ok = False
        if ok:
            print('[v291 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删索引；列保留（向后兼容）。"""
    if not db_path.exists():
        print(f'[v291] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _index_exists(conn, INDEX_NAME):
            conn.execute(f'DROP INDEX {INDEX_NAME}')
        conn.commit()
        print(f'[v291] 回滚完成（列 {COLUMN} 保留）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v291] 回滚失败: {e}')
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v291__purchase_contract_price_break.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
