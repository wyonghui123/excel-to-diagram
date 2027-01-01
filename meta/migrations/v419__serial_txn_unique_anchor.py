# -*- coding: utf-8 -*-
"""[序列号域 2026-12-01] 事件锚点唯一索引（M5 T-22）

依据:
  docs/specs/spec-serial-domain-2026-12-01.md §5.4 / §7.8 T-22

内容:
  1. 去重 `serial_transactions` 既有重复事件：按
     (serial_id, txn_type, doc_type, doc_id, line_id) 分组，保留 MIN(id)；
     保留行 inventory_transaction_id 为 NULL 时从组内取首个非空回填；
     remark 追加 `[v419] 合并重复事件 N 条`。
  2. 建部分唯一索引 `uq_serial_txn_anchor`，约束同一锚点只落一条事件，
     供 `SerialNumberService._insert_txn` 并发冲突后回读既有行。

不变量:
  幂等：索引已存在且无重复组时直接 [SKIP]；
  只动 `serial_transactions` 数据与索引，不改表结构、不改 serial_numbers 投影。
"""

import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    all_index_names as _ms_all_index_names,
    has_table as _ms_has_table,
)

MIGRATION_NAME = 'v419__serial_txn_unique_anchor'

TX_TABLE = 'serial_transactions'
INDEX_NAME = 'uq_serial_txn_anchor'

GROUP_KEY = ('serial_id', 'txn_type', 'doc_type', 'doc_id', 'line_id')

CREATE_INDEX_SQL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s'
    '(serial_id, txn_type, doc_type, doc_id, line_id) '
    'WHERE doc_id IS NOT NULL AND line_id IS NOT NULL'
    % (INDEX_NAME, TX_TABLE))

DROP_INDEX_SQL = 'DROP INDEX IF EXISTS %s' % INDEX_NAME


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return name in _ms_all_index_names(conn)


def _duplicate_groups(conn: sqlite3.Connection):
    sql = (
        'SELECT serial_id, txn_type, doc_type, doc_id, line_id, '
        'COUNT(*) AS cnt, MIN(id) AS keep_id FROM %s '
        'WHERE doc_id IS NOT NULL AND line_id IS NOT NULL '
        'GROUP BY serial_id, txn_type, doc_type, doc_id, line_id '
        'HAVING COUNT(*) > 1' % TX_TABLE)
    return conn.execute(sql).fetchall()


def _find_inv_tx(conn: sqlite3.Connection, serial_id, txn_type, doc_type,
                 doc_id, line_id):
    row = conn.execute(
        'SELECT inventory_transaction_id FROM %s WHERE serial_id=? AND txn_type=? '
        'AND (doc_type = ? OR (doc_type IS NULL AND ? IS NULL)) '
        'AND doc_id=? AND line_id=? '
        'AND inventory_transaction_id IS NOT NULL ORDER BY id LIMIT 1' % TX_TABLE,
        (serial_id, txn_type, doc_type, doc_type, doc_id, line_id)).fetchone()
    return row[0] if row else None


def _do_dedup(conn: sqlite3.Connection) -> int:
    groups = _duplicate_groups(conn)
    if not groups:
        return 0
    for (serial_id, txn_type, doc_type, doc_id, line_id,
         cnt, keep_id) in groups:
        merged = int(cnt) - 1
        keep = conn.execute(
            'SELECT inventory_transaction_id FROM %s WHERE id=?' % TX_TABLE,
            (keep_id,)).fetchone()
        if keep and keep[0] is None:
            inv_tx = _find_inv_tx(conn, serial_id, txn_type, doc_type,
                                  doc_id, line_id)
            if inv_tx is not None:
                conn.execute(
                    'UPDATE %s SET inventory_transaction_id=? WHERE id=?'
                    % TX_TABLE, (inv_tx, keep_id))
        conn.execute(
            "UPDATE %s SET remark = COALESCE(remark, '') || ? WHERE id = ?"
            % TX_TABLE, (' [v419] 合并重复事件 %d 条' % merged, keep_id))
        conn.execute(
            'DELETE FROM %s WHERE serial_id=? AND txn_type=? '
            'AND (doc_type = ? OR (doc_type IS NULL AND ? IS NULL)) '
            'AND doc_id=? AND line_id=? AND id<>?' % TX_TABLE,
            (serial_id, txn_type, doc_type, doc_type, doc_id, line_id, keep_id))
        print('  - [DEDUP] serial=%s %s doc=%s/%s line=%s 合并 %d 条'
              % (serial_id, txn_type, doc_type, doc_id, line_id, merged))
    return len(groups)


def migrate_conn(conn):
    if not _table_exists(conn, TX_TABLE):
        raise RuntimeError('serial_transactions 不存在')
    if _index_exists(conn, INDEX_NAME) and not _duplicate_groups(conn):
        print('[v419] 已存在且无重复，[SKIP]')
        return True
    merged = _do_dedup(conn)
    conn.execute(CREATE_INDEX_SQL)
    print('[v419] 完成（去重组 %d）' % merged)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v419] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v419] 开始: 序列号事件锚点唯一索引')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v419] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _index_exists(conn, INDEX_NAME):
        print('[v419 verify] FAIL: 缺唯一索引 %s' % INDEX_NAME)
        return False
    if _duplicate_groups(conn):
        print('[v419 verify] FAIL: 仍存在重复事件锚点')
        return False
    print('[v419 verify]', 'PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v419 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    conn.execute(DROP_INDEX_SQL)
    print('[v419 rollback] 完成')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v419 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v419 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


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