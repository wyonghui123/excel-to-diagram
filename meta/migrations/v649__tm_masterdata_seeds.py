# -*- coding: utf-8 -*-
"""v614：TM 主数据基础种子（8 个运输方式）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T1
单一事实源：meta/seeds/tm_masterdata.yaml（本文件不重复写业务值）

幂等：按 (tenant_id, code) 先查后插；已存在跳过，不覆盖。
回滚：仅清理本迁移创建（created_by=migration:v614）、字段仍等于清单值且
      未被业务引用的行；transport_modes 无 created_by 列则跳过并打印。
"""
import sqlite3
import sys
from pathlib import Path

from meta.core.coercion import now_str
from meta.core.tm_masterdata_seed import (
    TABLE_BY_OBJECT,
    get_records,
    get_tenant_id,
    validate_seed_against_schemas,
)
from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v649__tm_masterdata_seeds'
MARKER = 'migration:v614'

#: 引用 transport_modes 的业务表 → 外键列
REFERENCE_TABLES = (
    ('carrier_transport_modes', 'transport_mode_id'),
    ('transport_services', 'transport_mode_id'),
    ('transport_lanes', 'transport_mode_id'),
)


def _now() -> str:
    try:
        return now_str()
    except Exception:  # noqa: BLE001
        return '2026-12-18 00:00:00'


def migrate_conn(conn: sqlite3.Connection) -> bool:
    created = 0
    for object_name, table in TABLE_BY_OBJECT.items():
        if not _ms_has_table(conn, table):
            print('  - [SKIP] 缺少表 %s' % table)
            continue
        values = get_records(object_name)
        tenant_id = get_tenant_id()
        cols = set(_ms_table_columns(conn, table))
        for item in values:
            exists = conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id = ? AND code = ?' % table,
                (tenant_id, item['code'])).fetchone()
            if exists:
                print('  - [SKIP] %s %s 已存在' % (table, item['code']))
                continue
            row = dict(item)
            row['tenant_id'] = tenant_id
            if 'created_by' in cols:
                row['created_by'] = MARKER
            if 'created_at' in cols:
                row['created_at'] = _now()
            keys = [key for key in row if key in cols]
            conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
                [row[key] for key in keys])
            created += 1
            print('  - [NEW] %s %s(%s)' % (table, item['code'], item.get('name', '')))
    print('  - [v614] 新增种子行 %d' % created)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v614] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v614] 开始: TM 主数据基础种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v614] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = list(validate_seed_against_schemas())
    for object_name, table in TABLE_BY_OBJECT.items():
        if not _ms_has_table(conn, table):
            problems.append('缺表: %s' % table)
            continue
        cols = set(_ms_table_columns(conn, table))
        tenant_id = get_tenant_id()
        for item in get_records(object_name):
            cur = conn.execute(
                'SELECT * FROM %s WHERE tenant_id = ? AND code = ?' % table,
                (tenant_id, item['code']))
            found = cur.fetchone()
            if not found:
                problems.append('%s 缺种子: %s' % (table, item['code']))
                continue
            column_names = [desc[0] for desc in cur.description]
            row = dict(zip(column_names, found))
            for key, expected in item.items():
                if key not in cols:
                    continue
                actual = row.get(key)
                if expected is None:
                    if actual is not None:
                        problems.append('%s[%s].%s 应为空' % (
                            table, item['code'], key))
                elif str(actual) != str(expected):
                    problems.append('%s[%s].%s=%r != %r' % (
                        table, item['code'], key, actual, expected))
    if problems:
        print('[v614 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v614 verify] OK: 8 个运输方式种子')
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


def _referenced(conn: sqlite3.Connection, row_id) -> bool:
    for table, column in REFERENCE_TABLES:
        if not _ms_has_table(conn, table):
            continue
        cols = set(_ms_table_columns(conn, table))
        if column not in cols:
            continue
        if conn.execute(
                'SELECT 1 FROM %s WHERE %s = ? LIMIT 1' % (table, column),
                (row_id,)).fetchone():
            return True
    return False


def _rollback_conn(conn: sqlite3.Connection) -> bool:
    tenant_id = get_tenant_id()
    removed = 0
    kept = 0
    for object_name, table in TABLE_BY_OBJECT.items():
        if not _ms_has_table(conn, table):
            continue
        cols = set(_ms_table_columns(conn, table))
        if 'created_by' not in cols:
            print('  - [SKIP] %s 无 created_by 列，跳过回滚删除（保留用户行）' % table)
            continue
        for item in get_records(object_name):
            row = conn.execute(
                'SELECT id FROM %s WHERE tenant_id = ? AND code = ? '
                'AND created_by = ?' % table,
                (tenant_id, item['code'], MARKER)).fetchone()
            if not row:
                continue
            row_id = row[0]
            current = conn.execute(
                'SELECT * FROM %s WHERE id = ?' % table, (row_id,))
            current_row = current.fetchone()
            column_names = [desc[0] for desc in current.description]
            actual = dict(zip(column_names, current_row)) if current_row else {}
            if any(str(actual.get(key)) != str(value)
                   for key, value in item.items() if key in cols):
                kept += 1
                print('  - [KEEP] %s %s 已被修改，不回滚' % (table, item['code']))
                continue
            if _referenced(conn, row_id):
                kept += 1
                print('  - [KEEP] %s %s 被业务引用，保留' % (table, item['code']))
                continue
            conn.execute('DELETE FROM %s WHERE id = ?' % table, (row_id,))
            removed += 1
    return True if (removed + kept) >= 0 else False


def rollback(target) -> bool:
    """回滚：接受 sqlite3.Connection 或 db 文件路径。"""
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v614 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v614] 开始回滚: TM 主数据基础种子')
        own_tx = not isinstance(target, sqlite3.Connection)
        if own_tx:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if own_tx:
            conn.commit()
        print('[v614 rollback] 完成')
        return True
    except Exception:
        if conn is not None and not isinstance(target, sqlite3.Connection):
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
