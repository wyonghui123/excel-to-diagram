# -*- coding: utf-8 -*-
"""[v366 2026-11-25] employee_shift_assignments.work_center_id → resource_group_id。

依据: docs/specs/spec-mes-masterdata-2026-11-24.md §18 XD-1 + §22 LINT-3
（全库禁止 work_center_id，统一 resource_group_id）。

说明:
  · SQLite 3.25+ 的 RENAME COLUMN 会自动改写索引与 FK 定义，无需重建表。
  · 幂等：旧列不存在 / 新列已存在 ⇒ 跳过。
  · 回滚：新列存在且旧列不存在 ⇒ 反向改名。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v366__employee_shift_resource_group'
TABLE = 'employee_shift_assignments'
OLD_COLUMN = 'work_center_id'
NEW_COLUMN = 'resource_group_id'


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _rename(conn: sqlite3.Connection, old: str, new: str) -> bool:
    columns = _columns(conn, TABLE)
    if old not in columns:
        print('  - [SKIP] %s.%s 不存在' % (TABLE, old))
        return False
    if new in columns:
        print('  - [SKIP] %s.%s 已存在' % (TABLE, new))
        return False
    conn.execute('ALTER TABLE %s RENAME COLUMN %s TO %s' % (TABLE, old, new))
    print('  - [RENAME] %s.%s → %s' % (TABLE, old, new))
    return True


def migrate(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v366] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[v366] 表 %s 不存在，跳过' % TABLE)
            return True
        conn.execute('BEGIN IMMEDIATE')
        _rename(conn, OLD_COLUMN, NEW_COLUMN)
        conn.commit()
        print('[v366] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v366] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v366 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, TABLE):
            print('[v366 verify] FAIL: 缺表 %s' % TABLE)
            return False
        columns = _columns(conn, TABLE)
        ok = NEW_COLUMN in columns and OLD_COLUMN not in columns
        print('[v366 verify]', 'PASS' if ok else 'FAIL', sorted(columns))
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v366 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[v366 rollback] 表不存在，跳过')
            return True
        conn.execute('BEGIN IMMEDIATE')
        _rename(conn, NEW_COLUMN, OLD_COLUMN)
        conn.commit()
        print('[v366 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v366 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v366 员工排班资源组字段改名')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
