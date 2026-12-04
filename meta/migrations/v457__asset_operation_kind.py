# -*- coding: utf-8 -*-
"""[v457 2026-12-04] 资产作业纳入统一任务入口。

依据:
  - docs/specs/spec-unified-task-mobile-execution-2026-12-04.md §5.2 / §5.3 / §7.1 / §9 P1-1

内容:
  1. 注册枚举值 task_kind.asset_operation（第 14 值）。
  2. 注册枚举值 result_profile.asset_result（资产确认结果落点）。
  3. seed task_kind_profiles.asset_operation：无 WT、无库存事务、asset_result、
     允许手持执行（模板 asset_default）、不允许离线。
  4. 回填：已有 asset_tasks 的 tasks 若 task_kind 为空，写 asset_operation。

幂等:
  枚举值 / profile 行先查后用，重复执行不报错、不重复改数据。

回滚:
  删除本次注册的枚举值与 profile 行；把本次回填的 task_kind 恢复为空。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v457__asset_operation_kind'

ASSET_KIND = 'asset_operation'

ENUM_VALUES = (
    ('task_kind', 'asset_operation', '资产作业', 'Asset Operation', 14),
    ('result_profile', 'asset_result', '资产结果', 'Asset Result', 7),
)

PROFILE_SEED = {
    'kind': ASSET_KIND,
    'label': '资产作业',
    'category': 'move',
    'is_warehouse_task_required': 0,
    'transaction_profile': 'none',
    'stock_mode': 'any',
    'allowed_doc_ref_types': 'asset_task',
    'allowed_group_types': None,
    'result_profile': 'asset_result',
    'phase': 'P1',
    'is_enabled': 1,
    'is_mobile_enabled': 1,
    'mobile_profile': 'asset_default',
    'is_offline_allowed': 0,
}


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _upsert_profile(conn) -> None:
    columns = list(PROFILE_SEED)
    values = [PROFILE_SEED[c] for c in columns]
    if conn.execute(
            'SELECT 1 FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            (ASSET_KIND,)).fetchone():
        assignments = ', '.join('%s = ?' % c for c in columns if c != 'kind')
        conn.execute(
            'UPDATE task_kind_profiles SET %s WHERE tenant_id = 1 AND kind = ?'
            % assignments,
            [PROFILE_SEED[c] for c in columns if c != 'kind'] + [ASSET_KIND])
        print('    - [SEED] 更新 profile %s' % ASSET_KIND)
        return
    conn.execute(
        'INSERT INTO task_kind_profiles (%s, created_at, tenant_id) '
        'VALUES (%s, datetime(\'now\'), 1)'
        % (', '.join(columns), ', '.join('?' * len(columns))),
        values)
    print('    - [SEED] 新增 profile %s' % ASSET_KIND)


def _backfill_tasks(conn) -> int:
    if not (_table_exists(conn, 'tasks') and _table_exists(conn, 'asset_tasks')):
        print('    - [SKIP] tasks / asset_tasks 不存在，跳过回填')
        return 0
    cur = conn.execute(
        "UPDATE tasks SET task_kind = ? "
        "WHERE (task_kind IS NULL OR task_kind = '') "
        "AND EXISTS (SELECT 1 FROM asset_tasks WHERE asset_tasks.task_id = tasks.id)",
        (ASSET_KIND,))
    print('    - [BACKFILL] 资产任务回填 %s 行' % cur.rowcount)
    return cur.rowcount


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v457] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v457] enum_types / enum_values 不存在')
            return False
        if not _table_exists(conn, 'task_kind_profiles'):
            print('[v457] task_kind_profiles 不存在，请先执行 schema 同步')
            return False
        conn.execute('BEGIN IMMEDIATE')

        # 1. 枚举值（幂等）
        for type_id, code, name, name_en, sort_order in ENUM_VALUES:
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                    (type_id, code)).fetchone():
                print('    - [SKIP] 枚举值 %s.%s 已存在' % (type_id, code))
                continue
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, name, name_en, sort_order))
            print('    - [NEW] 枚举值 %s.%s' % (type_id, code))

        # 2. profile seed
        _upsert_profile(conn)

        # 3. 存量资产任务回填
        _backfill_tasks(conn)

        # 4. 校验：准入必须配模板
        bad = conn.execute(
            "SELECT kind FROM task_kind_profiles WHERE tenant_id = 1 "
            "AND kind = ? AND (is_mobile_enabled = 1 "
            "AND (mobile_profile IS NULL OR mobile_profile = 'none'))",
            (ASSET_KIND,)).fetchall()
        if bad:
            raise ValueError('asset_operation 允许手持但模板为 none')

        conn.commit()
        print('[v457] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v457] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v457 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, code, _n, _e, _s in ENUM_VALUES:
            if not conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                    (type_id, code)).fetchone():
                print('[v457 verify] FAIL: 枚举值缺失 %s.%s' % (type_id, code))
                ok = False
        row = conn.execute(
            'SELECT is_warehouse_task_required, transaction_profile, result_profile, '
            'is_mobile_enabled, mobile_profile, is_offline_allowed '
            'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            (ASSET_KIND,)).fetchone()
        expected = (0, 'none', 'asset_result', 1, 'asset_default', 0)
        if row != expected:
            print('[v457 verify] FAIL: profile seed 不符 %s' % (row,))
            ok = False
        if _table_exists(conn, 'tasks') and _table_exists(conn, 'asset_tasks'):
            missing = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE (task_kind IS NULL OR task_kind = '') "
                "AND EXISTS (SELECT 1 FROM asset_tasks WHERE asset_tasks.task_id = tasks.id)"
            ).fetchone()[0]
            if missing:
                print('[v457 verify] FAIL: 仍有 %s 条资产任务未回填' % missing)
                ok = False
        print('[v457 verify]', 'PASS' if ok else 'FAIL')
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
        conn.execute('DELETE FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
                     (ASSET_KIND,))
        for type_id, code, _n, _e, _s in ENUM_VALUES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id = ? AND code = ?',
                         (type_id, code))
        if _table_exists(conn, 'tasks') and _table_exists(conn, 'asset_tasks'):
            conn.execute(
                "UPDATE tasks SET task_kind = NULL WHERE task_kind = ? "
                "AND EXISTS (SELECT 1 FROM asset_tasks WHERE asset_tasks.task_id = tasks.id)",
                (ASSET_KIND,))
        conn.commit()
        print('[v457 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v457 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v457 资产作业纳入统一入口')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)