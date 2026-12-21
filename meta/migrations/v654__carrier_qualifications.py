# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v619：承运商资质/合规主数据表。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T7
D 类新表；verify 校验表/索引；回滚删索引+表（打印行数）；PG 入口。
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

MIGRATION_NAME = 'v654__carrier_qualifications'
MARKER = 'migration:v619'

TABLE_DDL = """CREATE TABLE IF NOT EXISTS carrier_qualifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    carrier_id INTEGER NOT NULL,
    qualification_type VARCHAR(30) NOT NULL CHECK (qualification_type IN ('insurance', 'business_license', 'hazmat', 'iso', 'gdp', 'other')),
    cert_no VARCHAR(80),
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'revoked')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)"""

INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_cq_carrier '
    'ON carrier_qualifications(carrier_id)',
    'CREATE INDEX IF NOT EXISTS idx_cq_lookup '
    'ON carrier_qualifications(carrier_id, qualification_type, status, valid_to)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_cq_cert '
    'ON carrier_qualifications(tenant_id, carrier_id, qualification_type, cert_no)',
)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    conn.execute(sqlite_ddl_with_autoincrement(TABLE_DDL))
    print('  - [OK] carrier_qualifications 表就绪')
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
        print('[v619] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v619] 开始: 承运商资质')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v619] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if not has_table(conn, 'carrier_qualifications'):
        problems.append('缺表 carrier_qualifications')
    else:
        cols = set(table_columns(conn, 'carrier_qualifications'))
        for name in ('carrier_id', 'qualification_type', 'cert_no',
                     'valid_from', 'valid_to', 'status'):
            if name not in cols:
                problems.append('carrier_qualifications 缺列 %s' % name)
    existing_indexes = set()
    if has_table(conn, 'carrier_qualifications'):
        existing_indexes.update(index_names(conn, 'carrier_qualifications'))
    for name in ('idx_cq_carrier', 'idx_cq_lookup', 'uq_cq_cert'):
        if name not in existing_indexes:
            problems.append('缺索引 %s' % name)
    if problems:
        print('[v619 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v619 verify] OK: 承运商资质表')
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
    if has_table(conn, 'carrier_qualifications'):
        count = conn.execute(
            'SELECT COUNT(*) FROM carrier_qualifications').fetchone()[0]
        print('  - [INFO] carrier_qualifications 行数: %s' % count)
    for statement_name in ('uq_cq_cert', 'idx_cq_lookup', 'idx_cq_carrier'):
        try:
            conn.execute('DROP INDEX IF EXISTS %s' % statement_name)
        except Exception:  # noqa: BLE001
            pass
    if has_table(conn, 'carrier_qualifications'):
        conn.execute('DROP TABLE IF EXISTS carrier_qualifications')
        print('  - [DROP] carrier_qualifications')
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v619 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v619] 开始回滚: 承运商资质')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v619 rollback] 完成')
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
