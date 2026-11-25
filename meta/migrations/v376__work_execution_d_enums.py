# -*- coding: utf-8 -*-
"""[v376 2026-11-26] 作业层 P2 扩展域枚举（D1/D5/D6）。

依据:
  - docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §1.5
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.6 / §13.1 A14
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v376__work_execution_d_enums'

ENUM_TYPES = (
    ('asset_action', '资产作业动作', 'asset_task.asset_action',
     (('move', '移位', 'Move'),
      ('install', '安装', 'Install'),
      ('uninstall', '拆卸', 'Uninstall'),
      ('custodian_change', '保管人变更', 'Custodian Change'),
      ('retire', '退役', 'Retire'))),

    ('production_disposition', '不合格品处置', 'production_task.disposition',
     (('scrap', '报废', 'Scrap'),
      ('rework', '返工', 'Rework'),
      ('reverse_to_ready', '转回可用', 'Reverse To Ready'))),

    ('batch_policy', '批次策略', 'work_definition.batch_policy',
     (('own_each', '每件独立批次', 'Own Each'),
      ('same_number_as_primary', '同主产出批次号', 'Same Number As Primary'),
      ('none', '不建批次', 'None'))),

    ('dependency_type', '依赖类型', 'task_dependency.dependency_type',
     (('FS', '完成-开始', 'Finish To Start'),
      ('SS', '开始-开始', 'Start To Start'),
      ('FF', '完成-完成', 'Finish To Finish'),
      ('SF', '开始-完成', 'Start To Finish'))),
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
        print('[v376] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v376] enum_types / enum_values 不存在')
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
                        (type_id, code)).fetchone():
                    continue
                conn.execute(
                    "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                    "sort_order, is_active, is_system, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                    (type_id, code, name, name_en, sort_order),
                )
                print('    - [NEW] 枚举值 %s.%s' % (type_id, code))
        conn.commit()
        print('[v376] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v376] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v376 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, _n, _d, values in ENUM_TYPES:
            actual = {r[0] for r in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            expected = {c for c, _x, _y in values}
            if not expected.issubset(actual):
                print('[v376 verify] FAIL: %s 值缺失 %s'
                      % (type_id, sorted(expected - actual)))
                ok = False
        print('[v376 verify]', 'PASS' if ok else 'FAIL')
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
        print('[v376 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v376 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v376 作业层 P2 扩展域枚举')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
