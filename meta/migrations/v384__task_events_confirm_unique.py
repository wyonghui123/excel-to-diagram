# -*- coding: utf-8 -*-
"""[v384 2026-11-27] task_events 确认/报工结果行幂等锚（部分唯一索引）。

依据:
  - docs/specs/spec-wms-work-execution-gap-closure-2026-11-27.md §10.2
  - SOT-E27 三层幂等键：确认层此前只有应用层 _event_posted 读时查重

内容（幂等）:
  - 清洗存量重复：event_type IN ('confirm','production_report') 且 doc_ref 非空，
    按 (tenant_id, task_id, event_type, doc_ref) 分组仅保留 rowid 最小一条
  - CREATE UNIQUE INDEX uq_task_events_confirm
      ON task_events(tenant_id, task_id, event_type, doc_ref)
      WHERE doc_ref IS NOT NULL AND event_type IN ('confirm', 'production_report')

回滚:
  - 仅 DROP INDEX；已清洗的重复行不回填（append-only 语义下重复结果行无业务含义）
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    all_index_names as _ms_all_index_names,
    has_table as _ms_has_table,
)

MIGRATION_NAME = 'v384__task_events_confirm_unique'

TABLE = 'task_events'
INDEX = 'uq_task_events_confirm'
INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s'
    '(tenant_id, task_id, event_type, doc_ref) '
    'WHERE doc_ref IS NOT NULL '
    "AND event_type IN ('confirm', 'production_report')"
    % (INDEX, TABLE))
_DUPLICATE_WHERE = (
    "event_type IN ('confirm', 'production_report') AND doc_ref IS NOT NULL")
DEDUPE_SQL = (
    'DELETE FROM %s WHERE %s AND id NOT IN ('
    'SELECT MIN(id) FROM %s WHERE %s '
    'GROUP BY tenant_id, task_id, event_type, doc_ref)'
    % (TABLE, _DUPLICATE_WHERE, TABLE, _DUPLICATE_WHERE))
DUPLICATE_COUNT_SQL = (
    'SELECT COUNT(*) FROM %s WHERE %s AND id NOT IN ('
    'SELECT MIN(id) FROM %s WHERE %s '
    'GROUP BY tenant_id, task_id, event_type, doc_ref)'
    % (TABLE, _DUPLICATE_WHERE, TABLE, _DUPLICATE_WHERE))


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return _ms_has_table(conn, name)


def _index_exists(conn, name) -> bool:
    return name in _ms_all_index_names(conn)


def migrate_conn(conn) -> bool:
    if not _table_exists(conn, TABLE):
        print('[%s] %s 不存在，请先执行 schema 同步'
              % (MIGRATION_NAME, TABLE))
        return False
    duplicates = conn.execute(DUPLICATE_COUNT_SQL).fetchone()[0]
    if duplicates:
        conn.execute(DEDUPE_SQL)
        print('[%s] 清洗存量重复结果行 %s 条' % (MIGRATION_NAME, duplicates))
    conn.execute(INDEX_DDL)
    print('[%s] 索引 %s 就绪（清洗 %s 条）'
          % (MIGRATION_NAME, INDEX, duplicates))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[%s] DB 不存在: %s' % (MIGRATION_NAME, db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        ok = migrate_conn(conn)
        if not ok:
            conn.rollback()
            return False
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    ok = True
    if not _table_exists(conn, TABLE):
        print('[%s verify] FAIL: %s 不存在' % (MIGRATION_NAME, TABLE))
        return False
    if not _index_exists(conn, INDEX):
        print('[%s verify] FAIL: 缺索引 %s' % (MIGRATION_NAME, INDEX))
        ok = False
    duplicates = conn.execute(DUPLICATE_COUNT_SQL).fetchone()[0]
    if duplicates:
        print('[%s verify] FAIL: 仍有重复结果行 %s 条'
              % (MIGRATION_NAME, duplicates))
        ok = False
    print('[%s verify]' % MIGRATION_NAME, 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[%s verify] FAIL: DB 不存在' % MIGRATION_NAME)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    conn.execute('DROP INDEX IF EXISTS %s' % INDEX)
    print('[%s rollback] 已删除索引 %s（不回填已清洗行）'
          % (MIGRATION_NAME, INDEX))
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s rollback] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description=MIGRATION_NAME)
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
