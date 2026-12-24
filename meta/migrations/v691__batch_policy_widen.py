# -*- coding: utf-8 -*-
"""v691 —— batch_policy 列宽 20 → 30（枚举值 same_number_as_primary 长 22）。

背景:
  `work_definitions.batch_policy` / `production_tasks.batch_policy` 枚举含
  `same_number_as_primary`（22 字符），YAML 原 max_length=20。SQLite 不校验
  长度掩盖；PG VARCHAR(20) 写入该枚举值时报 value too long。

做法:
  1) SQLite：类型亲和不变（TEXT），仅当声明类型长度不足时重建列；
  2) PG：character_maximum_length < 30 时 ALTER TYPE VARCHAR(30)。

幂等: 已足够宽或表/列缺失则跳过。
"""

import sqlite3
from pathlib import Path

from meta.core.schema_generator import (
    rebuild_table_with_checks, sqlite_type_affinity)
from meta.migrations._migration_schema import has_table, table_info_dict

MIGRATION_NAME = 'v691__batch_policy_widen'

TARGET_TYPE = 'VARCHAR(30)'
TARGET_LEN = 30

TABLES = {
    'work_definitions': 'batch_policy',
    'production_tasks': 'batch_policy',
}


def requires_tables():
    return []


def prerequisites():
    return []


def _declared_len(type_text):
    text = str(type_text or '')
    left = text.find('(')
    right = text.find(')')
    if left < 0 or right < 0:
        return None
    try:
        return int(text[left + 1:right].strip())
    except ValueError:
        return None


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v691] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None
    try:
        changed = 0
        for table, column in sorted(TABLES.items()):
            if not has_table(conn, table):
                continue
            have = table_info_dict(conn, table).get(column)
            if not have:
                continue
            current = _declared_len(have.get('type'))
            if current is not None and current >= TARGET_LEN:
                continue
            if current is None \
                    and sqlite_type_affinity(have.get('type')) == sqlite_type_affinity(TARGET_TYPE):
                continue
            rebuild_table_with_checks(
                str(path), table, {}, types={column: TARGET_TYPE}, conn=conn)
            changed += 1
            print('[v691] 重建表 %s: %s → %s' % (table, column, TARGET_TYPE))
        if not changed:
            print('[v691] [SKIP] 列宽已足够')
        return True
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v691 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        for table, column in sorted(TABLES.items()):
            if not has_table(conn, table):
                continue
            have = table_info_dict(conn, table).get(column)
            if not have:
                problems.append('%s.%s 缺列' % (table, column))
                continue
            current = _declared_len(have.get('type'))
            if current is not None and current < TARGET_LEN:
                problems.append('%s.%s 宽度 %s < %s'
                                % (table, column, current, TARGET_LEN))
        if problems:
            print('[v691 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v691 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path):
    print('[v691 rollback] 跳过（缩窄列宽可能截断数据）')
    return True


downgrade = rollback


def migrate_pg(data_source):
    try:
        for table, column in sorted(TABLES.items()):
            rows = data_source.query(
                'SELECT data_type, character_maximum_length '
                'FROM information_schema.columns '
                'WHERE table_schema = current_schema() '
                'AND table_name = %s AND column_name = %s', (table, column))
            if not rows:
                print('  - [SKIP] %s.%s 不存在' % (table, column))
                continue
            row = rows[0] or {}
            length = row.get('character_maximum_length')
            if length is not None and int(length) >= TARGET_LEN:
                print('  - [SKIP] %s.%s 宽度 %s 已足够' % (table, column, length))
                continue
            data_source.execute(
                'ALTER TABLE %s ALTER COLUMN %s TYPE %s'
                % (table, column, TARGET_TYPE))
            print('  + ALTER %s.%s → %s' % (table, column, TARGET_TYPE))
        return True
    except Exception as error:
        print('[v691 pg] 失败: %s' % error)
        return False


if __name__ == '__main__':  # coverage: no cover
    import sys
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
