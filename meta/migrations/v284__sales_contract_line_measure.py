# -*- coding: utf-8 -*-
"""销售合同行增额度口径（Wave C）。

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md
      §3.1 C-R10 / §3.2 字段表 / §7 G-11、G-12

范围: sales_contract_lines 增列
  · measure          VARCHAR(20) NOT NULL DEFAULT 'quantity'
      合同行唯一上限口径：quantity = 按承诺数量（校验 contract_qty）；
      value = 按合同金额（校验 contract_amount）。禁止同一行双上限。
  · contract_amount  REAL DEFAULT 0
      价值合同行的金额上限（不含税，合同币种）；measure='quantity' 时留空/0。

派生项 released_amount / remaining_amount 不落列，由
v_doc_flow_consumed_amount 聚合推导（spec §3.2）。

幂等: 列先 PRAGMA 检查再加；重复执行打印 [SKIP]。
回滚: SQLite 不支持 DROP COLUMN，列保留（仅不再被使用）。
"""
import sqlite3
import sys
from pathlib import Path

LINE_TABLE = 'sales_contract_lines'

COLUMNS = (
    ('measure', "VARCHAR(20) NOT NULL DEFAULT 'quantity'"),
    ('contract_amount', 'REAL DEFAULT 0'),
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
    for name, ddl in COLUMNS:
        if name in existing:
            print(f'  - [SKIP] 列 {LINE_TABLE}.{name} 已存在')
            continue
        conn.execute(f'ALTER TABLE {LINE_TABLE} ADD COLUMN {name} {ddl}')
        print(f'  - [ADD] 列 {LINE_TABLE}.{name} {ddl}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v284] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v284] 开始: 销售合同行额度口径')
        _do_columns(conn)
        conn.commit()
        print('[v284] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v284] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v284 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        existing = _columns(conn, LINE_TABLE)
        if not existing:
            print(f'[v284 verify] FAIL: 表 {LINE_TABLE} 不存在')
            return False
        ok = True
        for name, _ddl in COLUMNS:
            if name not in existing:
                print(f'[v284 verify] FAIL: 缺列 {LINE_TABLE}.{name}')
                ok = False
        if ok:
            print('[v284 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v284] SQLite 不支持 DROP COLUMN，列保留')
    return True


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v284__sales_contract_line_measure.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
