# -*- coding: utf-8 -*-
"""销售合同期次计划表（Wave B）。

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md
      §3.3（期次字段）/ §9 Wave B（期次计划可下发）

范围:
  1. 新建 sales_contract_schedules（合同行期次：区间 + 期次量或期次比例）。
  2. 建 2 个索引（行 + 期次开始日唯一 / 行）。

口径:
  DDL 与 meta/schemas/generated_schema.sql 逐字一致（`python -m
  meta.tools.sync_schema --generate` 产出），避免 pre-commit schema-drift 报漂移。
  期次只做承诺节奏，不复制释放事实（释放量仍由 doc_flow 边聚合）。

回滚:
  删 2 索引 + 删表（期次是派生计划，无外部依赖）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v283__sales_contract_schedule'

SCHEDULE_TABLE = 'sales_contract_schedules'

SCHEDULE_DDL = """
CREATE TABLE IF NOT EXISTS sales_contract_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_line_id INTEGER NOT NULL,
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    planned_qty REAL,
    ratio_percent REAL,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (contract_line_id) REFERENCES sales_contract_lines(id)
)
"""

INDEXES = (
    ('uq_sales_contract_schedule_period',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_contract_schedule_period '
     'ON sales_contract_schedules(contract_line_id, period_from)'),
    ('idx_sales_contract_schedule_line',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_schedule_line '
     'ON sales_contract_schedules(contract_line_id)'),
)


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=10)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v283] DB 不存在: %s' % db_path)
        return False
    conn = _connect(db_path)
    try:
        print('[v283] 开始: 销售合同期次计划')
        if _table_exists(conn, SCHEDULE_TABLE):
            print('[v283] SKIP: %s 已存在' % SCHEDULE_TABLE)
        else:
            conn.execute(SCHEDULE_DDL)
            print('[v283] CREATE: %s' % SCHEDULE_TABLE)
        for name, ddl in INDEXES:
            conn.execute(ddl)
            print('[v283] CREATE INDEX: %s' % name)
        conn.commit()
        print('[v283] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v283] 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v283 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        problems = []
        if not _table_exists(conn, SCHEDULE_TABLE):
            problems.append('缺少表 %s' % SCHEDULE_TABLE)
        else:
            existing = _columns(conn, SCHEDULE_TABLE)
            for column in ('contract_line_id', 'period_from', 'period_to',
                           'planned_qty', 'ratio_percent',
                           'created_at', 'updated_at'):
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (SCHEDULE_TABLE, column))
        index_names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        for name, _ddl in INDEXES:
            if name not in index_names:
                problems.append('缺少索引 %s' % name)
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v283 verify] FAIL: %s' % problem)
        return False
    print('[v283 verify] OK')
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        for name, _ddl in INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        conn.execute('DROP TABLE IF EXISTS %s' % SCHEDULE_TABLE)
        conn.commit()
        print('[v283] 回滚完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta/architecture.db')
    migrate(target)
    verify(target)
