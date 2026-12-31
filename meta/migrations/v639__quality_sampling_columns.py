# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移追加质量抽样字段物理列（DDL 扩列，幂等）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移追加的列（生产不执行 down migration）。
"""v639 — 检验计划头/行抽样字段扩列（P2-1 / T-Q8 P2-A）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.3 P2-A
范围（additive DDL，与 meta/schemas/generated_schema.sql 同口径）:
  1. inspection_plans 追加：sampling_method VARCHAR(20)、sample_size INTEGER、
     sample_qty_per_unit REAL、sampling_percentage REAL（可空，空 = 继承控制参数）；
  2. inspection_plan_lines 追加同名 4 列（可空，空 = 继承计划头/参数）。

幂等：按列探测，已存在即跳过。
回滚：仅测试/开发库 ALTER TABLE ... DROP COLUMN（生产不执行 down migration）。
PG：migrate_pg 走 run_pg_migration_conn，ALTER TABLE ADD COLUMN 幂等。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from meta.migrations._migration_schema import has_table, table_columns

_SAMPLING_METHOD_DDL = (
    "sampling_method VARCHAR(20) "
    "CHECK (sampling_method IN ('full', 'fixed', 'percentage', 'aql'))")

#: 表 → ((列定义 SQL, 列名), ...)
EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'inspection_plans': (
        (_SAMPLING_METHOD_DDL, 'sampling_method'),
        ('sample_size INTEGER', 'sample_size'),
        ('sample_qty_per_unit REAL', 'sample_qty_per_unit'),
        ('sampling_percentage REAL', 'sampling_percentage'),
    ),
    'inspection_plan_lines': (
        (_SAMPLING_METHOD_DDL, 'sampling_method'),
        ('sample_size INTEGER', 'sample_size'),
        ('sample_qty_per_unit REAL', 'sample_qty_per_unit'),
        ('sampling_percentage REAL', 'sampling_percentage'),
    ),
}

_REQUIRED_TABLES = tuple(EXTEND_COLUMNS.keys())


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


def _columns(conn, table: str) -> set:
    try:
        return set(table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _extend_columns(conn) -> List[str]:
    added: List[str] = []
    for table, columns in EXTEND_COLUMNS.items():
        if not has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for ddl, name in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, ddl))
            print('  + ALTER TABLE %s ADD COLUMN %s' % (table, name))
            added.append('%s.%s' % (table, name))
    return added


def migrate_conn(conn) -> bool:
    _extend_columns(conn)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v639] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v639] 开始: 检验计划头/行抽样字段扩列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v639] 迁移提交完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[v639] 失败: %s' % error)
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    problems: List[str] = []
    for table, columns in EXTEND_COLUMNS.items():
        if not has_table(conn, table):
            problems.append('缺表: %s' % table)
            continue
        existing = _columns(conn, table)
        for _ddl, name in columns:
            if name not in existing:
                problems.append('缺列: %s.%s' % (table, name))
    if problems:
        print('[v639 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v639 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v639 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def _drop_columns(conn, table: str, columns: Sequence[Tuple[str, str]]) -> None:
    if not has_table(conn, table):
        return
    existing = _columns(conn, table)
    for _ddl, name in columns:
        if name not in existing:
            continue
        try:
            conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
            print('  - [DROP] %s.%s' % (table, name))
        except sqlite3.OperationalError as exc:
            print('  ! 无法删除 %s.%s（%s），保留' % (table, name, exc))


def rollback_conn(conn) -> bool:
    for table, columns in EXTEND_COLUMNS.items():
        _drop_columns(conn, table, columns)
    print('[v639 rollback] 已回滚（删除抽样扩列）')
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v639 rollback] 失败: %s' % error)
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


downgrade = rollback
