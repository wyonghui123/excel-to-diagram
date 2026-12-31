"""v305: 采购退货锚点改指统一交付对象。

依据: docs/specs/spec-purchase-return-2026-11-19.md §6.1 / §10.2

变更:
  purchase_orders.origin_receipt_id → origin_delivery_id（INTEGER NULL，幂等）。

  统一交付 Step 2 后 `receipts` 是 `deliveries` 的兼容视图，退货锚点实际指向
  交付单。旧列存在时直接 RENAME；两列并存时先把旧值搬到新列再删除旧列。

执行: migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。
"""

from __future__ import annotations

import os
import sqlite3

from meta.migrations._migration_schema import has_table as _has_table

TABLE = 'purchase_orders'
OLD_COLUMN = 'origin_receipt_id'
NEW_COLUMN = 'origin_delivery_id'


def _table_exists(conn, table: str) -> bool:
    return _has_table(conn, table)


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate_conn(conn):
    """在已打开连接上改列（不提交，事务由调用方控制）。"""
    if not _table_exists(conn, TABLE):
        print('  - [SKIP] 表不存在: %s' % TABLE)
        return True
    columns = _columns(conn, TABLE)
    if OLD_COLUMN in columns and NEW_COLUMN in columns:
        conn.execute(
            'UPDATE %s SET %s = %s '
            'WHERE %s IS NULL AND %s IS NOT NULL'
            % (TABLE, NEW_COLUMN, OLD_COLUMN, NEW_COLUMN, OLD_COLUMN))
        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, OLD_COLUMN))
        print('  - [OK] 合并并删除旧列 %s.%s' % (TABLE, OLD_COLUMN))
    elif OLD_COLUMN in columns:
        conn.execute('ALTER TABLE %s RENAME COLUMN %s TO %s'
                     % (TABLE, OLD_COLUMN, NEW_COLUMN))
        print('  - [OK] 重命名 %s.%s → %s'
              % (TABLE, OLD_COLUMN, NEW_COLUMN))
    elif NEW_COLUMN in columns:
        print('  - [SKIP] 列已存在: %s.%s' % (TABLE, NEW_COLUMN))
    else:
        conn.execute('ALTER TABLE %s ADD COLUMN %s INTEGER NULL'
                     % (TABLE, NEW_COLUMN))
        print('  - [ADD] 新增 %s.%s' % (TABLE, NEW_COLUMN))
    return True


def verify_conn(conn):
    if not _table_exists(conn, TABLE):
        return True
    columns = _columns(conn, TABLE)
    ok = NEW_COLUMN in columns and OLD_COLUMN not in columns
    print('[v305 verify] %s' % ('PASS' if ok else 'FAIL'))
    return ok


def rollback_conn(conn):
    """降级：origin_delivery_id 改回 origin_receipt_id（列不存在则跳过）。"""
    if not _table_exists(conn, TABLE):
        return True
    columns = _columns(conn, TABLE)
    if NEW_COLUMN in columns and OLD_COLUMN not in columns:
        conn.execute('ALTER TABLE %s RENAME COLUMN %s TO %s'
                     % (TABLE, NEW_COLUMN, OLD_COLUMN))
        print('  - [OK] 回滚重命名 %s.%s → %s'
              % (TABLE, NEW_COLUMN, OLD_COLUMN))
    return True


def migrate(db_path, skip_backup=False):
    print('[v305] 采购退货锚点改指统一交付（origin_receipt_id → origin_delivery_id）')
    if not os.path.exists(str(db_path)):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v305] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        print('[v305] 失败，已回滚')
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(str(db_path)):
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    """降级：origin_delivery_id 改回 origin_receipt_id（列不存在则跳过）。"""
    if not os.path.exists(str(db_path)):
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
