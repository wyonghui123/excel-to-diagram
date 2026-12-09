# -*- coding: utf-8 -*-
"""v484 — 提货单统一取号序列（PKU，T10/T23）

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md §6.7

现状:
  fulfillment_pickups.pickup_code 在 v471 建表时要求 NOT NULL，但未种子序列，
  `document.numbering` 只有 fallback_sequence_code 声明，运行时取号会失败。

范围:
  种子 number_sequences 行 `PKU`：`PKU-{DATE:yyyymmdd}-{SEQ:6}`，
  按 ready_at 日期日复位。

幂等:
  先查 code 再用；重复执行打印 [SKIP]。

回滚:
  删除 PKU 序列（已生成提货码不回滚）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v484__fulfillment_pickup_number_sequence'

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCE = (
    'PKU', '提货单编号', 'PKU-{DATE:yyyymmdd}-{SEQ:6}', 'ready_at', 1,
    'error', '提货单取号：PKU-日期-6 位流水，按备货完成日复位',
)


def _sequence_id(conn):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?',
        (NUMBER_SEQUENCE[0],)).fetchone()
    return int(row[0]) if row else None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v484] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v484] 开始: 提货单统一取号序列')
        conn.execute('BEGIN IMMEDIATE')
        if _sequence_id(conn) is not None:
            print('  - [SKIP] 编号序列 PKU 已存在')
        else:
            conn.execute(
                'INSERT INTO number_sequences '
                '(code, name, pattern, scope_fields, date_field, start_value, '
                ' on_exhaust, preview, status, description, created_at) '
                "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
                (NUMBER_SEQUENCE[0], NUMBER_SEQUENCE[1], NUMBER_SEQUENCE[2],
                 NUMBER_SEQUENCE[3], NUMBER_SEQUENCE[4], NUMBER_SEQUENCE[5],
                 NUMBER_SEQUENCE[6]))
            print('  - [NEW] 编号序列 PKU')
        conn.commit()
        print('[v484] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v484] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v484 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _sequence_id(conn) is None:
            print('[v484 verify] FAIL: 缺编号序列 PKU')
            return False
        print('[v484 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        sequence_id = _sequence_id(conn)
        if sequence_id is None:
            print('[v484 rollback] PKU 序列不存在，无需回滚')
            return True
        conn.execute('DELETE FROM number_sequences WHERE id = ?', (sequence_id,))
        conn.commit()
        print('[v484 rollback] 已删除 PKU 序列（已生成提货码保留）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v484 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)