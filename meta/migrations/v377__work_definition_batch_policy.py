# -*- coding: utf-8 -*-
"""[v377 2026-11-26] `work_definitions.batch_policy`（D1）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §1.2 / §1.5

口径:
  · 新列默认 `own_each`；创建生产任务时快照到 `production_tasks.batch_policy`。
  · 幂等：列已存在则跳过；不改既有行取值（DEFAULT 生效）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v377__work_definition_batch_policy'
TABLE = 'work_definitions'
COLUMN = 'batch_policy'
DEFAULT = 'own_each'


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _column_exists(conn, table, column) -> bool:
    return any(row[1] == column for row in conn.execute(
        'PRAGMA table_info(%s)' % table))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v377] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[v377] %s 不存在' % TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')
        if _column_exists(conn, TABLE, COLUMN):
            print('[v377] 列已存在，跳过')
        else:
            conn.execute(
                "ALTER TABLE %s ADD COLUMN %s VARCHAR(20) NOT NULL "
                "DEFAULT '%s'" % (TABLE, COLUMN, DEFAULT))
            print('    - [NEW] %s.%s' % (TABLE, COLUMN))
        conn.commit()
        print('[v377] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v377] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v377 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _column_exists(conn, TABLE, COLUMN)
        print('[v377 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """SQLite 不支持 DROP COLUMN 的旧版本：仅清空取值，不回收列。"""
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _column_exists(conn, TABLE, COLUMN):
            conn.execute("UPDATE %s SET %s = '%s'" % (TABLE, COLUMN, DEFAULT))
        conn.commit()
        print('[v377 rollback] 完成（列不回收）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v377 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v377 作业定义批次策略列')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
