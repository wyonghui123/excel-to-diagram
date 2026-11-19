"""[v315 2026-11-19] 在途库存事务类型（T13b）

依据: docs/specs/spec-unified-delivery-2026-11-18.md §34.3 T13b

范围:
  向 `inventory_transaction_types` 登记两个移动类型（幂等，存在则跳过）:
    · TRANSIT_OUT —— 发出至在途（direction=out, affects_on_hand=1）
    · TRANSIT_IN  —— 在途转入（direction=in, affects_on_hand=1）
  表不存在（旧库 / 精简夹具）时整体跳过，不阻断迁移链。

不做:
  · 不新建库存表、不改 `inventory_transactions` 结构；
  · 不种子库存余额 / 不建在途库位（属主数据配置）。

编号说明: T14–T21 预占 v310–v314，本迁移追加在 v315，避免同号不同名。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v315__delivery_transit_txn_types'

TYPE_TABLE = 'inventory_transaction_types'

#: (code, name, category, direction, affects_on_hand, sort_order, description)
TXN_TYPES = (
    ('TRANSIT_OUT', '发出至在途', 'transfer', 'out', 1, 910,
     '交付在 inventory 模式下由发货库位转出至在途库位'),
    ('TRANSIT_IN', '在途转入', 'transfer', 'in', 1, 911,
     '交付在 inventory 模式下由在途库位转入目的/检验库位'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _do_seed(conn: sqlite3.Connection) -> int:
    added = 0
    for code, name, category, direction, affects, order, desc in TXN_TYPES:
        if conn.execute(
                'SELECT 1 FROM %s WHERE code = ?' % TYPE_TABLE, (code,)).fetchone():
            print('  - [SKIP] 移动类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s '
            '(code, name, category, direction, affects_on_hand, status, '
            ' sort_order, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))" % TYPE_TABLE,
            (code, name, category, direction, affects, order, desc))
        added += 1
        print('  - [NEW] 移动类型 %s (%s)' % (code, name))
    return added


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v315] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v315] 开始: 在途库存事务类型')
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, TYPE_TABLE):
            print('  - %s 不存在, 跳过' % TYPE_TABLE)
        else:
            _do_seed(conn)
        conn.commit()
        print('[v315] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v315] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v315 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TYPE_TABLE):
            print('[v315 verify] SKIP: 无 %s（精简库）' % TYPE_TABLE)
            return True
        for code, _, _, direction, affects, _, _ in TXN_TYPES:
            row = conn.execute(
                'SELECT direction, affects_on_hand, status FROM %s '
                'WHERE code = ?' % TYPE_TABLE, (code,)).fetchone()
            if row is None:
                print('[v315 verify] FAIL: 缺移动类型 %s' % code)
                return False
            if row[0] != direction or int(row[1]) != affects or row[2] != 'active':
                print('[v315 verify] FAIL: 移动类型 %s 属性不符 %s' % (code, row))
                return False
        print('[v315 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, TYPE_TABLE):
            conn.execute(
                'DELETE FROM %s WHERE code IN (%s)' % (
                    TYPE_TABLE, ','.join('?' * len(TXN_TYPES))),
                [item[0] for item in TXN_TYPES])
            conn.commit()
        print('[v315 rollback] 已删除在途移动类型')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v315 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()
