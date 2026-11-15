"""[v276 2026-11-15] 删除采购发票死规则（W14 R-VI-62）

依据:
  docs/specs/spec-vendor-invoice-object-model-2026-11-11.md §25.11（W14 R-VI-62）

背景:
  v254 播种的 `vendor_invoice_line_to_credit_memo_line`
  （vendor_invoice_line.qty → vendor_invoice_line.qty, pool=billing）
  没有任何编排入口触发（红字方向由 doc_flow_reversal 写 red 边），属死规则；
  保留会被误读为「贷项凭证行由发票行自动派生」，与 SP-08 口径冲突。

范围:
  doc_flow_rule 删除 1 条（若存在引用边则拒绝删除，交人工复核）。

回滚:
  按 v254 原始定义重建该规则行（status=active）。
"""

import sqlite3
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v276__drop_vendor_invoice_dead_rule'

RULE_TABLE = 'doc_flow_rule'
EDGE_TABLE = 'doc_flow_edges'
DEAD_RULE_ID = 'vendor_invoice_line_to_credit_memo_line'

#: v254 原始定义（回滚用）：source_bo, target_bo, source_qty_field, target_qty_field, pool
DEAD_RULE = (
    DEAD_RULE_ID,
    'vendor_invoice_line',
    'vendor_invoice_line',
    'qty',
    'qty',
    'billing',
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _rule_exists(conn):
    row = conn.execute('SELECT 1 FROM %s WHERE rule_id = ?' % RULE_TABLE,
                       [DEAD_RULE_ID]).fetchone()
    return row is not None


def _edge_refs(conn):
    if not _table_exists(conn, EDGE_TABLE):
        return 0
    row = conn.execute('SELECT COUNT(1) FROM %s WHERE rule_id = ?' % EDGE_TABLE,
                       [DEAD_RULE_ID]).fetchone()
    return int(row[0]) if row else 0


def _insert_dead_rule(conn, now):
    conn.execute(
        """
        INSERT INTO doc_flow_rule
            (rule_id, source_bo, target_bo, source_qty_field, target_qty_field,
             pool, status, field_map, split_key, target_line_bo, head_fk_field,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 'active', '{}', '[]', '', '', ?, ?)
        ON CONFLICT(rule_id) DO UPDATE SET status='active',
            updated_at=excluded.updated_at
        """,
        (DEAD_RULE[0], DEAD_RULE[1], DEAD_RULE[2], DEAD_RULE[3], DEAD_RULE[4],
         DEAD_RULE[5], now, now))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v276] 开始: 删除采购发票死规则（W14 R-VI-62）')
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, RULE_TABLE):
            print('[v276] SKIP: %s 表不存在' % RULE_TABLE)
            return True
        refs = _edge_refs(conn)
        if refs > 0:
            raise RuntimeError(
                '规则 %s 仍有 %d 条 doc_flow_edges 引用，拒绝删除（需人工复核）'
                % (DEAD_RULE_ID, refs))
        conn.execute('DELETE FROM %s WHERE rule_id = ?' % RULE_TABLE,
                     [DEAD_RULE_ID])
        conn.commit()
        print('[v276] DELETE: 规则 %s' % DEAD_RULE_ID)
        print('[v276] 完成: 删除采购发票死规则（W14 R-VI-62）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, RULE_TABLE):
            problems.append('缺少表 %s' % RULE_TABLE)
        else:
            if _rule_exists(conn):
                problems.append('死规则 %s 仍存在' % DEAD_RULE_ID)
            if _edge_refs(conn) > 0:
                problems.append('死规则 %s 仍有边引用' % DEAD_RULE_ID)
            for alive in ('po_schedule_to_vendor_invoice_line',
                          'receipt_line_to_vendor_invoice_line'):
                row = conn.execute(
                    'SELECT status FROM %s WHERE rule_id = ?' % RULE_TABLE,
                    [alive]).fetchone()
                if not row:
                    problems.append('在用规则 %s 缺失' % alive)
                elif row[0] != 'active':
                    problems.append('在用规则 %s status=%r' % (alive, row[0]))
    finally:
        conn.close()
    if problems:
        for problem in problems:
            print('[v276] VERIFY FAIL: %s' % problem)
        return False
    print('[v276] VERIFY OK: 死规则已删除，2 条在用规则完整')
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v276] 开始: 回滚（重建 v254 死规则）')
    conn = _connect(db_path)
    try:
        if _table_exists(conn, RULE_TABLE):
            now = datetime.now().isoformat(timespec='seconds')
            _insert_dead_rule(conn, now)
        conn.commit()
        print('[v276] 完成: 已重建规则 %s' % DEAD_RULE_ID)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()