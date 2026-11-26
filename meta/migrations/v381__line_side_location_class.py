# -*- coding: utf-8 -*-
"""[v381 2026-11-26] 线边库位分类种子（倒冲前置）。

依据:
  - docs/specs/tasks-wms-work-execution-2026-11-25.md §14.9-10
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md D2 倒冲

内容:
  · 插入平台模板库位分类 `LINE_SIDE`（org_id 为空，任意组织可引用）：
    `stocking_role='line_side'` 且 `is_staging=1`。
  · 生产报工倒冲据此校验 `line_side_location_id`（服务层
    `ProductionReportingService._assert_line_side_location`）。

幂等:
  按 code 查重；已存在则跳过，不改用户已有分类。

回滚:
  仅删除本迁移创建的平台模板行（code=LINE_SIDE 且 org_id IS NULL）。
"""
import sqlite3
import sys
from pathlib import Path

TABLE = 'location_classes'
CLASS_CODE = 'LINE_SIDE'
CLASS_NAME = '线边库位'


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v381] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[v381] %s 不存在，跳过' % TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute(
                'SELECT 1 FROM %s WHERE code = ?' % TABLE,
                (CLASS_CODE,)).fetchone():
            print('    - [SKIP] 库位分类已存在: %s' % CLASS_CODE)
        else:
            conn.execute(
                'INSERT INTO %s (code, name, org_id, stocking_role, '
                'is_staging, hu_policy, allow_negative, status, created_at) '
                "VALUES (?, ?, NULL, 'line_side', 1, 'optional', 0, 'active', "
                "datetime('now'))" % TABLE,
                (CLASS_CODE, CLASS_NAME))
            print('    - [NEW] 库位分类 %s（line_side）' % CLASS_CODE)
        conn.commit()
        print('[v381] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v381] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v381 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        row = conn.execute(
            'SELECT stocking_role, is_staging, status FROM %s '
            'WHERE code = ?' % TABLE, (CLASS_CODE,)).fetchone() \
            if _table_exists(conn, TABLE) else None
        ok = bool(row) and row[0] == 'line_side' and int(row[1] or 0) == 1 \
            and row[2] == 'active'
        print('[v381 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, TABLE):
            print('[v381 rollback] 表不存在，跳过')
            return True
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            'DELETE FROM %s WHERE code = ? AND org_id IS NULL' % TABLE,
            (CLASS_CODE,))
        conn.commit()
        print('[v381 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v381 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v381 线边库位分类种子')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
