# -*- coding: utf-8 -*-
"""[v378 2026-11-26] P2 作业类型 profile 启用（D3 production/service）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §1.5

口径:
  · `production_operation` / `service_visit` 由 v371 播种；本迁移只做幂等保障：
    缺行则补插，`is_enabled` 归 1；**不改**枚举值、不改 `phase`（保持 P2）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v378__production_profile_enable'
PROFILE_TABLE = 'task_kind_profiles'

#: (kind, label, category, is_wt, transaction_profile, stock_mode,
#:  allowed_doc_ref_types, allowed_group_types, result_profile, phase)
PROFILES = (
    ('production_operation', '生产工序', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'production_dispatch', 'operation_qty', 'P2'),
    ('service_visit', '上门服务', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'service_dispatch', 'service_result', 'P2'),
)


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v378] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, PROFILE_TABLE):
            print('[v378] %s 不存在' % PROFILE_TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')
        for row in PROFILES:
            (kind, label, category, is_wt, profile, stock_mode,
             doc_refs, groups, result, phase) = row
            hit = conn.execute(
                'SELECT id, is_enabled FROM %s WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE, (kind,)).fetchone()
            if hit:
                if not hit[1]:
                    conn.execute(
                        'UPDATE %s SET is_enabled = 1 WHERE id = ?'
                        % PROFILE_TABLE, (hit[0],))
                    print('    - [ENABLE] %s' % kind)
                continue
            conn.execute(
                'INSERT INTO %s (kind, label, category, '
                'is_warehouse_task_required, transaction_profile, stock_mode, '
                'allowed_doc_ref_types, allowed_group_types, result_profile, '
                'phase, is_enabled, created_at, tenant_id) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, datetime('now'), 1)"
                % PROFILE_TABLE,
                (kind, label, category, is_wt, profile, stock_mode, doc_refs,
                 groups, result, phase))
            print('    - [NEW] profile %s' % kind)
        conn.commit()
        print('[v378] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v378] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v378 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for kind, *_rest in PROFILES:
            row = conn.execute(
                'SELECT is_enabled FROM %s WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE, (kind,)).fetchone()
            if not row or not row[0]:
                print('[v378 verify] FAIL: %s 未启用' % kind)
                ok = False
        print('[v378 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """只停用（不删行），避免删掉被其他数据引用的配置。"""
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for kind, *_rest in PROFILES:
            conn.execute(
                'UPDATE %s SET is_enabled = 0 WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE, (kind,))
        conn.commit()
        print('[v378 rollback] 完成（停用不删行）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v378 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v378 P2 作业类型 profile 启用')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
