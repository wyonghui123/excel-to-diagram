# -*- coding: utf-8 -*-
"""v513 工单领料事实化（阶段 B1）。

对应规格：docs/specs/spec-warehouse-delivery-factory-service-collaboration-2026-12-11.md §10
  - `work_order_components.qty_issued_opening`：历史领料无事务事实，迁移一次性固化为期初值；
    此后 `qty_issued` = 期初 + 库存事实流投影（§10.4）
  - `inventory_issue_lines.component_id`：委外发料/退料行回指工单组件，
    让 ISSUE_TO_SUBCONTRACTOR 事实可进入 `qty_issued` 投影（§10.2 I-4）
  - 移动类型种子 `RETURN_FROM_WO`（工单退料，direction=in，等价「负数 ISSUE」，§10.2 I-3）

幂等：加列前查 `PRAGMA table_info`；种子存在则刷新；回填只对 `qty_issued_opening = 0`
且 `qty_issued <> 0` 的行执行一次。
回滚：SQLite 删列有版本限制，列保留；仅当 `RETURN_FROM_WO` 未被任何事务引用时删除种子。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v513__work_order_component_issue_projection'

COMPONENT_TABLE = 'work_order_components'
ISSUE_LINE_TABLE = 'inventory_issue_lines'
TYPE_TABLE = 'inventory_transaction_types'
TX_TABLE = 'inventory_transactions'

#: (表, 列, 类型)
NEW_COLUMNS = (
    (COMPONENT_TABLE, 'qty_issued_opening', 'REAL NOT NULL DEFAULT 0'),
    (ISSUE_LINE_TABLE, 'component_id', 'INTEGER'),
)

#: (code, name, category, direction, affects_on_hand, sort_order, description)
TRANSACTION_TYPES = (
    ('RETURN_FROM_WO', '工单退料', 'receipt', 'in', 1, 74,
     '领料退回本厂库位；ISSUE_TO_WO 的反向（等价负数 ISSUE，净领料 = ISSUE − RETURN）'),
)


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _count(conn, table):
    return int(conn.execute('SELECT count(1) FROM %s' % table).fetchone()[0])


def _ensure_columns(conn):
    added = []
    for table, column, sql_type in NEW_COLUMNS:
        if not _table_exists(conn, table):
            print('  - [SKIP] 无 %s（精简库），不补列 %s' % (table, column))
            continue
        if column in _columns(conn, table):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, sql_type))
        added.append('%s.%s' % (table, column))
    return added


def _seed_types(conn):
    if not _table_exists(conn, TYPE_TABLE):
        print('  - %s 不存在, 跳过移动类型种子' % TYPE_TABLE)
        return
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


def _backfill_opening(conn):
    """历史领料无事务事实：把当前 qty_issued 固化为期初值（仅执行一次）。"""
    updated = conn.execute(
        'UPDATE %s SET qty_issued_opening = qty_issued '
        'WHERE COALESCE(qty_issued_opening, 0) = 0 '
        'AND COALESCE(qty_issued, 0) <> 0' % COMPONENT_TABLE).rowcount
    if updated:
        print('  - [BACKFILL] qty_issued_opening 回填 %d 行' % updated)
    else:
        print('  - [SKIP] qty_issued_opening 无需回填')


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v513] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v513] 开始: 工单领料事实化（期初快照 + 组件键 + RETURN_FROM_WO）')
        conn.execute('BEGIN IMMEDIATE')

        before = {table: _count(conn, table)
                  for table, _, _ in NEW_COLUMNS if _table_exists(conn, table)}

        added = _ensure_columns(conn)
        if added:
            print('  - [ALTER] 补列 %s' % ', '.join(added))
        else:
            print('  - [SKIP] 物理列已就绪')

        _backfill_opening(conn)
        _seed_types(conn)

        for table, count in before.items():
            if _count(conn, table) != count:
                raise RuntimeError('%s 行数被改变: %d -> %d'
                                   % (table, count, _count(conn, table)))

        conn.commit()
        print('[v513] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v513] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v513 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table, column, _ in NEW_COLUMNS:
            if not _table_exists(conn, table):
                print('[v513 verify] SKIP: 无 %s（精简库）' % table)
                continue
            if column not in _columns(conn, table):
                print('[v513 verify] FAIL: 缺列 %s.%s' % (table, column))
                ok = False
        if not _table_exists(conn, TYPE_TABLE):
            print('[v513 verify] SKIP: 无 %s（精简库）' % TYPE_TABLE)
            return ok
        for code, _, category, direction, affects, _, _ in TRANSACTION_TYPES:
            row = conn.execute(
                'SELECT category, direction, affects_on_hand, status FROM %s '
                'WHERE code = ?' % TYPE_TABLE, (code,)).fetchone()
            if row is None:
                print('[v513 verify] FAIL: 缺移动类型 %s' % code)
                ok = False
            elif (row[0] != category or row[1] != direction
                  or int(row[2]) != affects or row[3] != 'active'):
                print('[v513 verify] FAIL: 移动类型 %s 属性不符 %s' % (code, row))
                ok = False
        return ok
    finally:
        conn.close()


def down(db_path):
    """回滚：删种子（有引用则保留）；SQLite 删列受限，两列保留。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v513 down] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v513 down] 回滚: 删除 RETURN_FROM_WO 种子（列保留）')
        conn.execute('BEGIN IMMEDIATE')
        if _table_exists(conn, TYPE_TABLE):
            codes = [item[0] for item in TRANSACTION_TYPES]
            if _table_exists(conn, TX_TABLE):
                used = conn.execute(
                    'SELECT COUNT(1) FROM %s t JOIN %s ty '
                    'ON ty.id = t.transaction_type_id '
                    'WHERE ty.code IN (%s)' %
                    (TX_TABLE, TYPE_TABLE, ','.join('?' * len(codes))),
                    codes).fetchone()[0]
                if used:
                    print('[v513 down] ABORT: 已有 %d 条库存事务引用工单退料类型' % used)
                    conn.rollback()
                    return False
            conn.execute(
                'DELETE FROM %s WHERE code IN (%s)' %
                (TYPE_TABLE, ','.join('?' * len(codes))), codes)
        conn.commit()
        print('[v513 down] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v513 down] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def rollback(db_path):
    return down(db_path)


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print('用法: python -m meta.migrations.v513__work_order_component_issue_projection <db_path>')
        sys.exit(1)
    sys.exit(0 if migrate(sys.argv[1]) else 1)