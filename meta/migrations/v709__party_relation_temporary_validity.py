# [ALLOW_DESTRUCTIVE] rollback 仅删除本迁移新增的临时有效期索引，列保留（可空无副作用）
# -*- coding: utf-8 -*-
"""[v709 2026-12-05] 临时供应商有效期（FR-P2-03）。

依据: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md §4.7

内容:
  1. party_relations 增加两列（幂等）：
     temporary_valid_from / temporary_valid_to（DATETIME，可空）。
     仅 lifecycle_stage='temporary' 时有业务语义，其余阶段为 NULL。
  2. 新增索引 idx_party_relation_stage_temporary_to
     (lifecycle_stage, temporary_valid_to)：到期扫描与预警按此过滤。
  3. 无存量回填：新阶段从发布后才产生数据，历史行无临时供应商语义。

回滚:
  仅删除索引；列保留（旧 SQLite 不支持 DROP COLUMN，且列可空无副作用）。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import all_index_names, has_table, table_columns

MIGRATION_NAME = 'v709__party_relation_temporary_validity'

TABLE = 'party_relations'

#: 新列：(列名, 列定义)：可空、无默认值（仅 temporary 阶段写入）
NEW_COLUMNS = (
    ('temporary_valid_from', 'DATETIME'),
    ('temporary_valid_to', 'DATETIME'),
)

INDEX_NAME = 'idx_party_relation_stage_temporary_to'
INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS %s ON %s (lifecycle_stage, temporary_valid_to)'
    % (INDEX_NAME, TABLE)
)


def requires_tables():
    return ['party_relations']


def prerequisites():
    return []


def migrate_conn(conn):
    if not has_table(conn, TABLE):
        print('[v709] %s 不存在，请先执行 schema 同步' % TABLE)
        return False
    columns = set(table_columns(conn, TABLE))
    for column, ddl in NEW_COLUMNS:
        if column in columns:
            print('    - [SKIP] 列已存在 %s.%s' % (TABLE, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, column, ddl))
        print('    - [NEW] %s.%s' % (TABLE, column))
    conn.execute(INDEX_SQL)
    print('    - [INDEX] %s' % INDEX_NAME)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v709] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        ok = migrate_conn(conn)
        conn.commit()
        if ok:
            print('[v709] 完成')
        return ok
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v709] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify_conn(conn) -> bool:
    ok = True
    if not has_table(conn, TABLE):
        print('[v709 verify] FAIL: 表缺失 %s' % TABLE)
        return False
    columns = set(table_columns(conn, TABLE))
    for column, _ddl in NEW_COLUMNS:
        if column not in columns:
            print('[v709 verify] FAIL: 列缺失 %s.%s' % (TABLE, column))
            ok = False
    if INDEX_NAME not in set(all_index_names(conn)):
        print('[v709 verify] FAIL: 索引缺失 %s' % INDEX_NAME)
        ok = False
    print('[v709 verify]', 'PASS' if ok else 'FAIL')
    return ok


def rollback_conn(conn) -> bool:
    conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v709 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v709 rollback] 完成（列不回收，可空无副作用）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v709 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v709 临时供应商有效期')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
