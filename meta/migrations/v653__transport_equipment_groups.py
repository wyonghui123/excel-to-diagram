# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v618：运输设备组主数据 + resources 关联列。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T6
D 类新表 + resources 加列（幂等）；回滚删表/索引，resources 列有其他数据时保留。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    index_names,
    table_columns,
    sqlite_ddl_with_autoincrement,
)

MIGRATION_NAME = 'v653__transport_equipment_groups'
MARKER = 'migration:v618'

EQUIPMENT_GROUP_DDL = """CREATE TABLE IF NOT EXISTS transport_equipment_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    transport_mode_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    max_weight REAL,
    weight_uom_id INTEGER,
    max_volume REAL,
    volume_uom_id INTEGER,
    usable_length REAL,
    usable_width REAL,
    usable_height REAL,
    length_uom_id INTEGER,
    is_temp_controlled INTEGER NOT NULL DEFAULT 0,
    temp_min REAL,
    temp_max REAL,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (transport_mode_id) REFERENCES transport_modes(id),
    FOREIGN KEY (weight_uom_id) REFERENCES uoms(id),
    FOREIGN KEY (volume_uom_id) REFERENCES uoms(id),
    FOREIGN KEY (length_uom_id) REFERENCES uoms(id)
)"""

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_te_group_code '
    'ON transport_equipment_groups(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_te_group_mode '
    'ON transport_equipment_groups(transport_mode_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_resource_equipment_group '
    'ON resources(transport_equipment_group_id)',
)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    conn.execute(sqlite_ddl_with_autoincrement(EQUIPMENT_GROUP_DDL))
    print('  - [OK] transport_equipment_groups 表就绪')
    if has_table(conn, 'resources'):
        cols = set(table_columns(conn, 'resources'))
        if 'transport_equipment_group_id' in cols:
            print('  - [SKIP] resources.transport_equipment_group_id 已存在')
        else:
            conn.execute(
                'ALTER TABLE resources ADD COLUMN '
                'transport_equipment_group_id INTEGER')
            print('  - [ADD] resources.transport_equipment_group_id')
    else:
        print('  - [SKIP] 缺表 resources')
    for statement in INDEXES:
        table_name = statement.split(' ON ')[1].split('(')[0].strip()
        if not has_table(conn, table_name):
            continue
        try:
            conn.execute(statement)
        except Exception as exc:  # noqa: BLE001
            print('  - [SKIP] 创建索引失败: %s' % exc)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v618] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v618] 开始: 运输设备组')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v618] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if not has_table(conn, 'transport_equipment_groups'):
        problems.append('缺表 transport_equipment_groups')
    if not has_table(conn, 'resources'):
        problems.append('缺表 resources')
    else:
        cols = set(table_columns(conn, 'resources'))
        if 'transport_equipment_group_id' not in cols:
            problems.append('resources 缺列 transport_equipment_group_id')
    existing_indexes = set()
    for table in ('transport_equipment_groups', 'resources'):
        if not has_table(conn, table):
            continue
        existing_indexes.update(index_names(conn, table))
    for name in ('uq_te_group_code', 'idx_te_group_mode',
                 'idx_resource_equipment_group'):
        if name not in existing_indexes:
            problems.append('缺索引 %s' % name)
    if problems:
        print('[v618 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v618 verify] OK: 设备组表与 resources 关联列')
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
    for name in ('uq_te_group_code', 'idx_te_group_mode',
                 'idx_resource_equipment_group'):
        try:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        except Exception:  # noqa: BLE001
            pass
    if has_table(conn, 'transport_equipment_groups'):
        conn.execute('DROP TABLE IF EXISTS transport_equipment_groups')
        print('  - [DROP] transport_equipment_groups')
    if has_table(conn, 'resources'):
        cols = set(table_columns(conn, 'resources'))
        if 'transport_equipment_group_id' in cols:
            has_data = bool(conn.execute(
                'SELECT 1 FROM resources WHERE transport_equipment_group_id '
                'IS NOT NULL LIMIT 1').fetchone())
            if has_data:
                print('  - [KEEP] resources.transport_equipment_group_id '
                      '已有数据，保留列')
            else:
                try:
                    conn.execute(
                        'ALTER TABLE resources DROP COLUMN '
                        'transport_equipment_group_id')
                    print('  - [DROP] resources.transport_equipment_group_id')
                except Exception as exc:  # noqa: BLE001
                    print('  - [SKIP] 无法 DROP COLUMN: %s' % exc)
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v618 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v618] 开始回滚: 运输设备组')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v618 rollback] 完成')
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
