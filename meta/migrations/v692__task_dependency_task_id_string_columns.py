# -*- coding: utf-8 -*-
"""v692 —— task_dependencies 任务引用列改为字符串（tasks.id 为字符串主键）。

背景:
  `task_dependencies.predecessor_task_id` / `successor_task_id` 弱引用
  `tasks.id`（uuid/字符串），YAML 误声明 integer，SQLite 动态类型掩盖；
  PG 严格类型写入 't-dep-0001' 时抛 InvalidTextRepresentation。

做法:
  1) SQLite：按当前列定义重建表，把两列改为 VARCHAR(200)；
  2) PG：ALTER TABLE ... ALTER COLUMN ... TYPE VARCHAR(200) USING col::text。

幂等: 类型已对齐或表/列缺失则跳过。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import (
    rebuild_table_with_checks, sqlite_type_affinity)
from meta.migrations._migration_schema import has_table, table_info_dict

MIGRATION_NAME = 'v692__task_dependency_task_id_string_columns'

TARGET_TYPE = 'VARCHAR(200)'
TABLE = 'task_dependencies'
COLUMNS = ('predecessor_task_id', 'successor_task_id')


def requires_tables():
    return []


def prerequisites():
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v692] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        if not has_table(conn, TABLE):
            print('[v692] [SKIP] 缺表 %s' % TABLE)
            return True
        info = table_info_dict(conn, TABLE)
        types = {}
        for column in COLUMNS:
            have = info.get(column)
            if have and sqlite_type_affinity(have.get('type')) \
                    != sqlite_type_affinity(TARGET_TYPE):
                types[column] = TARGET_TYPE
        if not types:
            print('[v692] [SKIP] 列类型已对齐')
            return True
        rebuild_table_with_checks(
            str(path), TABLE, {}, types=types, conn=conn)
        print('[v692] 重建表 %s: %s → %s'
              % (TABLE, ', '.join(sorted(types)), TARGET_TYPE))
        return True
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v692 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not has_table(conn, TABLE):
            print('[v692 verify] [SKIP] 缺表 %s' % TABLE)
            return True
        info = table_info_dict(conn, TABLE)
        problems = []
        for column in COLUMNS:
            have = info.get(column)
            if not have:
                problems.append('%s.%s 缺列' % (TABLE, column))
            elif sqlite_type_affinity(have.get('type')) != sqlite_type_affinity(TARGET_TYPE):
                problems.append('%s.%s 类型 %s≠%s'
                                % (TABLE, column, have.get('type'), TARGET_TYPE))
        if problems:
            print('[v692 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v692 verify] PASS')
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
            types = {c: 'INTEGER' for c in COLUMNS
                     if c in info
                     and sqlite_type_affinity(info[c].get('type'))
                     != sqlite_type_affinity('INTEGER')}
            if types:
                rebuild_table_with_checks(
                    str(path), TABLE, {}, types=types, conn=conn)
        print('[v692 rollback] 完成')
        return True
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    try:
        for column in COLUMNS:
            rows = data_source.query(
                'SELECT data_type FROM information_schema.columns '
                'WHERE table_schema = current_schema() '
                'AND table_name = %s AND column_name = %s', (TABLE, column))
            if not rows:
                print('  - [SKIP] %s.%s 不存在' % (TABLE, column))
                continue
            data_type = str((rows[0] or {}).get('data_type') or '')
            if data_type == 'character varying':
                print('  - [SKIP] %s.%s 已是 %s' % (TABLE, column, data_type))
                continue
            data_source.execute(
                'ALTER TABLE %s ALTER COLUMN %s TYPE %s USING %s::text'
                % (TABLE, column, TARGET_TYPE, column))
            print('  + ALTER %s.%s %s → %s'
                  % (TABLE, column, data_type, TARGET_TYPE))
        return True
    except Exception as error:
        print('[v692 pg] 失败: %s' % error)
        return False


if __name__ == '__main__':  # coverage: no cover
    import sys
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
