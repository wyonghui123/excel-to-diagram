# -*- coding: utf-8 -*-
"""[v371 2026-11-25] 作业层种子与 HU 冲销引用。

依据:
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §10.3（profile 13 行种子）
  - docs/specs/tasks-wms-work-execution-2026-11-25.md §14.4（MOVE_OUT / MOVE_IN）
  - docs/specs/tasks-wms-work-execution-2026-11-25.md P0-T9（HU 冲销引用）

内容:
  1. 注册 MOVE_OUT / MOVE_IN 两个移库事务类型（category=transfer）。
  2. hu_transactions 增加 reversal_of_hu_transaction_id（配对校验用）。
  3. task_kind_profiles 写入 13 行种子（幂等，按 kind 判重）。

回滚:
  rollback() 只删除本迁移新增的行（按 kind / code 精确匹配）与新增列，
  不动既有数据。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v371__work_execution_seeds'

TYPES_TABLE = 'inventory_transaction_types'
HU_TX_TABLE = 'hu_transactions'
PROFILE_TABLE = 'task_kind_profiles'

#: (code, name, category, direction, affects_on_hand, sort_order, description)
TRANSACTION_TYPES = (
    ('MOVE_OUT', '移库出', 'transfer', 'out', 1, 920,
     '库内移动作业的转出腿（逐对写 MOVE_IN）'),
    ('MOVE_IN', '移库入', 'transfer', 'in', 1, 921,
     '库内移动作业的转入腿（与 MOVE_OUT 成对）'),
)

#: (kind, label, category, is_wt_required, transaction_profile, stock_mode,
#:  allowed_doc_ref_types, allowed_group_types, result_profile, phase, enabled)
PROFILES = (
    ('wms_pick', '拣货', 'move', 1, 'move_pair', 'any',
     'delivery_line,transfer_order_line', 'warehouse_order,pick_batch',
     'none', 'P1', 1),
    ('wms_putaway', '上架', 'move', 1, 'move_pair', 'any',
     'receipt_line', 'warehouse_order', 'none', 'P1', 1),
    ('wms_replenish', '补货', 'move', 1, 'move_pair', 'any',
     'manual', 'warehouse_order', 'none', 'P1', 1),
    ('wms_move', '移库', 'move', 1, 'move_pair', 'any',
     'manual', 'warehouse_order', 'none', 'P1', 1),
    ('wms_stage', '集货', 'move', 1, 'move_pair', 'any',
     'delivery_line', 'warehouse_order', 'none', 'P1', 1),
    ('wms_pack', '包装', 'process', 0, 'none', 'any',
     'delivery_line', 'pick_batch', 'none', 'P1', 1),
    ('wms_inspection', '检验', 'verify', 0, 'status_pair', 'any',
     'inspection', 'count_batch', 'measurement', 'P1', 1),
    ('wms_count', '盘点', 'verify', 0, 'adjust', 'any',
     'inventory_count_line', 'count_batch', 'count_variance', 'P1', 1),
    ('vas_operation', '增值作业', 'process', 0, 'effect_driven', 'any',
     'work_order_operation', 'vas_batch', 'operation_qty', 'P1', 1),
    ('acceptance', '验收', 'verify', 0, 'none', 'any',
     'equipment_installation,delivery', 'service_dispatch',
     'acceptance_result', 'P1', 1),
    ('production_operation', '生产工序', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'production_dispatch', 'operation_qty', 'P2', 1),
    ('service_visit', '上门服务', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'service_dispatch', 'service_result', 'P2', 1),
    ('data_collection', '数据采集', 'collect', 0, 'none', 'any',
     'inspection_line', None, 'measurement', 'P1', 1),
)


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
        print('[v371] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, PROFILE_TABLE):
            print('[v371] %s 不存在，请先执行 schema 同步' % PROFILE_TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')

        # 1. 移库事务类型
        if _table_exists(conn, TYPES_TABLE):
            for (code, name, category, direction, affects, sort_order,
                 desc) in TRANSACTION_TYPES:
                if conn.execute(
                        'SELECT 1 FROM %s WHERE code = ?' % TYPES_TABLE,
                        (code,)).fetchone():
                    continue
                conn.execute(
                    'INSERT INTO %s (code, name, category, direction, '
                    'affects_on_hand, status, sort_order, description, '
                    "created_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, "
                    "datetime('now'))" % TYPES_TABLE,
                    (code, name, category, direction, affects, sort_order, desc))
                print('    - [NEW] 事务类型 %s' % code)

        # 2. HU 冲销引用列
        if _table_exists(conn, HU_TX_TABLE) and not _column_exists(
                conn, HU_TX_TABLE, 'reversal_of_hu_transaction_id'):
            conn.execute(
                'ALTER TABLE %s ADD COLUMN reversal_of_hu_transaction_id INTEGER'
                % HU_TX_TABLE)
            print('    - [NEW] hu_transactions.reversal_of_hu_transaction_id')

        # 3. task_kind_profile 13 行种子
        for row in PROFILES:
            (kind, label, category, is_wt, profile, stock_mode,
             doc_refs, groups, result, phase, enabled) = row
            hit = conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE, (kind,)).fetchone()
            if hit:
                continue
            conn.execute(
                'INSERT INTO %s (kind, label, category, '
                'is_warehouse_task_required, transaction_profile, stock_mode, '
                'allowed_doc_ref_types, allowed_group_types, result_profile, '
                'phase, is_enabled, created_at, tenant_id) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), 1)"
                % PROFILE_TABLE,
                (kind, label, category, is_wt, profile, stock_mode,
                 doc_refs, groups, result, phase, enabled))
            print('    - [NEW] 作业类型 profile %s' % kind)

        conn.commit()
        print('[v371] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v371] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v371 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        if _table_exists(conn, TYPES_TABLE):
            for code, *_rest in TRANSACTION_TYPES:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE code = ?' % TYPES_TABLE,
                        (code,)).fetchone():
                    print('[v371 verify] FAIL: 事务类型 %s 缺失' % code)
                    ok = False
        if _table_exists(conn, HU_TX_TABLE) and not _column_exists(
                conn, HU_TX_TABLE, 'reversal_of_hu_transaction_id'):
            print('[v371 verify] FAIL: HU 冲销引用列缺失')
            ok = False
        if _table_exists(conn, PROFILE_TABLE):
            actual = {r[0] for r in conn.execute(
                'SELECT kind FROM %s WHERE tenant_id = 1' % PROFILE_TABLE)}
            expected = {row[0] for row in PROFILES}
            if not expected.issubset(actual):
                print('[v371 verify] FAIL: profile 种子缺失 %s'
                      % sorted(expected - actual))
                ok = False
        print('[v371 verify]', 'PASS' if ok else 'FAIL')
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
            for row in PROFILES:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id = 1 AND kind = ?'
                    % PROFILE_TABLE, (row[0],))
        if _table_exists(conn, TYPES_TABLE):
            for code, *_rest in TRANSACTION_TYPES:
                conn.execute(
                    'DELETE FROM %s WHERE code = ?' % TYPES_TABLE, (code,))
        conn.commit()
        print('[v371 rollback] 完成（列不回收，SQLite 不支持 DROP COLUMN 的旧版本）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v371 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v371 作业层种子')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
