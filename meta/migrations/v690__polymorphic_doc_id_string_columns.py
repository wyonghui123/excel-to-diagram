# -*- coding: utf-8 -*-
"""v690 —— 多态来源引用列改为字符串（VARCHAR(200)）。

背景:
  以下列均为多态引用：既指向整数主键单据，也指向字符串主键任务（tasks.id /
  warehouse_tasks.task_id 为 uuid/字符串）。YAML 误声明 integer，SQLite 动态
  类型掩盖；PG 严格类型写入任务 ID 时抛 InvalidTextRepresentation：
    - attachment_links.target_id
    - serial_transactions.doc_id
    - hu_transactions.doc_id

做法:
  1) SQLite：按当前列定义重建表，把目标列改为 VARCHAR(200)；
  2) PG：ALTER TABLE ... ALTER COLUMN ... TYPE VARCHAR(200) USING col::text。

幂等: 类型已对齐或表/列缺失则跳过。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import (
    rebuild_table_with_checks, sqlite_type_affinity)
from meta.migrations._migration_schema import has_table, table_info_dict

MIGRATION_NAME = 'v690__polymorphic_doc_id_string_columns'

TARGET_TYPE = 'VARCHAR(200)'

#: 表 -> (列, 目标类型)
TABLES = {
    'attachment_links': ('target_id', TARGET_TYPE),
    'serial_transactions': ('doc_id', TARGET_TYPE),
    'hu_transactions': ('doc_id', TARGET_TYPE),
}


def requires_tables():
    return []


def prerequisites():
    return []


def _plan_table(conn, table):
    column, target = TABLES[table]
    info = table_info_dict(conn, table)
    have = info.get(column)
    if not have:
        return {}
    if sqlite_type_affinity(have.get('type')) == sqlite_type_affinity(target):
        return {}
    return {column: target}


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v690] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        rebuilt = []
        for table in sorted(TABLES):
            if not has_table(conn, table):
                continue
            types = _plan_table(conn, table)
            if not types:
                continue
            rebuild_table_with_checks(
                str(path), table, {}, types=types, conn=conn)
            rebuilt.append(table)
            print('[v690] 重建表 %s: %s → %s'
                  % (table, ', '.join(sorted(types)), TARGET_TYPE))
        if not rebuilt:
            print('[v690] [SKIP] 列类型已对齐')
        return True
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v690 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        for table in sorted(TABLES):
            if not has_table(conn, table):
                continue
            column, target = TABLES[table]
            have = table_info_dict(conn, table).get(column)
            if not have:
                problems.append('%s.%s 缺列' % (table, column))
            elif sqlite_type_affinity(have.get('type')) != sqlite_type_affinity(target):
                problems.append('%s.%s 类型 %s≠%s'
                                % (table, column, have.get('type'), target))
        if problems:
            print('[v690 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v690 verify] PASS')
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
        for table in sorted(TABLES):
            if not has_table(conn, table):
                continue
            column = TABLES[table][0]
            have = table_info_dict(conn, table).get(column)
            if have and sqlite_type_affinity(have.get('type')) \
                    != sqlite_type_affinity('INTEGER'):
                rebuild_table_with_checks(
                    str(path), table, {}, types={column: 'INTEGER'}, conn=conn)
        print('[v690 rollback] 完成')
        return True
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    try:
        for table in sorted(TABLES):
            column = TABLES[table][0]
            rows = data_source.query(
                'SELECT data_type FROM information_schema.columns '
                'WHERE table_schema = current_schema() '
                'AND table_name = %s AND column_name = %s', (table, column))
            if not rows:
                print('  - [SKIP] %s.%s 不存在' % (table, column))
                continue
            data_type = str((rows[0] or {}).get('data_type') or '')
            if data_type == 'character varying':
                print('  - [SKIP] %s.%s 已是 %s' % (table, column, data_type))
                continue
            data_source.execute(
                'ALTER TABLE %s ALTER COLUMN %s TYPE %s USING %s::text'
                % (table, column, TARGET_TYPE, column))
            print('  + ALTER %s.%s %s → %s'
                  % (table, column, data_type, TARGET_TYPE))
        return True
    except Exception as error:
        print('[v690 pg] 失败: %s' % error)
        return False


if __name__ == '__main__':  # coverage: no cover
    import sys
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
