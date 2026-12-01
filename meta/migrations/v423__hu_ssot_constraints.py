# -*- coding: utf-8 -*-
"""v423 HU 单一事实源约束（Phase 3：清障 + 唯一索引）。

设计见 .trae/specs/excel-to-diagram/hu-operations-hardening/spec.md
§3.5 FR-002/FR-015 与 §9.3.2 TR-002：先清障入异常队列，再建唯一索引。

建立 3 个部分唯一索引：
  1. uq_hu_txn_event_key      —— 事件幂等键（event_key 非空时唯一）；
  2. uq_hu_txn_reversal_of    —— 一条冲销事件只能冲一次（reversal_of 非空时唯一）；
  3. uq_hu_child_single_parent —— 单个子箱只能有一个父箱（content_type='hu'）。

清障策略（幂等）：
  · 重复 event_key：保留最早行，其余置 NULL 并入队 DUPLICATE_EVENT；
  · 重复 reversal_of：保留最早行，其余置 NULL 并入队 DUPLICATE_REVERSAL；
  · 双父：保留最早父引用行，删除其余投影行、回写子箱 parent/root，并入队
    DUAL_PARENT（handling_unit_items 为派生投影，可安全收敛；事件账不删除）。
"""

import json
import sqlite3

MIGRATION_NAME = 'v423__hu_ssot_constraints'

STAGE = 'phase3'

TX_TABLE = 'hu_transactions'
HU_TABLE = 'handling_units'
ITEM_TABLE = 'handling_unit_items'
EXC_TABLE = 'hu_exceptions'

INDEXES = (
    ('uq_hu_txn_event_key', TX_TABLE, 'event_key',
     'event_key IS NOT NULL'),
    ('uq_hu_txn_reversal_of', TX_TABLE, 'reversal_of_hu_transaction_id',
     'reversal_of_hu_transaction_id IS NOT NULL'),
    ('uq_hu_child_single_parent', ITEM_TABLE, 'child_hu_id',
     "child_hu_id IS NOT NULL AND content_type = 'hu'"),
)


# ----------------------------------------------------------------------
# 探测
# ----------------------------------------------------------------------
def _table_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,)).fetchone()
    return row is not None


def _column_exists(conn, table, column):
    try:
        rows = conn.execute('PRAGMA table_info(%s)' % table).fetchall()
    except sqlite3.DatabaseError:
        return False
    return any(row[1] == column for row in rows)


def _index_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        (name,)).fetchone()
    return row is not None


def _enqueue_once(conn, error_code, stage, hu_id=None, hu_txn_id=None,
                  org_id=None, severity='high', payload=None,
                  last_error=None):
    if not _table_exists(conn, EXC_TABLE):
        return None
    existing = conn.execute(
        'SELECT id FROM hu_exceptions WHERE error_code = ? AND stage = ? '
        'AND COALESCE(hu_id, -1) = COALESCE(?, -1) '
        'AND COALESCE(hu_txn_id, -1) = COALESCE(?, -1)',
        (error_code, stage, hu_id, hu_txn_id)).fetchone()
    if existing:
        return existing[0]
    cursor = conn.execute(
        'INSERT INTO hu_exceptions (org_id, hu_id, hu_txn_id, error_code, '
        'severity, stage, payload, status, last_error) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
        (org_id, hu_id, hu_txn_id, error_code, severity, stage,
         json.dumps(payload or {}, ensure_ascii=False), last_error))
    return cursor.lastrowid


# ----------------------------------------------------------------------
# 清障
# ----------------------------------------------------------------------
def clear_duplicate_event_keys(conn):
    """重复 event_key：保留最早行，其余置 NULL 并入队。"""
    if not _column_exists(conn, TX_TABLE, 'event_key'):
        return 0
    rows = conn.execute(
        'SELECT event_key, GROUP_CONCAT(id) FROM hu_transactions '
        'WHERE event_key IS NOT NULL GROUP BY event_key HAVING COUNT(*) > 1'
    ).fetchall()
    cleared = 0
    for event_key, ids in rows:
        id_list = [int(value) for value in str(ids).split(',') if value]
        keep, drop = min(id_list), sorted(id_list)[1:]
        for txn_id in drop:
            conn.execute(
                'UPDATE hu_transactions SET event_key = NULL WHERE id = ?',
                (txn_id,))
            _enqueue_once(
                conn, 'DUPLICATE_EVENT', STAGE, hu_txn_id=txn_id,
                payload={'event_key': event_key, 'kept_txn_id': keep,
                         'duplicate_reason': 'same_event_key'})
            cleared += 1
    return cleared


def clear_duplicate_reversals(conn):
    """重复 reversal_of：保留最早行，其余置 NULL 并入队。"""
    if not _column_exists(conn, TX_TABLE, 'reversal_of_hu_transaction_id'):
        return 0
    rows = conn.execute(
        'SELECT reversal_of_hu_transaction_id, GROUP_CONCAT(id) '
        'FROM hu_transactions WHERE reversal_of_hu_transaction_id IS NOT NULL '
        'GROUP BY reversal_of_hu_transaction_id HAVING COUNT(*) > 1').fetchall()
    cleared = 0
    for reversal_id, ids in rows:
        id_list = [int(value) for value in str(ids).split(',') if value]
        keep, drop = min(id_list), sorted(id_list)[1:]
        for txn_id in drop:
            conn.execute(
                'UPDATE hu_transactions SET reversal_of_hu_transaction_id = NULL '
                'WHERE id = ?', (txn_id,))
            _enqueue_once(
                conn, 'DUPLICATE_REVERSAL', STAGE, hu_txn_id=txn_id,
                payload={'reversal_id': reversal_id, 'kept_txn_id': keep})
            cleared += 1
    return cleared


def clear_dual_parent(conn):
    """双父：保留最早父引用行，删除其余投影行并回写子箱 parent/root。"""
    if not _table_exists(conn, ITEM_TABLE):
        return 0
    rows = conn.execute(
        'SELECT child_hu_id, GROUP_CONCAT(id) FROM handling_unit_items '
        "WHERE child_hu_id IS NOT NULL AND content_type = 'hu' "
        'GROUP BY child_hu_id HAVING COUNT(*) > 1').fetchall()
    cleared = 0
    for child_id, ids in rows:
        id_list = [int(value) for value in str(ids).split(',') if value]
        keep_id = min(id_list)
        keep_row = conn.execute(
            'SELECT hu_id FROM handling_unit_items WHERE id = ?',
            (keep_id,)).fetchone()
        parent_id = keep_row[0] if keep_row else None
        if parent_id is not None:
            parent = conn.execute(
                'SELECT root_hu_id FROM handling_units WHERE id = ?',
                (parent_id,)).fetchone()
            root_id = (parent[0] if parent and parent[0] else parent_id)
            conn.execute(
                'UPDATE handling_units SET parent_hu_id = ?, root_hu_id = ? '
                'WHERE id = ?', (parent_id, root_id, child_id))
        for item_id in sorted(id_list)[1:]:
            conn.execute('DELETE FROM handling_unit_items WHERE id = ?',
                         (item_id,))
            _enqueue_once(
                conn, 'DUAL_PARENT', STAGE, hu_id=child_id,
                payload={'kept_item_id': keep_id, 'deleted_item_id': item_id,
                         'kept_parent_id': parent_id})
            cleared += 1
    return cleared


def clear_all(conn):
    return {
        'duplicate_event_keys': clear_duplicate_event_keys(conn),
        'duplicate_reversals': clear_duplicate_reversals(conn),
        'dual_parent': clear_dual_parent(conn),
    }


# ----------------------------------------------------------------------
# 索引
# ----------------------------------------------------------------------
def create_indexes(conn):
    created = []
    for name, table, column, predicate in INDEXES:
        if _index_exists(conn, name):
            continue
        if not _table_exists(conn, table):
            continue
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s (%s) WHERE %s'
            % (name, table, column, predicate))
        created.append(name)
    return created


def apply_schema(conn):
    """只做结构变更（供迁移与显式约束测试复用）。"""
    return create_indexes(conn)


def enforce(conn):
    """清障 + 建索引（幂等）。"""
    cleared = clear_all(conn)
    created = create_indexes(conn)
    return {'cleared': cleared, 'indexes_created': created}


# ----------------------------------------------------------------------
# 迁移入口
# ----------------------------------------------------------------------
def migrate(db_path, skip_backup=False):
    conn = sqlite3.connect(db_path)
    try:
        result = enforce(conn)
        conn.commit()
        print('[%s] cleared=%s, indexes=%s'
              % (MIGRATION_NAME, result['cleared'], result['indexes_created']))
        return True
    finally:
        conn.close()


def verify(db_path):
    conn = sqlite3.connect(db_path)
    try:
        checks = {name: _index_exists(conn, name)
                  for name, _table, _column, _predicate in INDEXES}
        duplicates = {}
        for label, sql in (
                ('event_key',
                 'SELECT COUNT(*) FROM (SELECT event_key FROM hu_transactions '
                 'WHERE event_key IS NOT NULL GROUP BY event_key '
                 'HAVING COUNT(*) > 1)'),
                ('reversal_of',
                 'SELECT COUNT(*) FROM (SELECT reversal_of_hu_transaction_id '
                 'FROM hu_transactions WHERE reversal_of_hu_transaction_id '
                 'IS NOT NULL GROUP BY reversal_of_hu_transaction_id '
                 'HAVING COUNT(*) > 1)'),
                ('child_parent',
                 'SELECT COUNT(*) FROM (SELECT child_hu_id FROM '
                 "handling_unit_items WHERE child_hu_id IS NOT NULL "
                 "AND content_type = 'hu' GROUP BY child_hu_id "
                 'HAVING COUNT(*) > 1)')):
            try:
                duplicates[label] = conn.execute(sql).fetchone()[0]
            except sqlite3.DatabaseError:
                duplicates[label] = -1
        checks['no_duplicates'] = all(value == 0 for value in duplicates.values())
        return {'ok': all(checks.values()), 'checks': checks,
                'duplicates': duplicates}
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target, skip_backup=True)
    print(verify(target))