# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v622：inspection_plan_lines 工艺/工序适用范围字段（PE-M4）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M4
仅幂等加列/建索引；不重建表、不新增物理 FK；回滚只删索引，保留列。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    table_columns,
    index_names,
)

MIGRATION_NAME = 'v657__inspection_plan_line_operation_binding'
MARKER = 'migration:v622'

COLUMNS = (
    ('work_definition_id', 'INTEGER'),
    ('operation_id', 'INTEGER'),
)

INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_inspection_plan_line_definition_op '
    'ON inspection_plan_lines(work_definition_id, operation_id)',
)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    if not has_table(conn, 'inspection_plan_lines'):
        print('  - [SKIP] 缺表 inspection_plan_lines')
        return True
    existing = set(table_columns(conn, 'inspection_plan_lines'))
    for name, ddl_type in COLUMNS:
        if name in existing:
            print('  - [SKIP] inspection_plan_lines.%s 已存在' % name)
            continue
        conn.execute(
            'ALTER TABLE inspection_plan_lines ADD COLUMN %s %s'
            % (name, ddl_type))
        print('  - [ADD] inspection_plan_lines.%s' % name)
    for statement in INDEXES:
        conn.execute(statement)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v622] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v622] 开始: 检验计划行适用范围字段')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v622] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if not has_table(conn, 'inspection_plan_lines'):
        problems.append('缺表 inspection_plan_lines')
    else:
        cols = set(table_columns(conn, 'inspection_plan_lines'))
        for name, _ddl in COLUMNS:
            if name not in cols:
                problems.append('inspection_plan_lines 缺列 %s' % name)
        indexes = set(index_names(conn, 'inspection_plan_lines'))
        if 'idx_inspection_plan_line_definition_op' not in indexes:
            problems.append('缺索引 idx_inspection_plan_line_definition_op')
    if problems:
        print('[v622 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v622 verify] OK: inspection_plan_lines 适用范围字段')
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
    try:
        conn.execute(
            'DROP INDEX IF EXISTS idx_inspection_plan_line_definition_op')
    except Exception:  # noqa: BLE001
        pass
    print('  - [KEEP] inspection_plan_lines 新增列保留（避免丢业务数据）')
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v622 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v622] 开始回滚: 检验计划行适用范围字段')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v622 rollback] 完成')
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
