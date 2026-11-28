# -*- coding: utf-8 -*-
"""v397 —— 工序委外移动类型种子（T1）

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §3.9

范围（幂等，存在则刷新元数据）:
  向 `inventory_transaction_types` 登记 4 个 code（移动类型唯一真源，SS24）:
    · ISSUE_TO_SUBCONTRACTOR    委外发料   issue   out
    · CONSUME                   委外消耗   issue   out
    · RETURN_FROM_SUBCONTRACTOR 委外退料   receipt in
    · SCRAP_AT_SUPPLIER         供应商处报废 issue  out
  4 条均 affects_on_hand=1；表不存在（精简夹具）时整体跳过，不阻断迁移链。

不做:
  · 不复用 ISSUE_TO_SHIP / RCV_PO / REVERSAL（语义不同，见 spec §3.9 注）；
  · 不改 `inventory_transactions` 结构、不建库位、不种子余额。

回滚: 仅当 4 个 code 未被任何库存事务引用时删除；被引用则保留并返回 False。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v397__subcontract_transaction_types'

TYPE_TABLE = 'inventory_transaction_types'
TX_TABLE = 'inventory_transactions'

#: (code, name, category, direction, affects_on_hand, sort_order, description)
TRANSACTION_TYPES = (
    ('ISSUE_TO_SUBCONTRACTOR', '委外发料', 'issue', 'out', 1, 70,
     '本厂自有库位 → 供应商地点；库存段 supplier_custody + custodian_party_id>0'),
    ('CONSUME', '委外消耗', 'issue', 'out', 1, 71,
     '收货时按理论耗用消耗供应商处材料（两段式回冲的第二段）'),
    ('RETURN_FROM_SUBCONTRACTOR', '委外退料', 'receipt', 'in', 1, 72,
     '余料退回本厂，ISSUE_TO_SUBCONTRACTOR 的反向'),
    ('SCRAP_AT_SUPPLIER', '供应商处报废', 'issue', 'out', 1, 73,
     '料废/工废实物核销（qty_rejected + rejection_disposition=scrap 的库存侧）'),
)

_CODES = tuple(item[0] for item in TRANSACTION_TYPES)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _do_types(conn: sqlite3.Connection) -> None:
    for code, name, category, direction, affects, order, desc in TRANSACTION_TYPES:
        row = conn.execute(
            'SELECT id FROM %s WHERE code = ?' % TYPE_TABLE, (code,)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name = ?, category = ?, direction = ?, '
                " affects_on_hand = ?, status = 'active', sort_order = ?, "
                ' description = ? WHERE id = ?' % TYPE_TABLE,
                (name, category, direction, affects, order, desc, row[0]))
            print('  - [SYNC] 移动类型 %s 已存在（刷新）' % code)
            continue
        conn.execute(
            'INSERT INTO %s '
            '(code, name, category, direction, affects_on_hand, status, '
            ' sort_order, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))" % TYPE_TABLE,
            (code, name, category, direction, affects, order, desc))
        print('  - [NEW] 移动类型 %s (%s)' % (code, name))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v397] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v397] 开始: 工序委外移动类型')
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, TYPE_TABLE):
            print('  - %s 不存在, 跳过' % TYPE_TABLE)
        else:
            _do_types(conn)
        conn.commit()
        print('[v397] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v397] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v397 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TYPE_TABLE):
            print('[v397 verify] SKIP: 无 %s（精简库）' % TYPE_TABLE)
            return True
        for code, _, category, direction, affects, _, _ in TRANSACTION_TYPES:
            row = conn.execute(
                'SELECT category, direction, affects_on_hand, status FROM %s '
                'WHERE code = ?' % TYPE_TABLE, (code,)).fetchone()
            if row is None:
                print('[v397 verify] FAIL: 缺移动类型 %s' % code)
                return False
            if (row[0] != category or row[1] != direction
                    or int(row[2]) != affects or row[3] != 'active'):
                print('[v397 verify] FAIL: 移动类型 %s 属性不符 %s' % (code, row))
                return False
        print('[v397 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, TYPE_TABLE):
            print('[v397 rollback] SKIP: 无 %s' % TYPE_TABLE)
            return True
        if _table_exists(conn, TX_TABLE):
            used = conn.execute(
                'SELECT COUNT(1) FROM %s t JOIN %s ty ON ty.id = t.transaction_type_id '
                'WHERE ty.code IN (%s)' % (TX_TABLE, TYPE_TABLE,
                                           ','.join('?' * len(_CODES))),
                list(_CODES)).fetchone()[0]
            if used:
                print('[v397 rollback] ABORT: 已有 %d 条库存事务引用委外移动类型' % used)
                return False
        conn.execute(
            'DELETE FROM %s WHERE code IN (%s)'
            % (TYPE_TABLE, ','.join('?' * len(_CODES))), list(_CODES))
        conn.commit()
        print('[v397 rollback] 已删除委外移动类型')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v397 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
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
