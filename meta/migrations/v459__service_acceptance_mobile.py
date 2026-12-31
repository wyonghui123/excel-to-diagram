# -*- coding: utf-8 -*-
"""[v459 2026-12-04] 验收 / 上门服务放开手持执行（P2 最小闭环）。

依据:
  - docs/specs/spec-service-acceptance-mobile-execution-2026-12-04.md §0-2 / §4.1 / P2-1

内容:
  `acceptance`     : mobile=1, mobile_profile='acceptance_default', offline=0
  `service_visit`  : mobile=1, mobile_profile='service_default',    offline=0
  只改终端元数据，不动 result_profile / transaction_profile。

幂等:
  只更新两行配置；重复执行结果一致。

回滚:
  恢复 `is_mobile_enabled=0` / `mobile_profile='none'` / `is_offline_allowed=0`。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v459__service_acceptance_mobile'

#: kind -> (result_profile, mobile_profile)
TARGETS = {
    'acceptance': ('acceptance_result', 'acceptance_default'),
    'service_visit': ('service_result', 'service_default'),
}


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


def _set_mobile(conn, kind, enabled, profile, offline) -> int:
    cur = conn.execute(
        'UPDATE task_kind_profiles SET is_mobile_enabled = ?, '
        'mobile_profile = ?, is_offline_allowed = ? '
        'WHERE tenant_id = 1 AND kind = ?',
        (enabled, profile, offline, kind))
    print('    - [UPDATE] %s -> mobile=%s profile=%s offline=%s (%s 行)'
          % (kind, enabled, profile, offline, cur.rowcount))
    return cur.rowcount


def migrate_conn(conn) -> bool:
    try:
        if not _table_exists(conn, 'task_kind_profiles'):
            print('[v459] task_kind_profiles 不存在，请先执行 schema 同步')
            return False
        for column in ('is_mobile_enabled', 'mobile_profile',
                       'is_offline_allowed'):
            if not _column_exists(conn, 'task_kind_profiles', column):
                print('[v459] 缺少列 %s，请先执行 v456' % column)
                return False
        for kind, (result_profile, _) in TARGETS.items():
            row = conn.execute(
                'SELECT result_profile FROM task_kind_profiles '
                'WHERE tenant_id = 1 AND kind = ?', (kind,)).fetchone()
            if row is None:
                print('[v459] 未找到 %s profile，请先执行 v371' % kind)
                return False
            if (row[0] or '') != result_profile:
                print('[v459] %s result_profile 异常: %s' % (kind, row[0]))
                return False

        for kind, (_, mobile_profile) in TARGETS.items():
            _set_mobile(conn, kind, 1, mobile_profile, 0)

        for kind in TARGETS:
            bad = conn.execute(
                "SELECT kind FROM task_kind_profiles WHERE tenant_id = 1 "
                "AND kind = ? AND (is_mobile_enabled = 1 "
                "AND (mobile_profile IS NULL OR mobile_profile = 'none'))",
                (kind,)).fetchall()
            if bad:
                raise ValueError('%s 允许手持但模板为 none' % kind)

        conn.commit()
        print('[v459] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v459] 失败: %s' % exc)
        return False


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v459] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    ok = True
    for kind, (result_profile, mobile_profile) in TARGETS.items():
        row = conn.execute(
            'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed, '
            'result_profile FROM task_kind_profiles '
            'WHERE tenant_id = 1 AND kind = ?', (kind,)).fetchone()
        expected = (1, mobile_profile, 0, result_profile)
        if row != expected:
            ok = False
            print('[v459 verify] FAIL: %s profile 不符 %s' % (kind, row))
    print('[v459 verify]', 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v459 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        for kind in TARGETS:
            _set_mobile(conn, kind, 0, 'none', 0)
        conn.commit()
        print('[v459 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v459 rollback] 失败: %s' % exc)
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

    parser = argparse.ArgumentParser(description='v459 验收/服务放开手持执行')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)