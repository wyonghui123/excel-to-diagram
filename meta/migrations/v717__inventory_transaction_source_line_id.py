# -*- coding: utf-8 -*-
"""v717 —— inventory_transactions.source_line_id 改为字符串（多态来源行引用）。

背景:
  `source_line_id` 在多态来源行下会出现复合字符串（如状态转换过账的
  `'1:out'` / `'1:in'`，销售退货过账的 `'201:1'`）。YAML 误声明为 integer，
  SQLite 动态类型掩盖；PG 严格类型写入复合字符串时抛 InvalidTextRepresentation。

做法:
  1) SQLite：按当前列定义重建表，把 source_line_id 改为 VARCHAR(200)；
  2) PG：ALTER TABLE ... ALTER COLUMN source_line_id TYPE VARCHAR(200) USING source_line_id::text。

幂等: 类型已对齐或表/列缺失则跳过。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import (
    rebuild_table_with_checks, sqlite_type_affinity)
from meta.migrations._migration_schema import has_table, table_info_dict

MIGRATION_NAME = 'v717__inventory_transaction_source_line_id'

TARGET_TYPE = 'VARCHAR(200)'
TABLE = 'inventory_transactions'
COLUMN = 'source_line_id'


def requires_tables():
    return []


def prerequisites():
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v717] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        if not has_table(conn, TABLE):
            print('[v717] [SKIP] 缺表 %s' % TABLE)
            return True
        info = table_info_dict(conn, TABLE)
        have = info.get(COLUMN)
        if not have:
            print('[v717] [SKIP] 缺列 %s.%s' % (TABLE, COLUMN))
            return True
        if sqlite_type_affinity(have.get('type')) == sqlite_type_affinity(TARGET_TYPE):
            print('[v717] [SKIP] %s.%s 已是 %s' % (TABLE, COLUMN, have.get('type')))
            return True
        rebuild_table_with_checks(
            str(path), TABLE, {}, types={COLUMN: TARGET_TYPE}, conn=conn)
        print('[v717] 重建表 %s: %s → %s' % (TABLE, COLUMN, TARGET_TYPE))
        return True
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v717 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not has_table(conn, TABLE):
            print('[v717 verify] [SKIP] 缺表 %s' % TABLE)
            return True
        info = table_info_dict(conn, TABLE)
        have = info.get(COLUMN)
        if not have:
            print('[v717 verify] [SKIP] 缺列 %s.%s' % (TABLE, COLUMN))
            return True
        if sqlite_type_affinity(have.get('type')) != sqlite_type_affinity(TARGET_TYPE):
            print('[v717 verify] FAIL: %s.%s 类型 %s≠%s'
                  % (TABLE, COLUMN, have.get('type'), TARGET_TYPE))
            return False
        print('[v717 verify] PASS')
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
        print('[v717 rollback] 完成')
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
        print('[v717 pg] 失败: %s' % error)
        return False


if __name__ == '__main__':  # coverage: no cover
    import sys
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
