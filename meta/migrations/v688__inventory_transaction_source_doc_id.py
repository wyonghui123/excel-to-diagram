# -*- coding: utf-8 -*-
"""v688 —— inventory_transactions.source_doc_id 改为字符串（多态来源单据引用）。

背景:
  `source_doc_id` 是多态引用列：既指向整数主键单据（收货/调拨/领料等），
  也指向字符串主键任务（`production_task` / `warehouse_task` 的 task_id）。
  YAML 误声明为 integer，SQLite 动态类型掩盖；PG 严格类型写入
  't-prod-0001' 时抛 InvalidTextRepresentation。

做法:
  1) SQLite：按当前列定义重建表，把 source_doc_id 改为 VARCHAR(200)；
  2) PG：ALTER TABLE ... ALTER COLUMN source_doc_id TYPE VARCHAR(200) USING source_doc_id::text。

幂等: 类型已对齐或表/列缺失则跳过。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import (
    rebuild_table_with_checks, sqlite_type_affinity)
from meta.migrations._migration_schema import has_table, table_info_dict

MIGRATION_NAME = 'v688__inventory_transaction_source_doc_id'

TARGET_TYPE = 'VARCHAR(200)'
TABLE = 'inventory_transactions'
COLUMN = 'source_doc_id'


def requires_tables():
    return []


def prerequisites():
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v688] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        if not has_table(conn, TABLE):
            print('[v688] [SKIP] 缺表 %s' % TABLE)
            return True
        info = table_info_dict(conn, TABLE)
        have = info.get(COLUMN)
        if not have:
            print('[v688] [SKIP] 缺列 %s.%s' % (TABLE, COLUMN))
            return True
        if sqlite_type_affinity(have.get('type')) == sqlite_type_affinity(TARGET_TYPE):
            print('[v688] [SKIP] %s.%s 已是 %s' % (TABLE, COLUMN, have.get('type')))
            return True
        rebuild_table_with_checks(
            str(path), TABLE, {}, types={COLUMN: TARGET_TYPE}, conn=conn)
        print('[v688] 重建表 %s: %s → %s' % (TABLE, COLUMN, TARGET_TYPE))
        return True
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v688 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not has_table(conn, TABLE):
            print('[v688 verify] [SKIP] 缺表 %s' % TABLE)
            return True
        info = table_info_dict(conn, TABLE)
        have = info.get(COLUMN)
        if not have:
            print('[v688 verify] [SKIP] 缺列 %s.%s' % (TABLE, COLUMN))
            return True
        if sqlite_type_affinity(have.get('type')) != sqlite_type_affinity(TARGET_TYPE):
            print('[v688 verify] FAIL: %s.%s 类型 %s≠%s'
                  % (TABLE, COLUMN, have.get('type'), TARGET_TYPE))
            return False
        print('[v688 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        if has_table(conn, TABLE):
            info = table_info_dict(conn, TABLE)
            have = info.get(COLUMN)
            if have and sqlite_type_affinity(have.get('type')) \
                    != sqlite_type_affinity('INTEGER'):
                rebuild_table_with_checks(
                    str(path), TABLE, {}, types={COLUMN: 'INTEGER'}, conn=conn)
        print('[v688 rollback] 完成')
        return True
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    try:
        rows = data_source.query(
            'SELECT data_type FROM information_schema.columns '
            'WHERE table_schema = current_schema() '
            'AND table_name = %s AND column_name = %s', (TABLE, COLUMN))
        if not rows:
            print('  - [SKIP] %s.%s 不存在' % (TABLE, COLUMN))
            return True
        data_type = str((rows[0] or {}).get('data_type') or '')
        if data_type == 'character varying':
            print('  - [SKIP] %s.%s 已是 %s' % (TABLE, COLUMN, data_type))
            return True
        data_source.execute(
            'ALTER TABLE %s ALTER COLUMN %s TYPE %s USING %s::text'
            % (TABLE, COLUMN, TARGET_TYPE, COLUMN))
        print('  + ALTER %s.%s %s → %s' % (TABLE, COLUMN, data_type, TARGET_TYPE))
        return True
    except Exception as error:
        print('[v688 pg] 失败: %s' % error)
        return False


if __name__ == '__main__':  # coverage: no cover
    import sys
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
