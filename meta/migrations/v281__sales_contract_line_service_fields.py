# -*- coding: utf-8 -*-
"""销售合同行补服务字段（Wave B）。

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md §13.5

范围: sales_contract_lines 增列
  · service_start_date  DATETIME  服务开始日（服务行）
  · service_end_date    DATETIME  服务结束日（服务行）
  · billing_method      VARCHAR(30)  计费方式（服务行，与订单行同枚举）

幂等: 列先 PRAGMA 检查再加；重复执行打印 [SKIP]。
回滚: SQLite 不支持 DROP COLUMN，列保留（仅不再被使用）。
"""
import sqlite3
import sys
from pathlib import Path

LINE_TABLE = 'sales_contract_lines'

COLUMNS = (
    ('service_start_date', 'DATETIME'),
    ('service_end_date', 'DATETIME'),
    ('billing_method', 'VARCHAR(30)'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _do_columns(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, LINE_TABLE):
        print(f'  - [SKIP] 表 {LINE_TABLE} 不存在')
        return
    existing = _columns(conn, LINE_TABLE)
    for name, sql_type in COLUMNS:
        if name in existing:
            print(f'  - [SKIP] 列 {LINE_TABLE}.{name} 已存在')
            continue
        conn.execute(f'ALTER TABLE {LINE_TABLE} ADD COLUMN {name} {sql_type}')
        print(f'  - [ADD] 列 {LINE_TABLE}.{name} {sql_type}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v281] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v281] 开始: 销售合同行服务字段')
        _do_columns(conn)
        conn.commit()
        print('[v281] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v281] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v281 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        existing = _columns(conn, LINE_TABLE)
        if not existing:
            print(f'[v281 verify] FAIL: 表 {LINE_TABLE} 不存在')
            return False
        for name, _sql_type in COLUMNS:
            if name not in existing:
                print(f'[v281 verify] FAIL: 缺列 {LINE_TABLE}.{name}')
                ok = False
        if ok:
            print('[v281 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v281] SQLite 不支持 DROP COLUMN，列保留')
    return True


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v281__sales_contract_line_service_fields.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)