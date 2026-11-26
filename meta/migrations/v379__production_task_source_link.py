# -*- coding: utf-8 -*-
"""[v379 2026-11-26] `production_tasks.source_task_id`（返工来源回链）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md（R9）
      行业基线: SAP 次返工用 CO07 返工单引用原单；D365 用返工订单引用原生产订单。

口径:
  · 仅返工场景使用；源任务必须有返工/返修数量（服务校验）。
  · 幂等：列已存在则跳过；历史行保持 NULL。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v379__production_task_source_link'
TABLE = 'production_tasks'
COLUMN = 'source_task_id'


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
        print('[v379] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[v379] %s 不存在（先执行 v376-v378/sync_schema）' % TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')
        if _column_exists(conn, TABLE, COLUMN):
            print('[v379] 列已存在，跳过')
        else:
            conn.execute('ALTER TABLE %s ADD COLUMN %s INTEGER' % (TABLE, COLUMN))
            print('    - [NEW] %s.%s' % (TABLE, COLUMN))
        conn.commit()
        print('[v379] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v379] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v379 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _column_exists(conn, TABLE, COLUMN)
        print('[v379 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """SQLite 旧版本不支持 DROP COLUMN：仅清空取值。"""
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _column_exists(conn, TABLE, COLUMN):
            conn.execute('UPDATE %s SET %s = NULL' % (TABLE, COLUMN))
        conn.commit()
        print('[v379 rollback] 完成（列不回收）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v379 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v379 生产任务返工来源列')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
