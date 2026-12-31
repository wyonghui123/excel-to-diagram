# -*- coding: utf-8 -*-
"""[v460 2026-12-05] 上门服务允许离线确认 + 离线时效元数据（P2-5）。

依据:
  - docs/specs/spec-service-acceptance-mobile-execution-2026-12-04.md §4.7.1

内容:
  - 新增列 `offline_ttl_minutes`（默认 4320 = 72h，仅 is_offline_allowed=1 生效）
  - `service_visit` : is_offline_allowed=1, offline_ttl_minutes=4320
  - 其余 kind      : is_offline_allowed=0, offline_ttl_minutes=4320（不生效）

幂等:
  列已存在则跳过 ALTER；配置按 kind 重复写入结果一致。

回滚:
  恢复所有 kind 的 is_offline_allowed=0（保留列与时效值）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v460__service_visit_offline'

OFFLINE_TTL_MINUTES = 4320
OFFLINE_KINDS = ('service_visit',)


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


def _set_offline(conn, kind, allowed, ttl) -> int:
    cur = conn.execute(
        'UPDATE task_kind_profiles SET is_offline_allowed = ?, '
        'offline_ttl_minutes = ? WHERE tenant_id = 1 AND kind = ?',
        (allowed, ttl, kind))
    print('    - [UPDATE] %s -> offline=%s ttl=%s (%s 行)'
          % (kind, allowed, ttl, cur.rowcount))
    return cur.rowcount


def migrate_conn(conn) -> bool:
    try:
        if not _table_exists(conn, 'task_kind_profiles'):
            print('[v460] task_kind_profiles 不存在，请先执行 schema 同步')
            return False
        for column in ('is_offline_allowed',):
            if not _column_exists(conn, 'task_kind_profiles', column):
                print('[v460] 缺少列 %s，请先执行 v456' % column)
                return False
        row = conn.execute(
            'SELECT result_profile FROM task_kind_profiles '
            'WHERE tenant_id = 1 AND kind = ?', ('service_visit',)).fetchone()
        if row is None:
            print('[v460] 未找到 service_visit profile，请先执行 v371')
            return False
        if (row[0] or '') != 'service_result':
            print('[v460] service_visit result_profile 异常: %s' % row[0])
            return False
        acceptance = conn.execute(
            'SELECT is_offline_allowed FROM task_kind_profiles '
            'WHERE tenant_id = 1 AND kind = ?', ('acceptance',)).fetchone()
        if acceptance is not None and int(acceptance[0] or 0) != 0:
            print('[v460] 前置断言失败：acceptance 不应允许离线')
            return False

        if not _column_exists(conn, 'task_kind_profiles',
                              'offline_ttl_minutes'):
            conn.execute(
                'ALTER TABLE task_kind_profiles ADD COLUMN '
                'offline_ttl_minutes INTEGER NOT NULL DEFAULT %d'
                % OFFLINE_TTL_MINUTES)
            print('    - [ALTER] 新增 offline_ttl_minutes')

        for kind in _all_kinds(conn):
            _set_offline(conn, kind, 0, OFFLINE_TTL_MINUTES)
        for kind in OFFLINE_KINDS:
            _set_offline(conn, kind, 1, OFFLINE_TTL_MINUTES)

        conn.commit()
        print('[v460] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v460] 失败: %s' % exc)
        return False


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v460] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def _all_kinds(conn):
    return [row[0] for row in conn.execute(
        'SELECT kind FROM task_kind_profiles WHERE tenant_id = 1')]


def verify_conn(conn) -> bool:
    if not _column_exists(conn, 'task_kind_profiles',
                          'offline_ttl_minutes'):
        print('[v460 verify] FAIL: 缺少 offline_ttl_minutes 列')
        return False
    ok = True
    bad_ttl = conn.execute(
        'SELECT kind, offline_ttl_minutes FROM task_kind_profiles '
        'WHERE tenant_id = 1 AND offline_ttl_minutes != ?',
        (OFFLINE_TTL_MINUTES,)).fetchall()
    if bad_ttl:
        ok = False
        print('[v460 verify] FAIL: 时效不符 %s' % (bad_ttl,))
    rows = dict(conn.execute(
        'SELECT kind, is_offline_allowed FROM task_kind_profiles '
        'WHERE tenant_id = 1').fetchall())
    for kind, allowed in rows.items():
        expected = 1 if kind in OFFLINE_KINDS else 0
        if int(allowed or 0) != expected:
            ok = False
            print('[v460 verify] FAIL: %s offline=%s 期望 %s'
                  % (kind, allowed, expected))
    print('[v460 verify]', 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v460 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        conn.execute(
            'UPDATE task_kind_profiles SET is_offline_allowed = 0 '
            'WHERE tenant_id = 1')
        conn.commit()
        print('[v460 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v460 rollback] 失败: %s' % exc)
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

    parser = argparse.ArgumentParser(description='v460 上门服务离线确认')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)