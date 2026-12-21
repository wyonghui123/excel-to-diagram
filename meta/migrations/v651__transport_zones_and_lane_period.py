# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v616：运输区域/成员建表 + 线路有效期列。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T4
幂等：表/列/索引缺失才建；DDL 与 generated_schema.sql 一致。
回滚：删除本迁移新增两张表（含索引）；lane 两列若已有数据则保留并打印，
      无数据时尝试 DROP COLUMN（SQLite 不支持则跳过打印）。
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

MIGRATION_NAME = 'v651__transport_zones_and_lane_period'
MARKER = 'migration:v616'

ZONE_TABLE_DDL = """CREATE TABLE IF NOT EXISTS transport_zones (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    zone_type VARCHAR(20) NOT NULL DEFAULT 'custom' CHECK (zone_type IN ('postal_cluster', 'region_cluster', 'location_cluster', 'custom')),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)"""

ZONE_MEMBER_TABLE_DDL = """CREATE TABLE IF NOT EXISTS transport_zone_members (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    zone_id INTEGER NOT NULL,
    member_level VARCHAR(20) NOT NULL CHECK (member_level IN ('location', 'postal3', 'postal5', 'city', 'state', 'country')),
    member_code VARCHAR(80) NOT NULL,
    note VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (zone_id) REFERENCES transport_zones(id)
)"""

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_zone_code '
    'ON transport_zones(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_transport_zone_status '
    'ON transport_zones(status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_zone_member '
    'ON transport_zone_members(tenant_id, zone_id, member_level, member_code)',
    'CREATE INDEX IF NOT EXISTS idx_transport_zone_member_lookup '
    'ON transport_zone_members(member_level, member_code)',
    'CREATE INDEX IF NOT EXISTS idx_transport_zone_member_zone '
    'ON transport_zone_members(zone_id)',
    'CREATE INDEX IF NOT EXISTS idx_lane_validity '
    'ON transport_lanes(transport_mode_id, valid_from, valid_to)',
)

LANE_COLUMNS = (('valid_from', 'DATETIME'), ('valid_to', 'DATETIME'))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    conn.execute(sqlite_ddl_with_autoincrement(ZONE_TABLE_DDL))
    print('  - [OK] transport_zones 表就绪')
    conn.execute(sqlite_ddl_with_autoincrement(ZONE_MEMBER_TABLE_DDL))
    print('  - [OK] transport_zone_members 表就绪')
    if has_table(conn, 'transport_lanes'):
        cols = set(table_columns(conn, 'transport_lanes'))
        for column, sql_type in LANE_COLUMNS:
            if column in cols:
                print('  - [SKIP] transport_lanes.%s 已存在' % column)
                continue
            conn.execute(
                'ALTER TABLE transport_lanes ADD COLUMN %s %s'
                % (column, sql_type))
            print('  - [ADD] transport_lanes.%s' % column)
    else:
        print('  - [SKIP] 缺表 transport_lanes')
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
        print('[v616] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v616] 开始: 运输区域/成员与线路有效期')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v616] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    for table in ('transport_zones', 'transport_zone_members'):
        if not has_table(conn, table):
            problems.append('缺表 %s' % table)
    if has_table(conn, 'transport_lanes'):
        cols = set(table_columns(conn, 'transport_lanes'))
        for column, _ in LANE_COLUMNS:
            if column not in cols:
                problems.append('transport_lanes 缺列 %s' % column)
    else:
        problems.append('缺表 transport_lanes')
    existing_indexes = set()
    for table in ('transport_zones', 'transport_zone_members',
                  'transport_lanes'):
        if not has_table(conn, table):
            continue
        existing_indexes.update(index_names(conn, table))
    for name in ('uq_transport_zone_code', 'idx_transport_zone_status',
                 'uq_transport_zone_member',
                 'idx_transport_zone_member_lookup',
                 'idx_transport_zone_member_zone', 'idx_lane_validity'):
        if name not in existing_indexes:
            problems.append('缺索引 %s' % name)
    if problems:
        print('[v616 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v616 verify] OK: 区域/成员表与线路有效期')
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
    for name in ('uq_transport_zone_member', 'idx_transport_zone_member_lookup',
                 'idx_transport_zone_member_zone', 'uq_transport_zone_code',
                 'idx_transport_zone_status', 'idx_lane_validity'):
        try:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        except Exception:  # noqa: BLE001
            pass
    for table in ('transport_zone_members', 'transport_zones'):
        if has_table(conn, table):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
            print('  - [DROP] %s' % table)
    if has_table(conn, 'transport_lanes'):
        cols = set(table_columns(conn, 'transport_lanes'))
        has_data = False
        if 'valid_from' in cols or 'valid_to' in cols:
            conditions = []
            if 'valid_from' in cols:
                conditions.append('valid_from IS NOT NULL')
            if 'valid_to' in cols:
                conditions.append('valid_to IS NOT NULL')
            if conditions:
                has_data = bool(conn.execute(
                    'SELECT 1 FROM transport_lanes WHERE %s LIMIT 1'
                    % ' OR '.join(conditions)).fetchone())
        if has_data:
            print('  - [KEEP] transport_lanes 有效期已有数据，保留列')
        else:
            for column, _ in LANE_COLUMNS:
                if column not in cols:
                    continue
                try:
                    conn.execute(
                        'ALTER TABLE transport_lanes DROP COLUMN %s' % column)
                    print('  - [DROP] transport_lanes.%s' % column)
                except Exception as exc:  # noqa: BLE001
                    print('  - [SKIP] 无法 DROP COLUMN %s: %s' % (column, exc))
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v616 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v616] 开始回滚: 运输区域/成员与线路有效期')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v616 rollback] 完成')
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
