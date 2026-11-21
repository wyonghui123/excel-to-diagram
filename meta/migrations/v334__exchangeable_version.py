# -*- coding: utf-8 -*-
"""[v334 2026-11-21] 跨实例协作（S6）：9 张可交换单据头增 version 列

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
  §12.17 版本与身份分离（S6）

内容（每表只加 1 列，不建新表、不重复既有列）:
  ``version`` INTEGER NOT NULL DEFAULT 0：业务版本号，本地更新由
  ``SQLDataSource.update()`` 自增；入站据此做陈旧版本检测（If-Match 语义）。
  ``deliveries`` 的旧审计列 ``doc_version`` 保持不动，与本列并存。

幂等: 表不存在跳过；列已存在跳过。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v334__exchangeable_version'

TABLES = (
    'purchase_orders',
    'sales_orders',
    'purchase_contracts',
    'sales_quotations',
    'transfer_orders',
    'service_requests',
    'deliveries',
    'customer_invoices',
    'vendor_invoices',
)

COLUMN = 'version'
DDL = 'INTEGER NOT NULL DEFAULT 0'


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v334] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.execute('BEGIN')
        added = []
        for table in TABLES:
            if not _table_exists(conn, table):
                print('[v334] SKIP: %s 不存在' % table)
                continue
            if COLUMN in _columns(conn, table):
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, COLUMN, DDL))
            added.append(table)
        conn.commit()
        print('[v334] 完成，新增列的表: %s' % (', '.join(added) or '无（已存在）'))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v334 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        missing = [t for t in TABLES
                   if _table_exists(conn, t) and COLUMN not in _columns(conn, t)]
        if missing:
            print('[v334 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        print('[v334 verify] OK')
        return True
    finally:
        conn.close()
