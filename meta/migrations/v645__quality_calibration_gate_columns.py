# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移追加设备校准门禁字段物理列（DDL 扩列，幂等）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移追加的列/索引（生产不执行 down migration）。
"""v645 — 检验计划/检验单设备校准快照字段扩列（P2-4b / T-Q7b）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.2 P2-4b
范围（additive DDL，与 meta/schemas/generated_schema.sql 同口径）:
  1. `inspection_plans` 追加 `instrument_id INTEGER`（可空，检验用测量/试验设备；
     不改变既有 `equipment_id`=被检/校准对象设备语义）+ 索引 `ix_inspection_plans_instrument`；
  2. `inspections` 追加 `instrument_id INTEGER`、`equipment_id INTEGER`（可空，
     只读快照列：建检时解析一次写入，门禁与追溯只读快照，不回读计划）。

幂等：按列/索引探测，已存在即跳过。
回滚：仅测试/开发库 ALTER TABLE ... DROP COLUMN（生产不执行 down migration）。
PG：migrate_pg 走 run_pg_migration_conn，ALTER TABLE ADD COLUMN 幂等。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from meta.migrations._migration_schema import has_table, index_names, table_columns

#: 表 → ((列定义 SQL, 列名), ...)
EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'inspection_plans': (
        ('instrument_id INTEGER', 'instrument_id'),
    ),
    'inspections': (
        ('instrument_id INTEGER', 'instrument_id'),
        ('equipment_id INTEGER', 'equipment_id'),
    ),
}

#: 新增/补建索引（表, 索引名, 列清单）
EXTEND_INDEXES: Tuple[Tuple[str, str, str], ...] = (
    ('inspection_plans', 'ix_inspection_plans_instrument', 'instrument_id'),
)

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


def _has_index(conn, table: str, index_name: str) -> bool:
    try:
        return index_name in set(index_names(conn, table))
    except Exception:  # noqa: BLE001 - PG 分支由迁移 shim 处理
        return False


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
    for table, index_name, column in EXTEND_INDEXES:
        if not has_table(conn, table) or _has_index(conn, table, index_name):
            continue
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s(%s)'
                     % (index_name, table, column))
        print('  + CREATE INDEX %s ON %s(%s)' % (index_name, table, column))
    return added


def migrate_conn(conn) -> bool:
    _extend_columns(conn)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v645] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v645] 开始: 检验计划/检验单设备校准快照字段扩列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v645] 迁移提交完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[v645] 失败: %s' % error)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v645 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        problems: List[str] = []
        for table, columns in EXTEND_COLUMNS.items():
            if not has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name not in existing:
                    problems.append('缺列: %s.%s' % (table, name))
        for index_table, index_name, _column in EXTEND_INDEXES:
            if not _has_index(conn, index_table, index_name):
                problems.append('缺索引: %s' % index_name)
        if problems:
            print('[v645 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v645 verify] PASS')
        return True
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


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for _table, index_name, _column in EXTEND_INDEXES:
            if _has_index(conn, index_name):
                conn.execute('DROP INDEX IF EXISTS %s' % index_name)
                print('  - [DROP] INDEX %s' % index_name)
        for table, columns in EXTEND_COLUMNS.items():
            _drop_columns(conn, table, columns)
        conn.commit()
        print('[v645 rollback] 已回滚（删除校准快照扩列与索引）')
        return True
    except Exception as error:
        conn.rollback()
        print('[v645 rollback] 失败: %s' % error)
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


downgrade = rollback
