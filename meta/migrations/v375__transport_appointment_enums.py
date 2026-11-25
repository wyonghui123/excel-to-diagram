# -*- coding: utf-8 -*-
"""[C1 2026-11-25] 月台预约状态枚举注册。

依据:
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §12.5
  docs/specs/spec-wms-transport-execution-c1-c6-2026-11-25.md §2

范围:
  只注册 appointment_status 枚举（5 值），不建表；表由
  transport_appointment.yaml 经 sync_schema 生成。

幂等: 枚举类型/值先查后插；回滚删除本迁移新增的值与类型。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v375__transport_appointment_enums'

ENUM_TYPES = (
    ('appointment_status', '月台预约状态', 'transport_appointment.status',
     (('requested', '已申请', 'Requested'),
      ('confirmed', '已确认', 'Confirmed'),
      ('checked_in', '已到场', 'Checked In'),
      ('completed', '已完成', 'Completed'),
      ('cancelled', '已取消', 'Cancelled'))),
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
        print('[v375] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not (_table_exists(conn, 'enum_types')
                and _table_exists(conn, 'enum_values')):
            print('[v375] enum_types / enum_values 不存在')
            return False
        conn.execute('BEGIN IMMEDIATE')
        for type_id, type_name, description, values in ENUM_TYPES:
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                (type_id,)).fetchone():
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
        print('[v375] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v375] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v375 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for type_id, _n, _d, values in ENUM_TYPES:
            actual = {r[0] for r in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            expected = {c for c, _x, _y in values}
            if actual != expected:
                print('[v375 verify] FAIL: %s 值不一致' % type_id)
                ok = False
        print('[v375 verify]', 'PASS' if ok else 'FAIL')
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
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?',
                         (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
        conn.commit()
        print('[v375 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v375 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v375 月台预约状态枚举')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
