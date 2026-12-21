# -*- coding: utf-8 -*-
"""v621：work_order_operations 工艺定义快照字段（PE-M3）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M3
仅幂等加列；不重建表、不新增索引/FK；回滚保留列。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    table_columns,
)

MIGRATION_NAME = 'v656__work_order_operation_snapshot'
MARKER = 'migration:v621'

COLUMNS = (
    ('work_definition_revision', 'INTEGER'),
    ('min_queue_minutes', 'REAL'),
    ('max_queue_minutes', 'REAL'),
)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    if not has_table(conn, 'work_order_operations'):
        print('  - [SKIP] 缺表 work_order_operations')
        return True
    existing = set(table_columns(conn, 'work_order_operations'))
    for name, ddl_type in COLUMNS:
        if name in existing:
            print('  - [SKIP] work_order_operations.%s 已存在' % name)
            continue
        conn.execute(
            'ALTER TABLE work_order_operations ADD COLUMN %s %s'
            % (name, ddl_type))
        print('  - [ADD] work_order_operations.%s' % name)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v621] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v621] 开始: 工单工序工艺快照字段')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v621] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if not has_table(conn, 'work_order_operations'):
        problems.append('缺表 work_order_operations')
    else:
        cols = set(table_columns(conn, 'work_order_operations'))
        for name, _ddl in COLUMNS:
            if name not in cols:
                problems.append('work_order_operations 缺列 %s' % name)
    if problems:
        print('[v621 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v621 verify] OK: work_order_operations 快照字段')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn: sqlite3.Connection) -> bool:
    print('  - [KEEP] work_order_operations 新增列保留（避免丢业务数据）')
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v621 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v621] 开始回滚: 工单工序工艺快照字段')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v621 rollback] 完成')
        return True
    except Exception:
        if conn is not None and close_after:
            conn.rollback()
        raise
    finally:
        if close_after and conn is not None:
            conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
