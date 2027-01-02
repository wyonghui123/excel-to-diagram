"""v613：WM 主数据基础种子（6 库位分类 + 3 锁定代码）。

依据：docs/specs/spec-wms-masterdata-followup-2026-12-18.md MD-F1
单一事实源：meta/seeds/wms_masterdata.yaml（本文件不重复写业务值）

幂等：按 (tenant_id, code) 先查后插；已存在跳过，不覆盖。
回滚：仅清理本迁移创建且未被业务引用的行（created_by=migration:v613）。
"""
import sqlite3
import sys
from pathlib import Path

from meta.core.coercion import now_str
from meta.core.wms_masterdata_seed import (
    TABLE_BY_OBJECT,
    get_records,
    get_tenant_id,
    validate_seed_against_schemas,
)
from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v613__wms_masterdata_seeds'
MARKER = 'migration:v613'


def _now() -> str:
    try:
        return now_str()
    except Exception:  # noqa: BLE001
        return '2026-12-18 00:00:00'


def _rows_for(object_name: str):
    table = TABLE_BY_OBJECT[object_name]
    rows = get_records(object_name)
    tenant_id = get_tenant_id()
    return table, rows, tenant_id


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
    print('  - [v613] 新增种子行 %d' % created)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v613] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v613] 开始: WM 主数据基础种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v613] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def _values_differ(actual, expected) -> bool:
    if isinstance(actual, bool) and isinstance(expected, (int, bool)):
        return int(actual) != int(expected)
    return str(actual) != str(expected)


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = list(validate_seed_against_schemas())
    for object_name, table in TABLE_BY_OBJECT.items():
        if not _ms_has_table(conn, table):
            problems.append('缺表: %s' % table)
            continue
        cols = set(_ms_table_columns(conn, table))
        tenant_id = get_tenant_id()
        for item in get_records(object_name):
            found = conn.execute(
                'SELECT * FROM %s WHERE tenant_id = ? AND code = ?' % table,
                (tenant_id, item['code'])).fetchone()
            if not found:
                problems.append('%s 缺种子: %s' % (table, item['code']))
                continue
            row = dict(zip([desc[0] for desc in conn.execute(
                'SELECT * FROM %s LIMIT 0' % table).description], found))
            for key, expected in item.items():
                if key not in cols:
                    continue
                actual = row.get(key)
                if expected is None:
                    if actual is not None:
                        problems.append('%s[%s].%s 应为空' % (
                            table, item['code'], key))
                elif _values_differ(actual, expected):
                    problems.append('%s[%s].%s=%r != %r' % (
                        table, item['code'], key, actual, expected))
    if problems:
        print('[v613 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v613 verify] OK: 6 库位分类 + 3 锁定代码')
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


def _referenced(conn: sqlite3.Connection, object_name: str, row_id) -> bool:
    if object_name == 'location_class' and _ms_has_table(conn, 'locations'):
        cols = set(_ms_table_columns(conn, 'locations'))
        if 'location_class_id' in cols and conn.execute(
                'SELECT 1 FROM locations WHERE location_class_id = ? LIMIT 1',
                (row_id,)).fetchone():
            return True
    if object_name == 'lock_code' and _ms_has_table(conn, 'inventory_locks'):
        cols = set(_ms_table_columns(conn, 'inventory_locks'))
        if 'lock_code_id' in cols and conn.execute(
                'SELECT 1 FROM inventory_locks WHERE lock_code_id = ? LIMIT 1',
                (row_id,)).fetchone():
            return True
    return False


def rollback_conn(conn) -> bool:
    try:
        tenant_id = get_tenant_id()
        removed = 0
        kept = 0
        for object_name, table in TABLE_BY_OBJECT.items():
            if not _ms_has_table(conn, table):
                continue
            cols = set(_ms_table_columns(conn, table))
            if 'created_by' not in cols:
                continue
            for item in get_records(object_name):
                row = conn.execute(
                    'SELECT id FROM %s WHERE tenant_id = ? AND code = ? '
                    "AND created_by = ?" % table,
                    (tenant_id, item['code'], MARKER)).fetchone()
                if not row:
                    continue
                if _referenced(conn, object_name, row[0]):
                    kept += 1
                    continue
                conn.execute('DELETE FROM %s WHERE id = ?' % table, (row[0],))
                removed += 1
        conn.commit()
        print('[v613 rollback] 删除 %d 行，保留有引用 %d 行' % (removed, kept))
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v613 rollback] DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        return rollback_conn(conn)
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
