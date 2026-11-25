# -*- coding: utf-8 -*-
"""[v367 2026-11-25] 作业层 task.task_kind 枚举注册。

依据:
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.1
  docs/specs/tasks-wms-work-execution-2026-11-25.md A1 / §14.1

内容:
  · 新建枚举类型 task_kind（13 值，与 task.yaml 的 enum_values 一致）。

幂等:
  类型 / 值均先查后用，重复执行打印 [SKIP]。

回滚:
  删除本次新建类型及其值。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v367__work_execution_task_kind_enum'

ENUM_TYPES = (
    ('task_kind', '作业动作类型', '作业层 task.task_kind 受控枚举（13 值）',
     (('wms_pick', '拣货', 'Pick'),
      ('wms_putaway', '上架', 'Putaway'),
      ('wms_replenish', '补货', 'Replenishment'),
      ('wms_move', '移库', 'Move'),
      ('wms_stage', '集货', 'Staging'),
      ('wms_pack', '包装', 'Pack'),
      ('production_operation', '生产工序', 'Production Operation'),
      ('vas_operation', '增值作业', 'Value-Added Service'),
      ('wms_inspection', '检验', 'Inspection'),
      ('wms_count', '盘点', 'Count'),
      ('acceptance', '验收', 'Acceptance'),
      ('data_collection', '数据采集', 'Data Collection'),
      ('service_visit', '上门服务', 'Service Visit'))),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _ensure_type(conn: sqlite3.Connection, type_id: str, type_name: str,
                 description: str) -> bool:
    if conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
        print('    - [SKIP] 枚举类型 %s 已存在' % type_id)
        return False
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability, dimension_schema, "
        "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
        "datetime('now'))",
        (type_id, type_name, description),
    )
    print('    - [NEW] 枚举类型 %s' % type_id)
    return True


def _ensure_values(conn: sqlite3.Connection, type_id: str, values) -> int:
    created = 0
    for sort_order, (code, name, name_en) in enumerate(values, start=1):
        if conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
            (type_id, code),
        ).fetchone():
            print('    - [SKIP] 枚举值 %s.%s' % (type_id, code))
            continue
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (type_id, code, name, name_en, sort_order),
        )
        print('    - [NEW] 枚举值 %s.%s' % (type_id, code))
        created += 1
    return created


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v367] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v367] enum_types / enum_values 不存在，无法注册枚举')
            return False
        print('[v367] 注册作业层 task_kind 枚举')
        conn.execute('BEGIN IMMEDIATE')
        for type_id, type_name, description, values in ENUM_TYPES:
            _ensure_type(conn, type_id, type_name, description)
            _ensure_values(conn, type_id, values)
        conn.commit()
        print('[v367] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v367] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v367 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, _type_name, _description, values in ENUM_TYPES:
            if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (type_id,)
            ).fetchone():
                print('[v367 verify] FAIL: 缺枚举类型 %s' % type_id)
                ok = False
                continue
            actual = {
                r[0] for r in conn.execute(
                    'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,)
                ).fetchall()
            }
            expected = {code for code, _n, _e in values}
            if not expected.issubset(actual):
                print('[v367 verify] FAIL: %s 缺值 %s' % (type_id, sorted(expected - actual)))
                ok = False
            if len(actual) != len(expected):
                print('[v367 verify] FAIL: %s 值数 %d != %d' % (type_id, len(actual), len(expected)))
                ok = False
        print('[v367 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v367 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for type_id, _type_name, _description, _values in ENUM_TYPES:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
            print('  - [DROP] 枚举类型 %s' % type_id)
        conn.commit()
        print('[v367 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v367 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v367 作业层 task_kind 枚举注册')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
