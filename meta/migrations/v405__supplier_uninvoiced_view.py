# -*- coding: utf-8 -*-
"""[v405 2026-11-29] 待开票台账视图（D1 唯一算术真源）

依据:
  docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md
  §2.1 字段 / §2.2 四分支 / §2.3 consumed 关联子查询 / §2.5 暂估兼容列

范围:
  1. v_supplier_uninvoiced_line：一行 = 一个可开票锚点（B1-B4）。
     - base_qty 四分支各自只在本视图出现一次；
     - consumed_qty 用关联子查询读取 v_doc_flow_consumed_qty（不裸 JOIN，避免多
       source_item 行放大）；
     - open_qty = base_qty - consumed_qty（可负）；open_amount = open_qty × 单价；
     - M5 暂估兼容列（valuation_price / price_source / currency_code /
       exchange_rate / posting_date / accrual_eligible / open_amount）一次性预留。
  2. v_vendor_invoice_negative_open 改指向本视图（v272 的旧公式退役）：
     不再分别复制收货行 / 计划行算术，统一按 open_qty < -0.000001 投影。

非目标（本迁移不做）:
  - B5 委外收货行（不纳入，见 Spec §2.4）；
  - vendor_accounts.invoice_match_mode（见 v406）。

回滚:
  DROP VIEW v_supplier_uninvoiced_line，并把 v_vendor_invoice_negative_open
  恢复为 v272 原定义（本文件内联保留旧 DDL，避免依赖已执行历史）。
"""

import sqlite3
from pathlib import Path

from meta.core.doc_flow_schema import POOL_AP_MATCH, POOL_BILLING

MIGRATION_NAME = 'v405__supplier_uninvoiced_view'

LEDGER_VIEW = 'v_supplier_uninvoiced_line'
NEGATIVE_VIEW = 'v_vendor_invoice_negative_open'

# ---------------------------------------------------------------- B1-B4 分支
# 说明：每分支只产出「基数 + 已消耗 + 维度 + 暂估兼容列」的原生值；
# open_qty / open_amount 在 CTE 外层统一计算一次，保证余量算术唯一。
LEDGER_DDL = f"""
CREATE VIEW IF NOT EXISTS {LEDGER_VIEW} AS
WITH supplier_map AS (
    SELECT pr.party2_id AS party_id,
           va.id        AS account_id
    FROM vendor_accounts va
    JOIN party_relations pr ON pr.id = va.relation_id
    WHERE COALESCE(pr.role, 'vendor') = 'vendor'
),
lines AS (
    -- B1 订单计划行 → 催票（billing）
    SELECT
        'purchase_order_schedule' AS source_object,
        s.id                      AS source_line_id,
        po.id                     AS source_doc_id,
        po.order_no               AS source_doc_no,
        'po_based'                AS match_mode,
        'po'                      AS basis,
        '{POOL_BILLING}'          AS pool,
        COALESCE(po.supplier_account_id, sm.account_id) AS supplier_account_id,
        po.supplier_party_id      AS supplier_party_id,
        pol.item_id               AS item_id,
        pol.uom_id                AS uom_id,
        po.id                     AS order_id,
        pol.id                    AS order_line_id,
        s.id                      AS schedule_id,
        MAX(COALESCE(s.promised_qty, 0) - COALESCE(s.returned_qty, 0), 0) AS base_qty,
        COALESCE((SELECT SUM(c.consumed_qty)
                    FROM v_doc_flow_consumed_qty c
                   WHERE c.source_bo = 'purchase_order_schedule'
                     AND c.source_id = CAST(s.id AS TEXT)
                     AND c.pool = '{POOL_BILLING}'), 0) AS consumed_qty,
        COALESCE((SELECT SUM(vl.qty)
                    FROM vendor_invoice_lines vl
                    JOIN vendor_invoices vi ON vi.id = vl.invoice_id
                   WHERE vl.schedule_id = s.id
                     AND vi.status IN ('draft', 'submitted')), 0) AS draft_qty,
        pol.unit_price            AS valuation_price,
        'po'                      AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        COALESCE(po.exchange_rate, 1) AS exchange_rate,
        NULL                      AS posting_date,
        0                         AS accrual_eligible,
        s.status                  AS anchor_status,
        s.promised_date           AS promised_date,
        po.org_id                 AS tenant_id
    FROM purchase_order_schedules s
    JOIN purchase_orders po ON po.id = s.order_id
    LEFT JOIN purchase_order_lines pol ON pol.id = s.line_id
    LEFT JOIN currencies cur ON cur.id = po.currency_id
    LEFT JOIN supplier_map sm ON sm.party_id = po.supplier_party_id

    UNION ALL

    -- B2 收货行 → 可计提（ap_match）
    SELECT
        'receipt_line'            AS source_object,
        r.id                      AS source_line_id,
        rc.id                     AS source_doc_id,
        rc.receipt_no             AS source_doc_no,
        'gr_based'                AS match_mode,
        'receipt'                 AS basis,
        '{POOL_AP_MATCH}'         AS pool,
        COALESCE(po.supplier_account_id, sm.account_id) AS supplier_account_id,
        COALESCE(po.supplier_party_id, rc.supplier_party_id) AS supplier_party_id,
        pol.item_id               AS item_id,
        pol.uom_id                AS uom_id,
        po.id                     AS order_id,
        pol.id                    AS order_line_id,
        r.schedule_id             AS schedule_id,
        MAX(COALESCE(r.qty_received, 0)
            - CASE WHEN LOWER(COALESCE(r.rejection_disposition, ''))
                        IN ('return_to_supplier', 'scrap')
                   THEN COALESCE(r.qty_rejected, 0) ELSE 0 END, 0) AS base_qty,
        COALESCE((SELECT SUM(c.consumed_qty)
                    FROM v_doc_flow_consumed_qty c
                   WHERE c.source_bo = 'receipt_line'
                     AND c.source_id = CAST(r.id AS TEXT)
                     AND c.pool = '{POOL_AP_MATCH}'), 0) AS consumed_qty,
        COALESCE((SELECT SUM(vl.qty)
                    FROM vendor_invoice_lines vl
                    JOIN vendor_invoices vi ON vi.id = vl.invoice_id
                   WHERE vl.receipt_line_id = r.id
                     AND vi.status IN ('draft', 'submitted')), 0) AS draft_qty,
        pol.unit_price            AS valuation_price,
        'po'                      AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        COALESCE(po.exchange_rate, 1) AS exchange_rate,
        rc.receipt_date           AS posting_date,
        1                         AS accrual_eligible,
        r.status                  AS anchor_status,
        s.promised_date           AS promised_date,
        po.org_id                 AS tenant_id
    FROM receipt_lines r
    LEFT JOIN receipts rc ON rc.id = r.receipt_id
    LEFT JOIN purchase_order_schedules s ON s.id = r.schedule_id
    LEFT JOIN purchase_orders po ON po.id = s.order_id
    LEFT JOIN purchase_order_lines pol ON pol.id = r.order_line_id
    LEFT JOIN currencies cur ON cur.id = po.currency_id
    LEFT JOIN supplier_map sm
           ON sm.party_id = COALESCE(po.supplier_party_id, rc.supplier_party_id)

    UNION ALL

    -- B3 直发发运行 → 不可计提（ap_match，待 V-7）
    SELECT
        'shipment_line'           AS source_object,
        sl.id                     AS source_line_id,
        d.id                      AS source_doc_id,
        d.delivery_no             AS source_doc_no,
        'shipment_based'          AS match_mode,
        'shipment'                AS basis,
        '{POOL_AP_MATCH}'         AS pool,
        COALESCE(po.supplier_account_id, sm.account_id) AS supplier_account_id,
        COALESCE(d.from_party_id, po.supplier_party_id) AS supplier_party_id,
        pol.item_id               AS item_id,
        pol.uom_id                AS uom_id,
        po.id                     AS order_id,
        pol.id                    AS order_line_id,
        NULL                      AS schedule_id,
        MAX(COALESCE(sl.qty, 0), 0) AS base_qty,
        COALESCE((SELECT SUM(c.consumed_qty)
                    FROM v_doc_flow_consumed_qty c
                   WHERE c.source_bo = 'shipment_line'
                     AND c.source_id = CAST(sl.id AS TEXT)
                     AND c.pool = '{POOL_AP_MATCH}'), 0) AS consumed_qty,
        COALESCE((SELECT SUM(vl.qty)
                    FROM vendor_invoice_lines vl
                    JOIN vendor_invoices vi ON vi.id = vl.invoice_id
                   WHERE vl.shipment_line_id = sl.id
                     AND vi.status IN ('draft', 'submitted')), 0) AS draft_qty,
        pol.unit_price            AS valuation_price,
        'po'                      AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        COALESCE(po.exchange_rate, 1) AS exchange_rate,
        NULL                      AS posting_date,
        0                         AS accrual_eligible,
        d.status                  AS anchor_status,
        NULL                      AS promised_date,
        po.org_id                 AS tenant_id
    FROM shipment_lines sl
    LEFT JOIN deliveries d ON d.id = sl.delivery_id
    LEFT JOIN purchase_order_lines pol ON pol.id = sl.order_line_id
    LEFT JOIN purchase_orders po
           ON po.id = COALESCE(d.order_id, pol.order_id)
    LEFT JOIN currencies cur ON cur.id = po.currency_id
    LEFT JOIN supplier_map sm
           ON sm.party_id = COALESCE(d.from_party_id, po.supplier_party_id)

    UNION ALL

    -- B4 寄售结算行 → 可计提（ap_match）
    SELECT
        'consignment_settlement_line' AS source_object,
        csl.id                    AS source_line_id,
        cs.id                     AS source_doc_id,
        cs.settlement_no          AS source_doc_no,
        'consignment_based'       AS match_mode,
        'consignment'             AS basis,
        '{POOL_AP_MATCH}'         AS pool,
        COALESCE(sm.account_id, NULL) AS supplier_account_id,
        cs.supplier_party_id      AS supplier_party_id,
        ccl.item_id               AS item_id,
        ccl.uom_id                AS uom_id,
        NULL                      AS order_id,
        NULL                      AS order_line_id,
        NULL                      AS schedule_id,
        MAX(COALESCE(ccl.qty, 0), 0) AS base_qty,
        COALESCE((SELECT SUM(c.consumed_qty)
                    FROM v_doc_flow_consumed_qty c
                   WHERE c.source_bo = 'consignment_settlement_line'
                     AND c.source_id = CAST(csl.id AS TEXT)
                     AND c.pool = '{POOL_AP_MATCH}'), 0) AS consumed_qty,
        COALESCE((SELECT SUM(vl.qty)
                    FROM vendor_invoice_lines vl
                    JOIN vendor_invoices vi ON vi.id = vl.invoice_id
                   WHERE vl.consignment_settlement_line_id = csl.id
                     AND vi.status IN ('draft', 'submitted')), 0) AS draft_qty,
        ccl.unit_price            AS valuation_price,
        ccl.price_source          AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        1                         AS exchange_rate,
        cc.consumption_date       AS posting_date,
        1                         AS accrual_eligible,
        cs.status                 AS anchor_status,
        NULL                      AS promised_date,
        cs.org_id                 AS tenant_id
    FROM consignment_settlement_lines csl
    JOIN consignment_settlements cs ON cs.id = csl.settlement_id
    JOIN consignment_consumption_lines ccl ON ccl.id = csl.consumption_line_id
    LEFT JOIN consignment_consumptions cc ON cc.id = ccl.consignment_id
    LEFT JOIN currencies cur ON cur.id = cs.currency_id
    LEFT JOIN supplier_map sm ON sm.party_id = cs.supplier_party_id
)
SELECT
    source_object || ':' || CAST(source_line_id AS TEXT) AS id,
    source_object,
    source_line_id,
    source_doc_id,
    source_doc_no,
    match_mode,
    basis,
    pool,
    supplier_account_id,
    supplier_party_id,
    item_id,
    uom_id,
    order_id,
    order_line_id,
    schedule_id,
    base_qty,
    consumed_qty,
    base_qty - consumed_qty AS open_qty,
    draft_qty,
    valuation_price,
    price_source,
    currency_code,
    exchange_rate,
    posting_date,
    accrual_eligible,
    CASE WHEN valuation_price IS NULL THEN NULL
         ELSE (base_qty - consumed_qty) * valuation_price END AS open_amount,
    anchor_status,
    promised_date,
    tenant_id
FROM lines
"""

# v272 原定义（仅回滚用）：保持与本文件改动前一致
_LEGACY_NEGATIVE_DDL = f"""
CREATE VIEW IF NOT EXISTS {NEGATIVE_VIEW} AS
SELECT
    'receipt_line' AS source_bo,
    r.id           AS source_id,
    '{POOL_AP_MATCH}'     AS pool,
    (COALESCE(r.qty_received, 0) - COALESCE(r.qty_rejected, 0))
        - COALESCE(c.consumed_qty, 0) AS open_qty
FROM receipt_lines r
LEFT JOIN v_doc_flow_consumed_qty c
    ON c.source_bo = 'receipt_line'
   AND c.source_id = CAST(r.id AS TEXT)
   AND c.pool = '{POOL_AP_MATCH}'
WHERE (COALESCE(r.qty_received, 0) - COALESCE(r.qty_rejected, 0))
        - COALESCE(c.consumed_qty, 0) < -0.000001
UNION ALL
SELECT
    'purchase_order_schedule' AS source_bo,
    s.id                      AS source_id,
    '{POOL_BILLING}'                 AS pool,
    COALESCE(s.promised_qty, 0) - COALESCE(c.consumed_qty, 0) AS open_qty
FROM purchase_order_schedules s
LEFT JOIN v_doc_flow_consumed_qty c
    ON c.source_bo = 'purchase_order_schedule'
   AND c.source_id = CAST(s.id AS TEXT)
   AND c.pool = '{POOL_BILLING}'
WHERE COALESCE(s.promised_qty, 0) - COALESCE(c.consumed_qty, 0) < -0.000001
"""

# 负余量告警：统一改读台账视图（旧公式退役）
NEGATIVE_DDL = f"""
DROP VIEW IF EXISTS {NEGATIVE_VIEW};
CREATE VIEW {NEGATIVE_VIEW} AS
SELECT
    source_object   AS source_bo,
    source_line_id  AS source_id,
    pool            AS pool,
    open_qty        AS open_qty
FROM {LEDGER_VIEW}
WHERE open_qty < -0.000001
"""


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _view_exists(conn, view):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [view]).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    conn.execute(LEDGER_DDL)
    print('[v405] CREATE VIEW: %s' % LEDGER_VIEW)
    conn.executescript(NEGATIVE_DDL)
    print('[v405] REBUILD VIEW: %s -> %s' % (NEGATIVE_VIEW, LEDGER_VIEW))
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v405] 开始: 待开票台账视图')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import has_view, table_columns
    problems = []
    for view in (LEDGER_VIEW, NEGATIVE_VIEW):
        if not has_view(conn, view):
            problems.append('缺少视图 %s' % view)
    if has_view(conn, LEDGER_VIEW):
        cols = set(table_columns(conn, LEDGER_VIEW))
        required = {'open_qty', 'base_qty', 'consumed_qty', 'valuation_price',
                    'price_source', 'currency_code', 'exchange_rate',
                    'posting_date', 'accrual_eligible', 'open_amount',
                    'draft_qty'}
        missing = required - cols
        if missing:
            problems.append('视图缺列: %s' % ', '.join(sorted(missing)))
    if problems:
        for problem in problems:
            print('[v405] FAIL: %s' % problem)
        return False
    print('[v405] PASS: %s / %s 齐备' % (LEDGER_VIEW, NEGATIVE_VIEW))
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    # 先删依赖方视图（PG 不允许删被依赖视图）
    conn.execute('DROP VIEW IF EXISTS %s' % NEGATIVE_VIEW)
    conn.execute('DROP VIEW IF EXISTS %s' % LEDGER_VIEW)
    conn.execute(_LEGACY_NEGATIVE_DDL)
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v405] 开始回滚: 删除台账视图并恢复负余量旧定义')
    conn = _connect(db_path)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)