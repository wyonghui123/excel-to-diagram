# -*- coding: utf-8 -*-
"""[v307 2026-11-19] 交付单统一取号序列（T7）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §13.1 / §14 T7

现状:
  receipts 走 `RCV`、transfer_shipments 走 `TRS`，shipment 仍在服务内按
  `<ORG>-DN-<yyyyMM>-<seq>` 自增，三类单据取号实现不一致。

范围:
  1. 种子 number_sequences 行 `DLV`：`DLV-{DATE:yyyymm}-{SEQ:6}`，
     按 actual_ship_date 分月，流水全局唯一（deliveries.delivery_no 唯一索引）。
  2. 回填 scope_bo='delivery' 且 level='header' 的 type_definitions 行
     number_sequence_id → DLV（未绑定的才回填）。

幂等:
  序列 / 绑定均先查后用；重复执行打印 [SKIP]。
  RCV / TRS / DLV 前缀不同 + 各自序列独立，三类单据不会撞号。

回滚:
  解绑指向 DLV 的交付类型 → 删除 DLV 序列。已生成单号不回滚。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v307__delivery_number_sequence'

TYPE_TABLE = 'type_definitions'
SCOPE_BO = 'delivery'

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCE = (
    'DLV', '交付单编号', 'DLV-{DATE:yyyymm}-{SEQ:6}', 'actual_ship_date', 1,
    'error', '交付单取号：DLV-年月-6 位流水，按月复位（出站 / 入库 / 调拨共用）',
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _sequence_id(conn: sqlite3.Connection):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?',
        (NUMBER_SEQUENCE[0],)).fetchone()
    return int(row[0]) if row else None


def _do_number_sequence(conn: sqlite3.Connection):
    sequence_id = _sequence_id(conn)
    if sequence_id is not None:
        print('  - [SKIP] 编号序列 %s 已存在 (id=%s)'
              % (NUMBER_SEQUENCE[0], sequence_id))
        return sequence_id
    cur = conn.execute(
        'INSERT INTO number_sequences '
        '(code, name, pattern, scope_fields, date_field, start_value, '
        ' on_exhaust, preview, status, description, created_at) '
        "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
        (NUMBER_SEQUENCE[0], NUMBER_SEQUENCE[1], NUMBER_SEQUENCE[2],
         NUMBER_SEQUENCE[3], NUMBER_SEQUENCE[4], NUMBER_SEQUENCE[5],
         NUMBER_SEQUENCE[6]))
    print('  - [NEW] 编号序列 %s (id=%s)'
          % (NUMBER_SEQUENCE[0], cur.lastrowid))
    return int(cur.lastrowid)


def _do_type_bindings(conn: sqlite3.Connection, sequence_id) -> int:
    rows = conn.execute(
        'SELECT id, code FROM %s '
        'WHERE scope_bo = ? AND level = ? AND '
        '(number_sequence_id IS NULL OR number_sequence_id = 0)' % TYPE_TABLE,
        (SCOPE_BO, 'header')).fetchall()
    for row in rows:
        conn.execute(
            'UPDATE %s SET number_sequence_id = ? WHERE id = ?' % TYPE_TABLE,
            (sequence_id, row[0]))
        print('  - [BIND] delivery/%s (id=%s)' % (row[1], row[0]))
    if not rows:
        print('  - [SKIP] 交付类型已全部绑定序列')
    return len(rows)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v307] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v307] 开始: 交付单统一取号序列')
        conn.execute('BEGIN IMMEDIATE')
        for table in (TYPE_TABLE, 'number_sequences'):
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s' % table)
        sequence_id = _do_number_sequence(conn)
        _do_type_bindings(conn, sequence_id)
        conn.commit()
        print('[v307] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v307] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v307 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        sequence_id = _sequence_id(conn)
        if sequence_id is None:
            print('[v307 verify] FAIL: 缺编号序列 %s' % NUMBER_SEQUENCE[0])
            return False
        rows = conn.execute(
            'SELECT id, code FROM %s WHERE scope_bo = ? AND level = ? AND '
            '(number_sequence_id IS NULL OR number_sequence_id = 0)'
            % TYPE_TABLE, (SCOPE_BO, 'header')).fetchall()
        if rows:
            for row in rows:
                print('[v307 verify] FAIL: delivery/%s (id=%s) 未绑定序列'
                      % (row[1], row[0]))
            return False
        print('[v307 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        sequence_id = _sequence_id(conn)
        if sequence_id is None:
            print('[v307 rollback] DLV 序列不存在，无需回滚')
            return True
        conn.execute(
            'UPDATE %s SET number_sequence_id = NULL '
            'WHERE scope_bo = ? AND number_sequence_id = ?' % TYPE_TABLE,
            (SCOPE_BO, sequence_id))
        conn.execute('DELETE FROM number_sequences WHERE id = ?', (sequence_id,))
        conn.commit()
        print('[v307 rollback] 已解绑并删除 DLV 序列（已生成单号保留）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v307 rollback] 失败: %s' % exc)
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
