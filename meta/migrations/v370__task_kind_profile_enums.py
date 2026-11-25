# -*- coding: utf-8 -*-
"""[v370 2026-11-25] 作业类型配置枚举注册。

依据: docs/specs/spec-wms-work-execution-impl-2026-11-23.md §10.3
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v370__task_kind_profile_enums'

ENUM_TYPES = (
    ('task_kind_category', '作业类型分类', 'task_kind_profile.category',
     (('move', '移动', 'Move'), ('process', '处理', 'Process'),
      ('verify', '校验', 'Verify'), ('collect', '采集', 'Collect'))),

    ('transaction_profile', '事务模式', 'task_kind_profile.transaction_profile',
     (('move_pair', '移动对', 'Move Pair'),
      ('location_event', '位置事件', 'Location Event'),
      ('status_pair', '状态对', 'Status Pair'),
      ('adjust', '调整', 'Adjust'),
      ('wo_pair', '工单对', 'WO Pair'),
      ('effect_driven', '结果驱动', 'Effect Driven'),
      ('none', '无事务', 'None'))),

    ('stock_mode', '库存形态模式', 'task_kind_profile.stock_mode',
     (('hu', '整容器', 'HU'), ('loose', '散货', 'Loose'), ('any', '按需', 'Any'))),

    ('result_profile', '结果落点', 'task_kind_profile.result_profile',
     (('none', '无', 'None'),
      ('measurement', '检验测量', 'Measurement'),
      ('count_variance', '盘点差异', 'Count Variance'),
      ('operation_qty', '工序数量', 'Operation Quantity'),
      ('acceptance_result', '验收结论', 'Acceptance Result'),
      ('service_result', '服务结果', 'Service Result'))),
)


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
        print('[v370] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v370] enum_types / enum_values 不存在')
            return False
        conn.execute('BEGIN IMMEDIATE')
        for type_id, type_name, description, values in ENUM_TYPES:
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
                conn.execute(
                    "INSERT INTO enum_types (id, name, category, mutability, "
                    "dimension_schema, description, created_at) VALUES "
                    "(?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                    (type_id, type_name, description),
                )
                print('    - [NEW] 枚举类型 %s' % type_id)
            for sort_order, (code, name, name_en) in enumerate(values, start=1):
                if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code),
                ).fetchone():
                    continue
                conn.execute(
                    "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                    "sort_order, is_active, is_system, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                    (type_id, code, name, name_en, sort_order),
                )
                print('    - [NEW] 枚举值 %s.%s' % (type_id, code))
        conn.commit()
        print('[v370] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v370] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v370 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, _n, _d, values in ENUM_TYPES:
            actual = {r[0] for r in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            expected = {c for c, _x, _y in values}
            if actual != expected:
                print('[v370 verify] FAIL: %s 值不一致' % type_id)
                ok = False
        print('[v370 verify]', 'PASS' if ok else 'FAIL')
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
        for type_id, _n, _d, _v in ENUM_TYPES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
        conn.commit()
        print('[v370 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v370 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v370 作业类型配置枚举')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
