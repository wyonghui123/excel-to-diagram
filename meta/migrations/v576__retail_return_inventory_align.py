# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 视图重建 / ALTER 加列按平台既有口径直写 DDL（同 v575）。
"""v576 —— 零售 R5 交付后修复：库存写锚点对齐与期限单源（§12.7.14）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.14
  · D-R91 退货处置落账只走物理写锚点（deliveries / delivery_lines、
    inventory_issues / inventory_issue_lines），不再写只读视图 receipts / receipt_lines；
  · D-R92 目标库存状态结构化：delivery_lines.target_stock_status、
    inventory_issue_lines.target_stock_status；
  · D-R93 行级幂等：inventory_issue_lines.source_line_id；
  · D-R94 超窗判定单源：v_retail_returnable_lines 使用本地营业日（day_cutoff_time）
    并新增 price_adjust_window_ok，服务只读视图结果。

幂等: ALTER 列按列存在性跳过；视图 DROP + CREATE。
回滚: 删除新增列（SQLite 需重建表，仅文档说明）+ 还原 3 个视图为 v575 定义。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v576__retail_return_inventory_align'

VIEW_RECEIPTS = 'receipts'
VIEW_RECEIPT_LINES = 'receipt_lines'
VIEW_RETURNABLE = 'v_retail_returnable_lines'

REQUIRED_COLUMNS = {
    'delivery_lines': ('target_stock_status',),
    'inventory_issue_lines': ('source_line_id', 'target_stock_status'),
}

#: 与 meta/schemas/receipt.yaml view_definition 逐字一致
VIEW_RECEIPTS_SQL = """
SELECT d.id,
       d.delivery_no AS receipt_no,
       d.document_type_id,
       d.planned_date AS receipt_date,
       d.arrived_at AS actual_arrival_date,
       d.source_doc_type,
       d.source_doc_id,
       d.source_doc_no,
       CASE WHEN d.source_doc_type = 'unordered'
            THEN d.from_party_id END AS received_from_party_id,
       d.reason_code,
       CASE WHEN COALESCE(d.source_doc_type, '') <> 'unordered'
            THEN d.from_party_id END AS supplier_party_id,
       d.asn_no AS supplier_delivery_no,
       d.org_id,
       d.purchase_org_id,
       d.inventory_org_id,
       d.to_location_id AS deliver_to_location_id,
       d.project_id,
       d.received_by,
       d.status,
       d.reversal_of_id AS reversal_of_receipt_id,
       COALESCE(d.return_to, 'supplier') AS return_to,
       d.reversed_at,
       d.remark,
       d.created_at,
       d.updated_at,
       d.tenant_id
FROM deliveries d
WHERE (d.doc_type IN ('purchase_delivery', 'purchase_return', 'retail_return')
       OR (d.doc_type = 'sales_return' AND d.source_doc_type = 'sales_return')
       OR (d.doc_type = 'internal_transfer'
           AND d.title_transfer_point = 'arrival'))
""".strip()

#: 与 meta/schemas/receipt_line.yaml view_definition 逐字一致（新增 target_stock_status）
VIEW_RECEIPT_LINES_SQL = """
SELECT l.id,
       l.delivery_id AS receipt_id,
       CAST(l.line_no AS TEXT) AS line_no,
       l.schedule_id,
       l.source_line_id,
       l.order_id,
       l.order_line_id,
       l.charge_basis,
       l.asset_category_code,
       l.capitalization_flag,
       l.asset_card_status,
       l.item_id,
       l.project_task_id,
       l.uom_id,
       COALESCE(l.arrived_qty, 0) AS qty_received,
       COALESCE(l.rejected_qty, 0) AS qty_rejected,
       l.accepted_amount AS accepted_amount,
       l.rejection_reason_code,
       l.rejection_disposition,
       l.work_order_operation_id,
       l.defect_type,
       l.lot_no,
       l.serial_no,
       l.hu_no,
       l.hu_type,
       l.putaway_location_id,
       l.target_stock_status,
       l.status,
       l.reversal_of_line_id,
       l.created_at,
       l.updated_at,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT d.id FROM deliveries d
    WHERE (d.doc_type IN ('purchase_delivery', 'purchase_return', 'retail_return')
           OR (d.doc_type = 'sales_return' AND d.source_doc_type = 'sales_return')
           OR (d.doc_type = 'internal_transfer'
               AND d.title_transfer_point = 'arrival')))
""".strip()

#: 可退量投影（D-R81）+ 期限判定单源（D-R94：本地营业日 day_cutoff_time + 价保窗口）
VIEW_RETURNABLE_SQL = """
SELECT
    l.id                                AS original_line_id,
    l.transaction_id                    AS original_transaction_id,
    t.store_id                          AS store_id,
    t.business_date                     AS business_date,
    t.receipt_no                        AS receipt_no,
    l.line_no                           AS line_no,
    l.item_id                           AS item_id,
    l.uom_id                            AS uom_id,
    l.quantity                          AS sold_qty,
    COALESCE(r.returned_qty, 0)         AS returned_qty,
    l.quantity - COALESCE(r.returned_qty, 0) AS returnable_qty,
    l.line_net                          AS line_net,
    COALESCE(r.returned_net, 0)         AS returned_net,
    l.line_net - COALESCE(r.returned_net, 0) AS remaining_net,
    l.unit_price                        AS unit_price,
    l.tax_code_id                       AS tax_code_id,
    l.tax_amount                        AS tax_amount,
    sp.return_window_days               AS return_window_days,
    sp.price_adjust_window_days         AS price_adjust_window_days,
    CASE
        WHEN sp.return_window_days IS NULL OR sp.return_window_days = 0 THEN 1
        WHEN CAST(julianday(CASE
                WHEN time('now', 'localtime') < COALESCE(NULLIF(sp.day_cutoff_time, ''), '00:00')
                THEN date('now', 'localtime', '-1 day')
                ELSE date('now', 'localtime') END) - julianday(t.business_date) AS INTEGER)
             <= sp.return_window_days THEN 1
        ELSE 0
    END                                 AS window_ok,
    CASE
        WHEN sp.price_adjust_window_days IS NULL OR sp.price_adjust_window_days = 0 THEN 1
        WHEN CAST(julianday(CASE
                WHEN time('now', 'localtime') < COALESCE(NULLIF(sp.day_cutoff_time, ''), '00:00')
                THEN date('now', 'localtime', '-1 day')
                ELSE date('now', 'localtime') END) - julianday(t.business_date) AS INTEGER)
             <= sp.price_adjust_window_days THEN 1
        ELSE 0
    END                                 AS price_adjust_window_ok,
    l.tenant_id                         AS tenant_id
FROM retail_transaction_lines l
JOIN retail_transactions t
  ON t.id = l.transaction_id
 AND t.status = 'posted'
 AND t.tenant_id = l.tenant_id
LEFT JOIN (
    SELECT
        rl.original_line_id             AS original_line_id,
        SUM(rl.quantity)                AS returned_qty,
        SUM(rl.line_refund_amount)      AS returned_net,
        rl.tenant_id                    AS tenant_id
    FROM retail_return_lines rl
    JOIN retail_returns rh
      ON rh.id = rl.retail_return_id
     AND rh.status = 'posted'
     AND rh.reversal_of_return_id IS NULL
     AND rh.tenant_id = rl.tenant_id
    WHERE rl.original_line_id IS NOT NULL
    GROUP BY rl.original_line_id, rl.tenant_id
) r
  ON r.original_line_id = l.id
 AND r.tenant_id = l.tenant_id
LEFT JOIN store_profiles sp
  ON sp.location_id = t.store_id
 AND sp.tenant_id = l.tenant_id
""".strip()


def _column_names(conn, table):
    try:
        return [row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()]
    except sqlite3.Error:
        return []


def _has_table(conn, table):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') "
        "AND name = ?", (table,)).fetchone()
    return row is not None


def migrate_conn(conn):
    for table, columns in REQUIRED_COLUMNS.items():
        if not _has_table(conn, table):
            continue
        existing = set(_column_names(conn, table))
        for column in columns:
            if column in existing:
                continue
            column_type = 'INTEGER' if column.endswith('_id') else 'VARCHAR(20)'
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                         % (table, column, column_type))
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_RECEIPT_LINES)
    conn.execute('CREATE VIEW %s AS %s' % (VIEW_RECEIPT_LINES, VIEW_RECEIPT_LINES_SQL))
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_RECEIPTS)
    conn.execute('CREATE VIEW %s AS %s' % (VIEW_RECEIPTS, VIEW_RECEIPTS_SQL))
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_RETURNABLE)
    conn.execute('CREATE VIEW %s AS %s' % (VIEW_RETURNABLE, VIEW_RETURNABLE_SQL))
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v576] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v576] 开始: 零售 R5 库存写锚点对齐 / 期限单源')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v576] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        for table, columns in REQUIRED_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺表 %s' % table)
                continue
            existing = set(_column_names(conn, table))
            missing = [c for c in columns if c not in existing]
            if missing:
                problems.append('%s 缺列 %s' % (table, ','.join(missing)))
        for view in (VIEW_RECEIPTS, VIEW_RECEIPT_LINES, VIEW_RETURNABLE):
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
                (view,)).fetchone()
            if not row:
                problems.append('缺视图 %s' % view)
                continue
            sql = row[0] or ''
            if view in (VIEW_RECEIPTS, VIEW_RECEIPT_LINES) and 'retail_return' not in sql:
                problems.append('视图 %s 未纳入 retail_return' % view)
            if view == VIEW_RETURNABLE and 'price_adjust_window_ok' not in sql:
                problems.append('视图 %s 缺 price_adjust_window_ok' % view)
        if problems:
            print('[v576] 校验失败: %s' % '; '.join(problems))
            return False
        return True
    finally:
        conn.close()
