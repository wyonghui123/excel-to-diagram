# -*- coding: utf-8 -*-
"""[v408 2026-11-30] 发票例外处置 + 供应商级容差覆盖

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §13.4（M3）

范围:
  1. vendor_accounts.invoice_price_tolerance_override REAL NULL
     vendor_accounts.invoice_qty_tolerance_override   REAL NULL
     空 = 继承组织控制参数；解析入口唯一在
     VendorInvoiceMatchService.resolve_param（供应商覆盖层前置）。
  2. vendor_invoices.exception_owner_id INTEGER NULL
     vendor_invoices.exception_disposition VARCHAR(30) NULL
     枚举 return_to_supplier / price_adjust / partial_accept / hold；
     仅 override_match 放行超差行时必填，写入点唯一在该动作。
  3. 注册枚举类型 vendor_invoice_exception_disposition（字典表缺失时跳过）。

不新增容差判定函数、不建例外队列表、不新增发票状态（见 §13.4）。

回滚:
  SQLite >= 3.35 可 DROP COLUMN；更老版本提示人工处理；枚举值一并删除。
"""

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table as _has_table

MIGRATION_NAME = 'v408__vendor_invoice_exception_disposition'

COLUMN_SPECS = (
    ('vendor_accounts', 'invoice_price_tolerance_override', 'REAL'),
    ('vendor_accounts', 'invoice_qty_tolerance_override', 'REAL'),
    ('vendor_invoices', 'exception_owner_id', 'INTEGER'),
    ('vendor_invoices', 'exception_disposition', 'VARCHAR(30)'),
)

ENUM_TYPE_ID = 'vendor_invoice_exception_disposition'
ENUM_TYPE_NAME = '发票例外处置'
ENUM_DESCRIPTION = '超差例外放行的处置码（override_match 时必填）'
ENUM_VALUES = (
    ('return_to_supplier', '退回供应商', 'Return To Supplier'),
    ('price_adjust', '价格调整', 'Price Adjust'),
    ('partial_accept', '部分接受', 'Partial Accept'),
    ('hold', '挂起', 'Hold'),
)

DISPOSITION_CHECK = (
    "CHECK (exception_disposition IN ('return_to_supplier', "
    "'price_adjust', 'partial_accept', 'hold'))")


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _table_exists(conn, name):
    return _has_table(conn, name)


def _seed_enum(conn):
    """注册枚举类型 + 4 值；幂等。enum 字典表缺失时跳过。"""
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('[v408] enum_types / enum_values 缺失，跳过枚举注册')
        return
    if conn.execute('SELECT 1 FROM enum_types WHERE id = ?',
                    (ENUM_TYPE_ID,)).fetchone():
        print('[v408] 枚举类型已存在: %s' % ENUM_TYPE_ID)
    else:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
            (ENUM_TYPE_ID, ENUM_TYPE_NAME, ENUM_DESCRIPTION))
        print('[v408] 新增枚举类型: %s' % ENUM_TYPE_ID)
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values '
        'WHERE enum_type_id = ?', (ENUM_TYPE_ID,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in ENUM_VALUES:
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (ENUM_TYPE_ID, code)).fetchone():
            continue
        sort_order += 1
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (ENUM_TYPE_ID, code, name, name_en, sort_order))


def _remove_enum(conn):
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        return
    conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                 (ENUM_TYPE_ID,))
    conn.execute('DELETE FROM enum_types WHERE id = ?', (ENUM_TYPE_ID,))


def migrate_conn(conn) -> bool:
    """在已打开连接上执行迁移（不提交，事务由调用方控制）。"""
    for table, column, ddl_type in COLUMN_SPECS:
        if not _table_exists(conn, table):
            print('[v408] 表不存在，跳过: %s' % table)
            continue
        if column in _columns(conn, table):
            print('[v408] 列已存在，跳过: %s.%s' % (table, column))
            continue
        ddl = 'ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl_type)
        if column == 'exception_disposition':
            ddl += ' ' + DISPOSITION_CHECK
        conn.execute(ddl)
        print('[v408] ADD COLUMN: %s.%s' % (table, column))
    _seed_enum(conn)
    return True


def verify_conn(conn) -> bool:
    for table, column, _ddl_type in COLUMN_SPECS:
        if not _table_exists(conn, table):
            print('[v408] FAIL: 缺表 %s' % table)
            return False
        if column not in _columns(conn, table):
            print('[v408] FAIL: 缺列 %s.%s' % (table, column))
            return False
    if (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        count = conn.execute(
            'SELECT COUNT(*) FROM enum_values WHERE enum_type_id = ?',
            (ENUM_TYPE_ID,)).fetchone()[0]
        if count < len(ENUM_VALUES):
            print('[v408] FAIL: 枚举 %s 值不足 (%d/%d)'
                  % (ENUM_TYPE_ID, count, len(ENUM_VALUES)))
            return False
    print('[v408] PASS: 4 列 + 枚举就绪')
    return True


def rollback_conn(conn) -> bool:
    for table, column, _ddl_type in reversed(COLUMN_SPECS):
        if not _table_exists(conn, table):
            continue
        if column not in _columns(conn, table):
            print('[v408] 列不存在，跳过: %s.%s' % (table, column))
            continue
        try:
            conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
        except sqlite3.OperationalError:
            conn.rollback()
            print('[v408] 当前 SQLite 不支持 DROP COLUMN，需人工处理')
            return False
    _remove_enum(conn)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v408] 开始: 发票例外处置 + 供应商容差覆盖列')
    conn = _connect(db_path)
    try:
        ok = migrate_conn(conn)
        conn.commit()
        return ok
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v408] 开始回滚: 删除 4 列 + 枚举')
    conn = _connect(db_path)
    try:
        ok = rollback_conn(conn)
        if ok:
            conn.commit()
        return ok
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)