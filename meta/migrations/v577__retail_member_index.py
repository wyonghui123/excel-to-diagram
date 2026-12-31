# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 单索引迁移（R-14 / D-R96 关联查询）。
"""v577 —— 零售 R-14：为 retail_transactions.member_ref 建反查索引。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.14（R-14）
口径: 索引唯一落点与 meta/schemas/retail_transactions.yaml 的
      ``ix_retail_transaction_member`` 一致；幂等 IF NOT EXISTS。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v577__retail_member_index'
INDEX_NAME = 'ix_retail_transaction_member'
INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS %s '
    'ON retail_transactions(member_ref, business_date)' % INDEX_NAME)


def migrate_conn(conn) -> bool:
    conn.execute(INDEX_SQL)
    print('[v577] 已创建索引 %s' % INDEX_NAME)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import all_index_names
    return INDEX_NAME in set(all_index_names(conn))


def rollback_conn(conn) -> bool:
    conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v577] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    finally:
        conn.close()
