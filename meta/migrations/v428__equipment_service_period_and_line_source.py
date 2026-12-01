# -*- coding: utf-8 -*-
"""[v428 2026-12-02] 设备服务期 + 报价行来源设备（商品域）

依据:
  docs/specs/spec-cpq-reference-2026-12-01.md §17.4 T3 / T7

范围:
  equipment:
    service_start / service_end   服务期起止（ABO / 订阅原语，不建暂停区间表）
  sales_quotation_lines:
    source_equipment_id           续约 / 变更类报价行的来源设备（可空，引用 equipment）

幂等:
  PRAGMA table_info 判断列是否存在；缺列才 ADD COLUMN，索引 IF NOT EXISTS。

回滚:
  DROP INDEX + DROP COLUMN（SQLite >= 3.35）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v428__equipment_service_period_and_line_source'

INDEX_NAME = 'idx_sales_quotation_line_source_equipment'

COLUMNS = {
    'equipment': [
        ('service_start', 'DATE'),
        ('service_end', 'DATE'),
    ],
    'sales_quotation_lines': [
        ('source_equipment_id', 'INTEGER'),
    ],
}


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()}


def _do_columns(conn):
    for table, columns in COLUMNS.items():
        if not _table_exists(conn, table):
            raise RuntimeError('缺少表 %s' % table)
        existing = _columns(conn, table)
        for column, ddl in columns:
            if column in existing:
                print('[v428] SKIP: %s.%s 已存在' % (table, column))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
            print('[v428] CREATE: %s.%s' % (table, column))
    conn.execute(
        'CREATE INDEX IF NOT EXISTS %s ON sales_quotation_lines (source_equipment_id)'
        % INDEX_NAME)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v428] 开始: 设备服务期 + 报价行来源设备')
    conn = _connect(db_path)
    try:
        _do_columns(conn)
        conn.commit()
        print('[v428] 完成: 设备服务期 + 报价行来源设备')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        problems = []
        for table, columns in COLUMNS.items():
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
                continue
            existing = _columns(conn, table)
            for column, _ddl in columns:
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (table, column))
        if _table_exists(conn, 'equipment'):
            row = conn.execute(
                'SELECT COUNT(1) FROM equipment '
                'WHERE service_start IS NOT NULL AND service_end IS NOT NULL '
                'AND service_end <= service_start').fetchone()
            if row and row[0]:
                problems.append('存在 %d 条 service_end <= service_start 的设备' % row[0])
        idx = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
            [INDEX_NAME]).fetchone()
        if not idx:
            problems.append('缺少索引 %s' % INDEX_NAME)
        for problem in problems:
            print('[v428 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v428 verify] OK: 服务期字段 / 来源设备字段 / 索引均通过')
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
        if sqlite3.sqlite_version_info >= (3, 35, 0):
            for table, columns in COLUMNS.items():
                if not _table_exists(conn, table):
                    continue
                existing = _columns(conn, table)
                for column, _ddl in columns:
                    if column in existing:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
        else:
            print('[v428] WARN: SQLite < 3.35 不支持 DROP COLUMN，保留新增列')
        conn.commit()
        print('[v428] 回滚完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v428__equipment_service_period_and_line_source.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)