# -*- coding: utf-8 -*-
"""[v406 2026-11-29] 供应商级默认发票匹配模式

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §4.1

范围:
  vendor_accounts.invoice_match_mode TEXT NULL，枚举
  po_based / gr_based / shipment_based / consignment_based；空 = 继承组织参数。
  解析链唯一入口在 VendorInvoiceMatchService._resolve_match_mode（供应商层 → 参数层）。
  同时注册枚举类型 vendor_invoice_match_mode（供下拉/值帮助，表缺失时跳过）。

回滚:
  SQLite >= 3.35 可 DROP COLUMN；更老版本提示人工处理；枚举值一并删除。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v406__vendor_account_invoice_match_mode'

TABLE = 'vendor_accounts'
COLUMN = 'invoice_match_mode'
COLUMN_DDL = (
    'ALTER TABLE {0} ADD COLUMN {1} VARCHAR(20)'.format(TABLE, COLUMN))

ENUM_TYPE_ID = 'vendor_invoice_match_mode'
ENUM_TYPE_NAME = '发票匹配模式'
ENUM_DESCRIPTION = '供应商 / 采购发票的匹配口径（空=继承组织参数）'
ENUM_VALUES = (
    ('po_based', '按订单匹配', 'Purchase Order Based'),
    ('gr_based', '按收货匹配', 'Goods Receipt Based'),
    ('shipment_based', '按发运匹配', 'Shipment Based'),
    ('consignment_based', '按寄售结算匹配', 'Consignment Settlement Based'),
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _columns(conn):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}


def _table_exists(conn, name):
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _seed_enum(conn):
    """注册枚举类型 + 4 值；幂等。enum 字典表缺失时跳过。"""
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('[v406] enum_types / enum_values 缺失，跳过枚举注册')
        return
    if conn.execute('SELECT 1 FROM enum_types WHERE id = ?',
                    (ENUM_TYPE_ID,)).fetchone():
        print('[v406] 枚举类型已存在: %s' % ENUM_TYPE_ID)
    else:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
            (ENUM_TYPE_ID, ENUM_TYPE_NAME, ENUM_DESCRIPTION))
        print('[v406] 新增枚举类型: %s' % ENUM_TYPE_ID)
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
    if COLUMN in _columns(conn):
        print('[v406] 列已存在，跳过: %s.%s' % (TABLE, COLUMN))
    else:
        conn.execute(COLUMN_DDL)
        print('[v406] ADD COLUMN: %s.%s' % (TABLE, COLUMN))
    _seed_enum(conn)
    return True


def verify_conn(conn) -> bool:
    if COLUMN not in _columns(conn):
        print('[v406] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
        return False
    if (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        count = conn.execute(
            'SELECT COUNT(*) FROM enum_values WHERE enum_type_id = ?',
            (ENUM_TYPE_ID,)).fetchone()[0]
        if count < len(ENUM_VALUES):
            print('[v406] FAIL: 枚举 %s 值不足 (%d/%d)'
                  % (ENUM_TYPE_ID, count, len(ENUM_VALUES)))
            return False
    print('[v406] PASS: %s.%s 存在' % (TABLE, COLUMN))
    return True


def rollback_conn(conn) -> bool:
    if COLUMN not in _columns(conn):
        print('[v406] 列不存在，无需回滚')
        return True
    try:
        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, COLUMN))
        _remove_enum(conn)
    except sqlite3.OperationalError:
        conn.rollback()
        print('[v406] 当前 SQLite 不支持 DROP COLUMN，需人工处理')
        return False
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v406] 开始: 供应商级发票匹配模式列')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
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
    print('[v406] 开始回滚: 删除 %s.%s' % (TABLE, COLUMN))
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