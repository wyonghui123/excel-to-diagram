# -*- coding: utf-8 -*-
"""[v382 2026-11-27] wms_pack 结果落点由 none 迁为 pack。

依据:
  - docs/specs/spec-wms-pack-spec-2026-11-26.md §5.1（装箱服务设计）
  - SOT-E14（只查配置不判 kind）：装箱经 result_profile='pack' 分发，
    确认入口读 `task.inputs.pack_spec_id`（空 = 无装箱，保持 none 行为）。

内容:
  - `task_kind_profiles` 中 `kind='wms_pack'` 的 `result_profile` none → pack。

回滚:
  rollback() 把 result_profile 由 pack 回改为 none（仅本迁移改过的行）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v382__wms_pack_result_profile'

PROFILE_TABLE = 'task_kind_profiles'
KIND = 'wms_pack'
NEW_RESULT = 'pack'
OLD_RESULT = 'none'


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
        print('[%s] DB 不存在: %s' % (MIGRATION_NAME, db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, PROFILE_TABLE):
            print('[%s] %s 不存在，请先执行 schema 同步'
                  % (MIGRATION_NAME, PROFILE_TABLE))
            return False
        conn.execute('BEGIN IMMEDIATE')
        cursor = conn.execute(
            'UPDATE %s SET result_profile = ? '
            'WHERE tenant_id = 1 AND kind = ? AND result_profile = ?'
            % PROFILE_TABLE, (NEW_RESULT, KIND, OLD_RESULT))
        print('[%s] wms_pack result_profile none -> pack (%s 行)'
              % (MIGRATION_NAME, cursor.rowcount))
        conn.commit()
        print('[%s] 完成' % MIGRATION_NAME)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[%s verify] FAIL: DB 不存在' % MIGRATION_NAME)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        if _table_exists(conn, PROFILE_TABLE):
            rows = conn.execute(
                'SELECT result_profile FROM %s WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE, (KIND,)).fetchall()
            if not rows or rows[0][0] != NEW_RESULT:
                print('[%s verify] FAIL: wms_pack result_profile 非 %s'
                      % (MIGRATION_NAME, NEW_RESULT))
                ok = False
        print('[%s verify]' % MIGRATION_NAME, 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _table_exists(conn, PROFILE_TABLE):
            conn.execute(
                'UPDATE %s SET result_profile = ? '
                'WHERE tenant_id = 1 AND kind = ? AND result_profile = ?'
                % PROFILE_TABLE, (OLD_RESULT, KIND, NEW_RESULT))
        conn.commit()
        print('[%s rollback] wms_pack result_profile 回改 none' % MIGRATION_NAME)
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
