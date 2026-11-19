# -*- coding: utf-8 -*-
"""[v287 2026-11-16] 采购合同接线：两个 nullable 外键列

依据:
  docs/specs/spec-purchase-contract-object-model-2026-11-16.md §3.4

范围:
  purchase_orders.contract_id            → purchase_contracts.id（可空）
  purchase_order_lines.contract_line_id  → purchase_contract_lines.id（可空）
  两列各建一个索引（合同 360 / 释放量聚合反查）。

口径:
  ① 存量库用 SQLite ALTER TABLE ADD COLUMN 追加列，不能带 REFERENCES 子句；
     外键约束由 generated_schema.sql（新建库，来自 schema yaml relations）承担，
     存量库一致性由守卫与服务层保证。
  ② 列可空：既有订单数据零影响（无合同订单行为完全不变）。
  ③ 幂等：PRAGMA table_info 探测后才加列 / 建索引。

回滚:
  仅删索引；列保留为 stub（meta/migrations/README.md：禁止 migration 内 DROP COLUMN，
  采用 Expand-Contract 模式）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v287__purchase_contract_links'

#: (table, column, ddl_type)
COLUMNS = (
    ('purchase_orders', 'contract_id', 'INTEGER'),
    ('purchase_order_lines', 'contract_line_id', 'INTEGER'),
)

#: (table, index, column)
INDEXES = (
    ('purchase_orders', 'idx_purchase_order_contract', 'contract_id'),
    ('purchase_order_lines', 'idx_purchase_order_line_contract', 'contract_line_id'),
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _index_exists(conn, index):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        [index]).fetchone()
    return row is not None


def _do_columns(conn):
    added = 0
    for table, column, ddl_type in COLUMNS:
        if not _table_exists(conn, table):
            print('[v287] SKIP: 表 %s 不存在（未加列 %s）' % (table, column))
            continue
        if column in _columns(conn, table):
            print('[v287] SKIP: %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl_type))
        print('[v287] ADD COLUMN: %s.%s %s' % (table, column, ddl_type))
        added += 1
    return added


def _do_indexes(conn):
    created = 0
    for table, index, column in INDEXES:
        if not _table_exists(conn, table):
            print('[v287] SKIP: 表 %s 不存在（未建索引 %s）' % (table, index))
            continue
        if _index_exists(conn, index):
            print('[v287] SKIP: 索引 %s 已存在' % index)
            continue
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s(%s)'
                     % (index, table, column))
        print('[v287] CREATE INDEX: %s(%s)' % (index, column))
        created += 1
    return created


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v287] 开始: 采购合同外键列 + 索引')
    conn = _connect(db_path)
    try:
        _do_columns(conn)
        _do_indexes(conn)
        conn.commit()
        print('[v287] 完成: 采购合同外键列 + 索引')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        for table, column, _ddl_type in COLUMNS:
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
                continue
            if column not in _columns(conn, table):
                problems.append('缺少列 %s.%s' % (table, column))
        for _table, index, _column in INDEXES:
            if not _index_exists(conn, index):
                problems.append('缺少索引 %s' % index)
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v287] FAIL: %s' % problem)
        return False
    print('[v287] PASS: %d 列 + %d 索引齐备' % (len(COLUMNS), len(INDEXES)))
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v287] 开始回滚: 删除合同接线索引（列保留为 stub）')
    conn = _connect(db_path)
    try:
        for _table, index, _column in INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % index)
            print('[v287] DROP INDEX: %s' % index)
        conn.commit()
        print('[v287] 注: contract_id / contract_line_id 列保留（禁止 DROP COLUMN）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)
