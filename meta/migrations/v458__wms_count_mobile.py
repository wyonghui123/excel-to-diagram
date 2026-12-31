# -*- coding: utf-8 -*-
"""[v458 2026-12-04] 盘点作业放开手持执行（T16 最小闭环）。

依据:
  - docs/specs/spec-unified-task-mobile-execution-2026-12-04.md §5.2 / §7.1 / §9 P1-2
  - docs/superpowers/plans/2026-12-03-rf-work-ui-execution-plan.md T16

内容:
  `wms_count` profile 由 `mobile_enabled=0` 放开为：
  `is_mobile_enabled=1` / `mobile_profile='count_default'` / `is_offline_allowed=1`。

幂等:
  只更新一行配置；重复执行结果一致。

回滚:
  恢复 `is_mobile_enabled=0` / `mobile_profile='none'` / `is_offline_allowed=0`。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v458__wms_count_mobile'

COUNT_KIND = 'wms_count'
RESULT_PROFILE = 'count_variance'
MOBILE_PROFILE = 'count_default'


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _column_exists(conn, table, column) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _set_mobile(conn, enabled, profile, offline) -> int:
    cur = conn.execute(
        'UPDATE task_kind_profiles SET is_mobile_enabled = ?, '
        'mobile_profile = ?, is_offline_allowed = ? '
        'WHERE tenant_id = 1 AND kind = ?',
        (enabled, profile, offline, COUNT_KIND))
    print('    - [UPDATE] %s -> mobile=%s profile=%s offline=%s (%s 行)'
          % (COUNT_KIND, enabled, profile, offline, cur.rowcount))
    return cur.rowcount


def migrate_conn(conn) -> bool:
    try:
        if not _table_exists(conn, 'task_kind_profiles'):
            print('[v458] task_kind_profiles 不存在，请先执行 schema 同步')
            return False
        for column in ('is_mobile_enabled', 'mobile_profile',
                       'is_offline_allowed'):
            if not _column_exists(conn, 'task_kind_profiles', column):
                print('[v458] 缺少列 %s，请先执行 v456' % column)
                return False
        row = conn.execute(
            'SELECT result_profile FROM task_kind_profiles '
            'WHERE tenant_id = 1 AND kind = ?', (COUNT_KIND,)).fetchone()
        if row is None:
            print('[v458] 未找到 %s profile，请先执行 v371' % COUNT_KIND)
            return False
        if (row[0] or '') != RESULT_PROFILE:
            print('[v458] %s result_profile 异常: %s' % (COUNT_KIND, row[0]))
            return False

        _set_mobile(conn, 1, MOBILE_PROFILE, 1)

        bad = conn.execute(
            "SELECT kind FROM task_kind_profiles WHERE tenant_id = 1 "
            "AND kind = ? AND (is_mobile_enabled = 1 "
            "AND (mobile_profile IS NULL OR mobile_profile = 'none'))",
            (COUNT_KIND,)).fetchall()
        if bad:
            raise ValueError('%s 允许手持但模板为 none' % COUNT_KIND)

        conn.commit()
        print('[v458] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v458] 失败: %s' % exc)
        return False


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v458] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    row = conn.execute(
        'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed, '
        'result_profile FROM task_kind_profiles '
        'WHERE tenant_id = 1 AND kind = ?', (COUNT_KIND,)).fetchone()
    expected = (1, MOBILE_PROFILE, 1, RESULT_PROFILE)
    ok = row == expected
    if not ok:
        print('[v458 verify] FAIL: profile 不符 %s' % (row,))
    print('[v458 verify]', 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v458 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        _set_mobile(conn, 0, 'none', 0)
        conn.commit()
        print('[v458 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v458 rollback] 失败: %s' % exc)
        return False


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v458 盘点放开手持执行')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)