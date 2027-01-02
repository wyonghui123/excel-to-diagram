# -*- coding: utf-8 -*-
"""[v300 2026-11-18] 销售报价 P2：客户接受凭证附件分类

依据:
  docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §4.7 / OQ-9

范围:
  attachment_category 码表新增 customer_acceptance（客户接受凭证）。
  quote_accept_requires_proof 开启时，报价接受前必须存在该类别附件。

幂等:
  按 (enum_type_id, code) 先查后插；已存在则对齐名称 / 排序 / 启用态。

回滚:
  删除 customer_acceptance 码值，并把 other 的排序还原为 70。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v300__sales_quotation_acceptance_category'

ENUM_TYPE_ID = 'attachment_category'
CODE = 'customer_acceptance'
NAME = '客户接受凭证'
SORT_ORDER = 70
OTHER_CODE = 'other'
OTHER_ORIGINAL_SORT = 70
OTHER_SORT_AFTER = 80


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    """在已打开的连接上执行迁移（双后端入口；不 commit/close）。"""
    print('[v300] 开始: 客户接受凭证附件分类')
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        raise RuntimeError('缺少枚举码表（enum_types / enum_values）')
    existing = conn.execute(
        'SELECT id FROM enum_values WHERE enum_type_id = ? AND code = ?',
        [ENUM_TYPE_ID, CODE]).fetchone()
    if existing:
        conn.execute(
            'UPDATE enum_values SET name = ?, sort_order = ?, '
            'is_active = 1 WHERE id = ?',
            [NAME, SORT_ORDER, existing[0]])
        print('[v300] SKIP: 码值 %s.%s 已存在（已对齐）'
              % (ENUM_TYPE_ID, CODE))
    else:
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            "is_system, is_active, created_at) VALUES (?, ?, ?, ?, 0, 1, "
            "datetime('now'))",
            [ENUM_TYPE_ID, CODE, NAME, SORT_ORDER])
        print('[v300] CREATE: 码值 %s.%s' % (ENUM_TYPE_ID, CODE))
    conn.execute(
        'UPDATE enum_values SET sort_order = ? '
        'WHERE enum_type_id = ? AND code = ?',
        [OTHER_SORT_AFTER, ENUM_TYPE_ID, OTHER_CODE])
    print('[v300] 完成: 客户接受凭证附件分类')
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        result = migrate_conn(conn)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'enum_values'):
        print('[v300 verify] FAIL: 缺少表 enum_values')
        return False
    row = conn.execute(
        'SELECT name, sort_order, is_active FROM enum_values '
        'WHERE enum_type_id = ? AND code = ?',
        [ENUM_TYPE_ID, CODE]).fetchone()
    if not row:
        print('[v300 verify] FAIL: 缺码值 %s.%s' % (ENUM_TYPE_ID, CODE))
        return False
    if row[0] != NAME or row[2] != 1:
        print('[v300 verify] FAIL: 码值 %s 名称 / 启用态不符' % CODE)
        return False
    print('[v300 verify] OK: %s.%s' % (ENUM_TYPE_ID, CODE))
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    if _table_exists(conn, 'enum_values'):
        conn.execute(
            'DELETE FROM enum_values WHERE enum_type_id = ? AND code = ?',
            [ENUM_TYPE_ID, CODE])
        conn.execute(
            'UPDATE enum_values SET sort_order = ? '
            'WHERE enum_type_id = ? AND code = ?',
            [OTHER_ORIGINAL_SORT, ENUM_TYPE_ID, OTHER_CODE])
    print('[v300] 回滚完成')
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        result = rollback_conn(conn)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v300__sales_quotation_acceptance_category.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
