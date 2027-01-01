# -*- coding: utf-8 -*-
"""v421 HU 单一事实源加固（Phase 1：只加结构 / 回填 / 清障）

设计见 .trae/specs/excel-to-diagram/hu-operations-hardening/spec.md §9.3.2。

Phase 1 只做「写入口收敛」所需的结构准备，**不建唯一索引**（Phase 3 再建）：
  1. hu_transactions.event_key —— 规范事件键（SHA1 40 位，含 child_hu_id），历史回填；
  2. handling_units.last_event_id —— 最近事件游标；
  3. locations.is_virtual + location_type 允许 'transit'（在途虚拟库位）；
  4. hu_exceptions —— 异常队列（不删除任何业务行，NFR-006）；
  5. 清障：重复事件 / 双父 / 重复冲销只入队，不改业务数据。

幂等：所有 DDL 先探测 sqlite_master / PRAGMA；回填只处理 event_key IS NULL。
"""

import hashlib
import json
import re
import sqlite3

MIGRATION_NAME = 'v421__hu_ssot_hardening'

STAGE = 'phase1'

TX_TABLE = 'hu_transactions'
HU_TABLE = 'handling_units'
ITEM_TABLE = 'handling_unit_items'
LOCATION_TABLE = 'locations'
EXC_TABLE = 'hu_exceptions'

EXC_DDL = """
CREATE TABLE IF NOT EXISTS hu_exceptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER,
    hu_id INTEGER,
    hu_txn_id INTEGER,
    error_code TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'high',
    stage TEXT,
    payload TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    resolved_at TEXT,
    resolved_by TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT
)
"""

EXC_INDEXES = (
    ('idx_hu_exceptions_code_status', EXC_TABLE, 'error_code, status'),
    ('idx_hu_exceptions_hu', EXC_TABLE, 'hu_id'),
    ('idx_hu_exceptions_txn', EXC_TABLE, 'hu_txn_id'),
)


# ----------------------------------------------------------------------
# 通用探测
# ----------------------------------------------------------------------
def _table_exists(conn, table):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,)).fetchone()
    return row is not None


def _column_exists(conn, table, column):
    if not _table_exists(conn, table):
        return False
    rows = conn.execute('PRAGMA table_info("%s")' % table).fetchall()
    return any(r[1] == column for r in rows)


def _add_column(conn, table, column, ddl):
    if not _table_exists(conn, table) or _column_exists(conn, table, column):
        return False
    conn.execute('ALTER TABLE "%s" ADD COLUMN %s %s' % (table, column, ddl))
    return True


# ----------------------------------------------------------------------
# 规范事件键
# ----------------------------------------------------------------------
def event_key(hu_id, txn_type, doc_type=None, doc_id=None,
              line_id=None, serial_id=None, child_hu_id=None):
    """事件规范键：hu_id|txn_type|doc_type|doc_id|line_id|serial_id|child_hu_id。

    None 统一为空串，保证服务写入与迁移回填算法一致。
    """
    parts = []
    for value in (hu_id, txn_type, doc_type, doc_id,
                  line_id, serial_id, child_hu_id):
        parts.append('' if value is None else str(value))
    return hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()


# ----------------------------------------------------------------------
# 结构
# ----------------------------------------------------------------------
def _ensure_locations_transit(conn):
    """location_type 的 CHECK 约束追加 'transit'（原地重建表，保留索引/触发器）。"""
    if not _table_exists(conn, LOCATION_TABLE):
        return False
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (LOCATION_TABLE,)).fetchone()
    if not row or not row[0]:
        return False
    sql = row[0]
    match = re.search(r"location_type\s+IN\s*\(([^)]*)\)", sql)
    if not match:
        return False  # 精简测试库无 CHECK，跳过
    if "'transit'" in match.group(1):
        return False
    new_values = match.group(1).rstrip() + ", 'transit'"
    new_sql = sql[:match.start(1)] + new_values + sql[match.end(1):]
    _rebuild_table(conn, LOCATION_TABLE, new_sql)
    return True


def _rebuild_table(conn, table, new_sql):
    """用新 DDL 重建表：保留数据 / 普通索引 / 触发器。"""
    tmp = '%s__v421_new' % table
    create = re.sub(
        r'^CREATE TABLE\s+(IF NOT EXISTS\s+)?["\'`]?%s["\'`]?' % table,
        'CREATE TABLE "%s"' % tmp, new_sql, count=1, flags=re.IGNORECASE)
    indexes = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? "
        "AND sql IS NOT NULL", (table,)).fetchall()]
    triggers = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ? "
        "AND sql IS NOT NULL", (table,)).fetchall()]
    columns = [r[1] for r in conn.execute(
        'PRAGMA table_info("%s")' % table).fetchall()]
    collist = ', '.join('"%s"' % c for c in columns)
    conn.execute(create)
    conn.execute('INSERT INTO "%s" (%s) SELECT %s FROM "%s"'
                 % (tmp, collist, collist, table))
    conn.execute('DROP TABLE "%s"' % table)
    # 历史库可能残留失效视图（引用了已不存在的表），RENAME 时的视图重解析会
    # 直接报错；legacy_alter_table 跳过重解析，仅做表名替换。
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        conn.execute('ALTER TABLE "%s" RENAME TO "%s"' % (tmp, table))
    finally:
        conn.execute('PRAGMA legacy_alter_table = OFF')
    for ddl in indexes + triggers:
        conn.execute(ddl)


def _ensure_exceptions_table(conn):
    conn.execute(EXC_DDL)
    for name, table, columns in EXC_INDEXES:
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s (%s)'
                     % (name, table, columns))


def apply_schema(conn):
    """只做结构变更（供迁移与测试替身复用）。"""
    _add_column(conn, TX_TABLE, 'event_key', 'TEXT')
    # v371 已加该列；此处幂等兜底，保证精简测试库也具备冲销回指结构
    _add_column(conn, TX_TABLE, 'reversal_of_hu_transaction_id', 'INTEGER')
    _add_column(conn, HU_TABLE, 'last_event_id', 'INTEGER')
    _add_column(conn, LOCATION_TABLE, 'is_virtual', 'INTEGER NOT NULL DEFAULT 0')
    _ensure_locations_transit(conn)
    _ensure_exceptions_table(conn)


# ----------------------------------------------------------------------
# 清障：只入队，不改业务数据
# ----------------------------------------------------------------------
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


def backfill_event_keys(conn):
    """为历史事件回填 event_key；重复事件保留最早行，其余入队。"""
    if not _column_exists(conn, TX_TABLE, 'event_key'):
        return {'filled': 0, 'duplicates': 0}
    seen = {r[0] for r in conn.execute(
        'SELECT event_key FROM hu_transactions '
        'WHERE event_key IS NOT NULL').fetchall()}
    rows = conn.execute(
        'SELECT id, hu_id, txn_type, doc_type, doc_id, line_id, serial_id, '
        'child_hu_id FROM hu_transactions WHERE event_key IS NULL ORDER BY id'
    ).fetchall()
    filled = duplicates = 0
    for row in rows:
        key = event_key(row[1], row[2], row[3], row[4], row[5], row[6], row[7])
        if key in seen:
            duplicates += 1
            _enqueue_once(
                conn, 'DUPLICATE_EVENT', STAGE, hu_id=row[1], hu_txn_id=row[0],
                payload={'event_key': key, 'duplicate_reason': 'same_event_key'})
            continue
        conn.execute('UPDATE hu_transactions SET event_key = ? WHERE id = ?',
                     (key, row[0]))
        seen.add(key)
        filled += 1
    return {'filled': filled, 'duplicates': duplicates}


def enqueue_dual_parent(conn):
    """检测一个子箱存在多个父箱引用（单父约束违例）→ 入队。"""
    if not _table_exists(conn, ITEM_TABLE):
        return 0
    rows = conn.execute(
        'SELECT child_hu_id, COUNT(*) AS cnt, GROUP_CONCAT(hu_id) '
        'FROM handling_unit_items WHERE child_hu_id IS NOT NULL '
        'GROUP BY child_hu_id HAVING COUNT(*) > 1').fetchall()
    for child_hu_id, cnt, parent_ids in rows:
        _enqueue_once(
            conn, 'DUAL_PARENT', STAGE, hu_id=child_hu_id,
            payload={'parents': [p for p in str(parent_ids).split(',') if p],
                     'count': cnt})
    return len(rows)


def enqueue_duplicate_reversals(conn):
    """检测同一原事件存在多条冲销 → 入队。"""
    if not _column_exists(conn, TX_TABLE, 'reversal_of_hu_transaction_id'):
        return 0
    rows = conn.execute(
        'SELECT reversal_of_hu_transaction_id, COUNT(*) AS cnt, '
        'GROUP_CONCAT(id) FROM hu_transactions '
        'WHERE reversal_of_hu_transaction_id IS NOT NULL '
        'GROUP BY reversal_of_hu_transaction_id HAVING COUNT(*) > 1').fetchall()
    for origin_id, cnt, reversal_ids in rows:
        _enqueue_once(
            conn, 'DUPLICATE_REVERSAL', STAGE, hu_txn_id=origin_id,
            payload={'reversals': [r for r in str(reversal_ids).split(',') if r],
                     'count': cnt})
    return len(rows)


# ----------------------------------------------------------------------
# 迁移入口
# ----------------------------------------------------------------------
def migrate_conn(conn):
    apply_schema(conn)
    backfill = backfill_event_keys(conn)
    dual_parent = enqueue_dual_parent(conn)
    dup_reversal = enqueue_duplicate_reversals(conn)
    conn.commit()
    print('[%s] event_key filled=%d duplicates=%d, dual_parent=%d, '
          'dup_reversal=%d'
          % (MIGRATION_NAME, backfill['filled'], backfill['duplicates'],
             dual_parent, dup_reversal))
    return True


def migrate(db_path, skip_backup=False):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    checks = {
        'tx_event_key': _column_exists(conn, TX_TABLE, 'event_key'),
        'hu_last_event_id': _column_exists(conn, HU_TABLE, 'last_event_id'),
        'location_is_virtual': _column_exists(conn, LOCATION_TABLE,
                                              'is_virtual'),
        'hu_exceptions': _table_exists(conn, EXC_TABLE),
    }
    dup = 0
    if checks['tx_event_key']:
        dup = conn.execute(
            'SELECT COUNT(*) FROM (SELECT event_key FROM hu_transactions '
            'WHERE event_key IS NOT NULL GROUP BY event_key '
            'HAVING COUNT(*) > 1)').fetchone()[0]
    checks['event_key_unique'] = dup == 0
    return {'ok': all(checks.values()), 'checks': checks,
            'duplicate_event_keys': dup}


def verify(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target, skip_backup=True)
    print(verify(target))