# -*- coding: utf-8 -*-
"""[v412 2026-11-30] 待开票台账 B3 会计时点（发货日）

依据:
  docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md
  §13.7（V-10）/ §7.7

范围:
  1. 重建 v_supplier_uninvoiced_line：只改 B3（shipment_line 分支）的
     posting_date，由 NULL 改为 date(COALESCE(d.shipped_at, d.planned_date))；
     其余分支 / 列 / 负余量视图与 v405 完全一致（本文件内联完整复制视图 SQL，
     不 import v405，保证迁移可独立重放）。
  2. 基数口径不变（V-11：B3 仍用计划量，不新增 shipped_qty）。

非目标（本迁移不做）:
  - B5 委外收货行（不纳入，见 Spec §2.4 / V-2）；
  - B3 计提（accrual_eligible 仍为 0，见 V-7）。

回滚:
  重建为 v405 口径（B3 posting_date 为 NULL）；负余量视图定义不变。

留痕:
  Spec 原定 v409；批次 F 已预留 v409（CAP-25 period_close_status）、v410 已落
  activity_log、v411 为 CAP-26 条件号，故按递增顺延取 v412。
"""

import sqlite3
from pathlib import Path

from meta.core.doc_flow_schema import POOL_AP_MATCH, POOL_BILLING

MIGRATION_NAME = 'v412__supplier_uninvoiced_view_shipment_date'

LEDGER_VIEW = 'v_supplier_uninvoiced_line'

#: V-10：B3 会计时点取发货日，缺 shipped_at 时回退计划日
B3_POSTING_DATE = 'date(COALESCE(d.shipped_at, d.planned_date))'
#: v405 口径（B3 posting_date 为 NULL），仅回滚用
LEGACY_B3_POSTING_DATE = 'NULL'

# ---------------------------------------------------------------- B1-B4 分支
# 说明：每分支只产出「基数 + 已消耗 + 维度 + 暂估兼容列」的原生值；
# open_qty / open_amount 在 CTE 外层统一计算一次，保证余量算术唯一。
_LEDGER_DDL_TEMPLATE = f"""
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

    -- B3 直发发运行 → 不可计提（ap_match，V-7）；会计时点取发货日（V-10）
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
        __B3_POSTING_DATE__       AS posting_date,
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

LEDGER_DDL = _LEDGER_DDL_TEMPLATE.replace(
    '__B3_POSTING_DATE__', B3_POSTING_DATE)
#: v405 口径（B3 posting_date 为 NULL），仅回滚用
LEGACY_LEDGER_DDL = _LEDGER_DDL_TEMPLATE.replace(
    '__B3_POSTING_DATE__', LEGACY_B3_POSTING_DATE)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _view_exists(conn, view):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [view]).fetchone()
    return row is not None


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    # PG: CREATE VIEW IF NOT EXISTS 由兼容层改写为 CREATE OR REPLACE VIEW，
    # 避免 DROP 被负余量视图依赖阻塞；SQLite 不支持 OR REPLACE，仍先 DROP。
    if not getattr(conn, 'is_pg_shim', False):
        conn.execute('DROP VIEW IF EXISTS %s' % LEDGER_VIEW)
    conn.execute(LEDGER_DDL)
    print('[v412] REBUILD VIEW: %s (B3 posting_date = %s)'
          % (LEDGER_VIEW, B3_POSTING_DATE))
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v412] 开始: B3 会计时点（发货日）')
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
    from meta.migrations._migration_schema import has_table, has_view, table_columns, view_sql
    problems = []
    if not has_view(conn, LEDGER_VIEW):
        problems.append('缺少视图 %s' % LEDGER_VIEW)
    else:
        cols = set(table_columns(conn, LEDGER_VIEW))
        required = {'open_qty', 'base_qty', 'consumed_qty', 'valuation_price',
                    'price_source', 'currency_code', 'exchange_rate',
                    'posting_date', 'accrual_eligible', 'open_amount',
                    'draft_qty'}
        missing = required - cols
        if missing:
            problems.append('视图缺列: %s' % ', '.join(sorted(missing)))
        if not getattr(conn, 'is_pg_shim', False):
            ddl = ' '.join((view_sql(conn, LEDGER_VIEW) or '').split())
            if 'COALESCE(d.shipped_at, d.planned_date)' not in ddl:
                problems.append('B3 posting_date 未取发货日')
        if has_table(conn, 'deliveries'):
            bad_date = conn.execute(
                'SELECT COUNT(*) FROM %s v '
                'JOIN deliveries d ON d.id = v.source_doc_id '
                "WHERE v.source_object = 'shipment_line' "
                '  AND (d.shipped_at IS NOT NULL '
                '       OR d.planned_date IS NOT NULL) '
                '  AND v.posting_date IS NULL' % LEDGER_VIEW).fetchone()[0]
            if bad_date:
                problems.append('B3 发货日缺失 %s 行' % bad_date)
            bad_accrual = conn.execute(
                'SELECT COUNT(*) FROM %s '
                "WHERE source_object = 'shipment_line' "
                '  AND accrual_eligible <> 0' % LEDGER_VIEW).fetchone()[0]
            if bad_accrual:
                problems.append('B3 不应计提 %s 行' % bad_accrual)
    if problems:
        for problem in problems:
            print('[v412] FAIL: %s' % problem)
        return False
    print('[v412] PASS: %s B3 posting_date 取发货日' % LEDGER_VIEW)
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    if not getattr(conn, 'is_pg_shim', False):
        conn.execute('DROP VIEW IF EXISTS %s' % LEDGER_VIEW)
    conn.execute(LEGACY_LEDGER_DDL)
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v412] 开始回滚: B3 posting_date 恢复 NULL')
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