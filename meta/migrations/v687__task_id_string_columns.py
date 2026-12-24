# -*- coding: utf-8 -*-
"""v687 —— 任务扩展表 task_id 列类型对齐 tasks.id（VARCHAR(200)）。

背景:
  `tasks.id` 为 uuid4 hex（VARCHAR(200)），但 1:1 扩展表与弱引用列在 YAML 中
  误声明为 integer：
    - warehouse_tasks.task_id
    - production_tasks.task_id / production_tasks.source_task_id
    - production_task_outputs.task_id
    - asset_tasks.task_id
    - task_exceptions.task_id
    - task_runs.task_id
  SQLite 动态类型掩盖了该问题；PG 严格类型在写入 't-wms-*' / uuid 时抛
  InvalidTextRepresentation。

做法:
  1) SQLite：按当前列定义重建表，把上述列类型改为 VARCHAR(200)（保留数据 / 索引 / 视图 / CHECK）；
  2) PG：ALTER TABLE ... ALTER COLUMN ... TYPE VARCHAR(200) USING col::text（已是 varchar 则跳过）。

幂等: SQLite 类型已对齐或表/列缺失则跳过；PG 列已是 character varying 则跳过。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import (
    rebuild_table_with_checks, sqlite_type_affinity)
from meta.migrations._migration_schema import has_table, table_info_dict

MIGRATION_NAME = 'v687__task_id_string_columns'

TARGET_TYPE = 'VARCHAR(200)'

#: 表 -> 需改为字符串的任务 ID 列
TABLES = {
    'warehouse_tasks': ('task_id',),
    'production_tasks': ('task_id', 'source_task_id'),
    'production_task_outputs': ('task_id',),
    'asset_tasks': ('task_id',),
    'task_exceptions': ('task_id',),
    'task_runs': ('task_id',),
}


def requires_tables():
    return []


def prerequisites():
    return []


def _plan_table(conn, table):
    """返回本表仍需改类型的 {列: VARCHAR(200)}；已对齐 / 缺表缺列返回 {}。"""
    info = table_info_dict(conn, table)
    types = {}
    for column in TABLES.get(table, ()):
        have = info.get(column)
        if not have:
            continue
        if sqlite_type_affinity(have.get('type')) != sqlite_type_affinity(TARGET_TYPE):
            types[column] = TARGET_TYPE
    return types


def _apply_sqlite(conn, db_path):
    rebuilt = []
    skipped = []
    for table in sorted(TABLES):
        if not has_table(conn, table):
            skipped.append(table)
            continue
        types = _plan_table(conn, table)
        if not types:
            skipped.append(table)
            continue
        if rebuild_table_with_checks(
                str(db_path), table, {}, types=types, conn=conn):
            rebuilt.append(table)
            print('[v687] 重建表 %s: %s → %s' % (
                table, ', '.join(sorted(types)), TARGET_TYPE))
    return rebuilt, skipped


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v687] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        print('[v687] 开始: 任务扩展表 task_id 列类型对齐 VARCHAR(200)')
        rebuilt, skipped = _apply_sqlite(conn, path)
        if not rebuilt:
            print('[v687] [SKIP] 列类型已对齐（跳过 %d 张表）' % len(skipped))
        else:
            print('[v687] 完成: 重建 %d 张表 / 跳过 %d 张表'
                  % (len(rebuilt), len(skipped)))
        return True
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v687 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        for table in sorted(TABLES):
            if not has_table(conn, table):
                print('[v687 verify] [SKIP] 缺表 %s' % table)
                continue
            info = table_info_dict(conn, table)
            for column in TABLES[table]:
                have = info.get(column)
                if not have:
                    problems.append('%s.%s 缺列' % (table, column))
                    continue
                if sqlite_type_affinity(have.get('type')) != sqlite_type_affinity(TARGET_TYPE):
                    problems.append('%s.%s 类型 %s≠%s'
                                    % (table, column, have.get('type'), TARGET_TYPE))
        if problems:
            print('[v687 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v687 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path):
    """回退列类型为 INTEGER（SQLite 仅改声明类型；生产不执行 down）。"""
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        for table in sorted(TABLES):
            if not has_table(conn, table):
                continue
            info = table_info_dict(conn, table)
            types = {col: 'INTEGER' for col in TABLES[table]
                     if col in info
                     and sqlite_type_affinity(info[col].get('type')) != sqlite_type_affinity('INTEGER')}
            if types:
                rebuild_table_with_checks(str(path), table, {}, types=types, conn=conn)
        print('[v687 rollback] 完成')
        return True
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    """PG：逐列 ALTER TYPE VARCHAR(200)，已是 character varying 则跳过。"""
    try:
        for table in sorted(TABLES):
            for column in TABLES[table]:
                rows = data_source.query(
                    'SELECT data_type FROM information_schema.columns '
                    'WHERE table_schema = current_schema() '
                    'AND table_name = %s AND column_name = %s',
                    (table, column))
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
        print('[v687 pg] 失败: %s' % error)
        return False


if __name__ == '__main__':  # coverage: no cover
    import sys
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
