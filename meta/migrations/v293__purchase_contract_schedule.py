# -*- coding: utf-8 -*-
"""采购合同期次计划表（Wave B / 阶段 11）。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §3.4

范围:
  1. 建表 purchase_contract_schedules（期次承诺：区间 / 计划量或比例 /
     里程碑类型 / 状态 / 发票幂等键）；
  2. 唯一索引 uq_purchase_contract_schedule_period(contract_line_id, period_from)；
  3. 普通索引 idx_purchase_contract_schedule_line(contract_line_id)。

幂等: 表 / 索引均 CREATE IF NOT EXISTS；重复执行打印 [SKIP]。
回滚: 删索引后删表（仅本迁移创建的表）。
"""
import sqlite3
import sys
from pathlib import Path

TABLE = 'purchase_contract_schedules'

DDL = """
CREATE TABLE IF NOT EXISTS purchase_contract_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_line_id INTEGER NOT NULL,
    period_from DATETIME NOT NULL,
    period_to DATETIME,
    planned_qty REAL,
    ratio_percent REAL,
    milestone_type VARCHAR(200),
    status VARCHAR(200) NOT NULL DEFAULT 'planned',
    invoice_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME
)
"""

INDEXES = (
    ('uq_purchase_contract_schedule_period',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_contract_schedule_period '
     'ON purchase_contract_schedules(contract_line_id, period_from)'),
    ('idx_purchase_contract_schedule_line',
     'CREATE INDEX IF NOT EXISTS idx_purchase_contract_schedule_line '
     'ON purchase_contract_schedules(contract_line_id)'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone() is not None


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v293] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v293] 开始: 采购合同期次计划表')
        if _table_exists(conn, TABLE):
            print(f'  - [SKIP] 表 {TABLE} 已存在')
        else:
            conn.execute(DDL)
            print(f'  - [CREATE] 表 {TABLE}')
        for name, ddl in INDEXES:
            if _index_exists(conn, name):
                print(f'  - [SKIP] 索引 {name} 已存在')
                continue
            conn.execute(ddl)
            print(f'  - [CREATE] 索引 {name}')
        conn.commit()
        print('[v293] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v293] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v293 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if not _table_exists(conn, TABLE):
            print(f'[v293 verify] FAIL: 缺表 {TABLE}')
            return False
        required = {'contract_line_id', 'period_from', 'period_to', 'planned_qty',
                    'ratio_percent', 'milestone_type', 'status', 'invoice_id'}
        columns = {row[1] for row in
                   conn.execute(f'PRAGMA table_info({TABLE})').fetchall()}
        missing = required - columns
        if missing:
            print(f'[v293 verify] FAIL: 缺列 {sorted(missing)}')
            ok = False
        for name, _ddl in INDEXES:
            if not _index_exists(conn, name):
                print(f'[v293 verify] FAIL: 缺索引 {name}')
                ok = False
        if ok:
            print('[v293 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删索引 + 删表。"""
    if not db_path.exists():
        print(f'[v293] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for name, _ddl in INDEXES:
            if _index_exists(conn, name):
                conn.execute(f'DROP INDEX {name}')
        if _table_exists(conn, TABLE):
            conn.execute(f'DROP TABLE {TABLE}')
        conn.commit()
        print(f'[v293] 回滚完成（删除 {TABLE}）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v293] 回滚失败: {e}')
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v293__purchase_contract_schedule.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
