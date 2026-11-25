# -*- coding: utf-8 -*-
"""[v368 2026-11-25] 作业层枚举注册（派工包 / 异常 / 波次）。

依据:
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.3 / §2.4 / §2.5
  docs/specs/tasks-wms-work-execution-2026-11-25.md A2 / A3 / A5

幂等: 类型 / 值先查后用；重复执行打印 [SKIP]。
回滚: 只删本次新建类型及其值。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v368__work_execution_enums'

ENUM_TYPES = (
    ('task_group_type', '派工包类型', 'task_group.group_type 受控枚举',
     (('warehouse_order', '仓单', 'Warehouse Order'),
      ('pick_batch', '拣货批次', 'Pick Batch'),
      ('count_batch', '盘点批次', 'Count Batch'),
      ('production_dispatch', '生产派工', 'Production Dispatch'),
      ('vas_batch', '增值批次', 'VAS Batch'),
      ('transport_trip', '运输趟次', 'Transport Trip'),
      ('load_batch', '装车批次', 'Load Batch'))),

    ('task_group_status', '派工包状态', 'task_group.status 状态机枚举',
     (('draft', '草稿', 'Draft'),
      ('released', '已发布', 'Released'),
      ('assigned', '已派工', 'Assigned'),
      ('in_progress', '执行中', 'In Progress'),
      ('closed', '已关闭', 'Closed'),
      ('cancelled', '已取消', 'Cancelled'))),

    ('executor_type', '执行主体类型', '组级/任务级执行人类型',
     (('user', '人员', 'User'),
      ('team', '班组', 'Team'),
      ('device', '设备', 'Device'))),

    ('exception_type', '作业异常类型', 'task_exception.exception_type 受控枚举',
     (('short_pick', '短拣', 'Short Pick'),
      ('damage', '破损', 'Damage'),
      ('wrong_item', '错料', 'Wrong Item'),
      ('empty_location', '空库位', 'Empty Location'),
      ('qty_mismatch', '数量不符', 'Quantity Mismatch'),
      ('hu_mismatch', '容器不符', 'HU Mismatch'),
      ('other', '其他', 'Other'))),

    ('exception_status', '作业异常状态', 'task_exception.status 状态机枚举',
     (('open', '待处置', 'Open'),
      ('escalated', '已升级', 'Escalated'),
      ('resolved', '已解决', 'Resolved'),
      ('cancelled', '已取消', 'Cancelled'))),

    ('exception_resolution', '异常处置方式', 'task_exception.resolution 受控枚举',
     (('reallocate', '改派', 'Reallocate'),
      ('adjust', '调整', 'Adjust'),
      ('reserve_release', '释放预留', 'Release Reservation'),
      ('return_to_stock', '回库', 'Return to Stock'),
      ('manual_review', '人工复核', 'Manual Review'),
      ('escalate_case', '升级案', 'Escalate to Case'))),

    ('wave_status', '波次状态', 'wave.status 状态机枚举',
     (('draft', '草稿', 'Draft'),
      ('released', '已发布', 'Released'),
      ('in_progress', '执行中', 'In Progress'),
      ('closed', '已关闭', 'Closed'),
      ('cancelled', '已取消', 'Cancelled'))),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _ensure_type(conn, type_id, type_name, description) -> None:
    if conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
        print('    - [SKIP] 枚举类型 %s' % type_id)
        return
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability, dimension_schema, "
        "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
        "datetime('now'))",
        (type_id, type_name, description),
    )
    print('    - [NEW] 枚举类型 %s' % type_id)


def _ensure_values(conn, type_id, values) -> None:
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


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v368] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v368] enum_types / enum_values 不存在')
            return False
        print('[v368] 注册作业层枚举')
        conn.execute('BEGIN IMMEDIATE')
        for type_id, type_name, description, values in ENUM_TYPES:
            _ensure_type(conn, type_id, type_name, description)
            _ensure_values(conn, type_id, values)
        conn.commit()
        print('[v368] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v368] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v368 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, _n, _d, values in ENUM_TYPES:
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
                print('[v368 verify] FAIL: 缺枚举类型 %s' % type_id)
                ok = False
                continue
            actual = {r[0] for r in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            expected = {c for c, _x, _y in values}
            if actual != expected:
                print('[v368 verify] FAIL: %s 值不一致 %s' % (type_id, sorted(expected ^ actual)))
                ok = False
        print('[v368 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v368 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for type_id, _n, _d, _v in ENUM_TYPES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
        conn.commit()
        print('[v368 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v368 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v368 作业层枚举注册')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
