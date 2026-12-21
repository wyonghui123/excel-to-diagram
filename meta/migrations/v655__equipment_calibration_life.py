# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v620：equipment 校准与寿命主数据字段（PE-M2）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M2
仅幂等加列/建索引；不重建表、不新增物理 FK；回滚只删索引，保留业务列。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    table_columns,
    index_names,
)

MIGRATION_NAME = 'v655__equipment_calibration_life'
MARKER = 'migration:v620'

COLUMNS = (
    ('calibration_due_at', 'DATETIME'),
    ('calibration_status',
     "VARCHAR(20) CHECK (calibration_status IN ('not_required', 'valid', 'due_soon', 'overdue'))"),
    ('life_limit', 'INTEGER'),
    ('life_uom_id', 'INTEGER'),
    ('life_warn_pct', 'REAL DEFAULT 80'),
    ('life_used', 'INTEGER DEFAULT 0'),
)

INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_equipment_calibration_due '
    'ON equipment(calibration_due_at)',
)


CALIBRATION_STATUS_ENUM = 'equipment_calibration_status'
CALIBRATION_STATUS_VALUES = (
    ('not_required', '免校准', 'Not Required'),
    ('valid', '有效', 'Valid'),
    ('due_soon', '即将到期', 'Due Soon'),
    ('overdue', '已过期', 'Overdue'),
)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    from meta.migrations._seed_helper import ensure_enum_types
    ensure_enum_types(conn, [(
        CALIBRATION_STATUS_ENUM, '设备校准状态', CALIBRATION_STATUS_VALUES)])
    if not has_table(conn, 'equipment'):
        print('  - [SKIP] 缺表 equipment')
        return True
    existing = set(table_columns(conn, 'equipment'))
    for name, ddl_type in COLUMNS:
        if name in existing:
            print('  - [SKIP] equipment.%s 已存在' % name)
            continue
        conn.execute('ALTER TABLE equipment ADD COLUMN %s %s' % (name, ddl_type))
        print('  - [ADD] equipment.%s' % name)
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
        print('[v620] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v620] 开始: 设备校准与寿命字段')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v620] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if not has_table(conn, 'equipment'):
        problems.append('缺表 equipment')
    else:
        cols = set(table_columns(conn, 'equipment'))
        for name, _ddl in COLUMNS:
            if name not in cols:
                problems.append('equipment 缺列 %s' % name)
        indexes = set(index_names(conn, 'equipment'))
        if 'idx_equipment_calibration_due' not in indexes:
            problems.append('缺索引 idx_equipment_calibration_due')
    if problems:
        print('[v620 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v620 verify] OK: equipment 校准/寿命字段')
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
        conn.execute('DROP INDEX IF EXISTS idx_equipment_calibration_due')
    except Exception:  # noqa: BLE001
        pass
    print('  - [KEEP] equipment 新增列保留（避免丢业务数据）')
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v620 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v620] 开始回滚: 设备校准与寿命字段')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v620 rollback] 完成')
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
