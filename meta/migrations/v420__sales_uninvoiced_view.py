# -*- coding: utf-8 -*-
"""[v420 2026-12-01] 销售待开票台账视图（CAP-40）

依据:
  docs/specs/plan-domain-capability-consolidation-2026-11-29.md
  §18.14（CAP-40）/ §18.15（验收）/ §21.2（保留含 draft 口径）

范围:
  1. 新建只读视图 ``v_sales_uninvoiced_line``，结构与供应商台账基视图
     ``v_supplier_uninvoiced_line``（v412）同构：每行 = 一个可开票锚点，
     产出 ``base_qty / consumed_qty / draft_qty / open_qty / open_amount``。
  2. 销售侧锚点分四支（B1~B4 的销售镜像）：
       S1 sales_order_line           订单行直开（basis='order'）
       S2 sales_order_schedule       订单计划行（basis='schedule'）
       S3 shipment_line              发货行（basis='shipment'）
       S4 consignment_consumption_line 寄售消耗行（basis='consignment'）
  3. 发票行归因「一票一行只计一次」，优先级：
        shipment_line_id > order_line_id > schedule_id > 寄售消耗行。
     这样 S1（shipment_line_id IS NULL 的订单行直开）与 S3（按发货行归因）
     互不重叠，避免同一张发票被两行台账重复消耗。

口径等价（为什么 schema 里要保留 basis / order_line_id 的取值方式）:
  ``credit_mixin._invoiced_qty_for_order_line`` 旧实现只统计
  ``customer_invoice_lines.order_line_id = ?``（含 draft/submitted/posted）；
  ``_returned_qty_for_order_line`` 只统计 ``source_doc_type='return_shipment'``
  且 ``h.status <> 'cancelled'`` 的 ``SUM(ABS(qty))``。两者都只按「发票行自身
  order_line_id」归集，**不会**计入计划行 / 服务确认 / 寄售行（它们的
  order_line_id 为 NULL）。因此本视图：
    - S1 / S3 行的 ``order_line_id`` 与发票行自身 order_line_id 保持一致
      （S3 用 COALESCE(sl.order_line_id, schedule.line_id)，与
      line_build_mixin 构造发票行时的公式相同）；
    - S2 / S4 行虽然仍带锚点上下文，但 credit_mixin 聚合时用
      ``basis IN ('order','shipment')`` 过滤，保持旧口径数量不变（见 §21.2
      「避免合并口径导致业务数量变化」的风险约束）。
  数量口径拆分：``consumed_qty`` 只取 posted；``draft_qty`` 取
  draft/submitted；两者之和 = 旧实现的「含 draft 已开票量」。
  ``returned_qty`` 保留旧的 ``status <> 'cancelled'``（含 reversed），
  与旧 SQL 完全一致，不在本迁移内修正业务语义。

边界:
  本视图是**数量台账**。金额口径的计划开票（promised_qty 为 NULL 的
  mileage/amount 类计划）仍由 ``sales_order_schedules.billed_amount`` 守卫，
  视图内 ``base_qty`` 记 0，不参与金额校验。

回滚:
  DROP VIEW IF EXISTS ``v_sales_uninvoiced_line``；不改动任何基表。
"""

import sqlite3
from pathlib import Path

from meta.core.doc_flow_schema import POOL_BILLING

MIGRATION_NAME = 'v420__sales_uninvoiced_view'

LEDGER_VIEW = 'v_sales_uninvoiced_line'

#: 发票行归因：优先级 shipment_line_id > order_line_id > schedule_id > 寄售消耗行
_ANCHOR_KIND = """
        CASE
            WHEN l.shipment_line_id IS NOT NULL THEN 'shipment_line'
            WHEN l.order_line_id IS NOT NULL THEN 'sales_order_line'
            WHEN l.schedule_id IS NOT NULL THEN 'sales_order_schedule'
            WHEN l.source_doc_type = 'consignment_consumption'
                THEN 'consignment_consumption_line'
        END
"""

_ANCHOR_ID = """
        CASE
            WHEN l.shipment_line_id IS NOT NULL THEN l.shipment_line_id
            WHEN l.order_line_id IS NOT NULL THEN l.order_line_id
            WHEN l.schedule_id IS NOT NULL THEN l.schedule_id
            WHEN l.source_doc_type = 'consignment_consumption'
                THEN l.source_line_id
        END
"""

SALES_LEDGER_DDL = f"""
CREATE VIEW IF NOT EXISTS {LEDGER_VIEW} AS
WITH invoice_agg AS (
    SELECT
        anchor_kind,
        anchor_id,
        SUM(CASE WHEN status = 'posted' THEN qty ELSE 0 END)          AS consumed_qty,
        SUM(CASE WHEN status IN ('draft', 'submitted') THEN qty ELSE 0 END) AS draft_qty,
        SUM(CASE WHEN source_doc_type = 'return_shipment'
                  AND status <> 'cancelled' THEN ABS(qty) ELSE 0 END) AS returned_qty
    FROM (
        SELECT
            l.qty                     AS qty,
            l.source_doc_type         AS source_doc_type,
            h.status                  AS status,
            {_ANCHOR_KIND}            AS anchor_kind,
            {_ANCHOR_ID}              AS anchor_id
        FROM customer_invoice_lines l
        JOIN customer_invoices h ON h.id = l.invoice_id
    ) attributed
    WHERE anchor_kind IS NOT NULL
    GROUP BY anchor_kind, anchor_id
),
lines AS (
    -- S1 订单行直开（order）
    SELECT
        'sales_order_line'        AS source_object,
        'sales_order_line'        AS anchor_kind,
        sol.id                    AS source_line_id,
        so.id                     AS source_doc_id,
        so.order_no               AS source_doc_no,
        'order_based'             AS match_mode,
        'order'                   AS basis,
        '{POOL_BILLING}'          AS pool,
        so.customer_account_id    AS customer_account_id,
        so.id                     AS order_id,
        sol.id                    AS order_line_id,
        NULL                      AS schedule_id,
        sol.item_id               AS item_id,
        sol.uom_id                AS uom_id,
        COALESCE(sol.qty, 0)      AS base_qty,
        COALESCE(sol.unit_price, 0) AS valuation_price,
        'order'                   AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        COALESCE(so.exchange_rate, 1) AS exchange_rate,
        CAST(NULL AS TEXT)        AS posting_date,
        so.status                 AS anchor_status,
        NULL                      AS promised_date,
        COALESCE(so.org_id, 1)    AS tenant_id
    FROM sales_order_lines sol
    JOIN sales_orders so ON so.id = sol.order_id
    LEFT JOIN currencies cur ON cur.id = so.currency_id

    UNION ALL

    -- S2 订单计划行（schedule）
    SELECT
        'sales_order_schedule'    AS source_object,
        'sales_order_schedule'    AS anchor_kind,
        s.id                      AS source_line_id,
        so.id                     AS source_doc_id,
        so.order_no               AS source_doc_no,
        'schedule_based'          AS match_mode,
        'schedule'                AS basis,
        '{POOL_BILLING}'          AS pool,
        so.customer_account_id    AS customer_account_id,
        so.id                     AS order_id,
        s.line_id                 AS order_line_id,
        s.id                      AS schedule_id,
        sol.item_id               AS item_id,
        sol.uom_id                AS uom_id,
        COALESCE(s.promised_qty, 0) AS base_qty,
        COALESCE(sol.unit_price, 0) AS valuation_price,
        'order'                   AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        COALESCE(so.exchange_rate, 1) AS exchange_rate,
        CAST(NULL AS TEXT)        AS posting_date,
        s.status                  AS anchor_status,
        s.promised_date           AS promised_date,
        COALESCE(so.org_id, 1)    AS tenant_id
    FROM sales_order_schedules s
    JOIN sales_orders so ON so.id = s.order_id
    LEFT JOIN sales_order_lines sol ON sol.id = s.line_id
    LEFT JOIN currencies cur ON cur.id = so.currency_id

    UNION ALL

    -- S3 发货行（shipment）：会计时点取发货日，缺 shipped_at 回退计划日
    SELECT
        'shipment_line'           AS source_object,
        'shipment_line'           AS anchor_kind,
        sl.id                     AS source_line_id,
        sl.delivery_id            AS source_doc_id,
        d.delivery_no             AS source_doc_no,
        'shipment_based'          AS match_mode,
        'shipment'                AS basis,
        '{POOL_BILLING}'          AS pool,
        so.customer_account_id    AS customer_account_id,
        COALESCE(d.order_id, sol.order_id) AS order_id,
        COALESCE(sl.order_line_id, s.line_id) AS order_line_id,
        sl.schedule_id            AS schedule_id,
        COALESCE(sol.item_id, sl.item_id) AS item_id,
        COALESCE(sol.uom_id, sl.uom_id)   AS uom_id,
        COALESCE(sl.qty, 0)       AS base_qty,
        COALESCE(sol.unit_price, 0) AS valuation_price,
        'order'                   AS price_source,
        COALESCE(cur.code, 'CNY') AS currency_code,
        COALESCE(so.exchange_rate, 1) AS exchange_rate,
        CAST(date(COALESCE(d.shipped_at, d.planned_date)) AS TEXT) AS posting_date,
        d.status                  AS anchor_status,
        s.promised_date           AS promised_date,
        COALESCE(so.org_id, 1)    AS tenant_id
    FROM shipment_lines sl
    LEFT JOIN deliveries d ON d.id = sl.delivery_id
    LEFT JOIN sales_order_schedules s ON s.id = sl.schedule_id
    LEFT JOIN sales_order_lines sol
           ON sol.id = COALESCE(sl.order_line_id, s.line_id)
    LEFT JOIN sales_orders so ON so.id = COALESCE(d.order_id, sol.order_id)
    LEFT JOIN currencies cur ON cur.id = so.currency_id

    UNION ALL

    -- S4 寄售消耗行（consignment）
    SELECT
        'consignment_consumption_line' AS source_object,
        'consignment_consumption_line' AS anchor_kind,
        ccl.id                    AS source_line_id,
        cc.id                     AS source_doc_id,
        cc.consumption_no         AS source_doc_no,
        'consignment_based'       AS match_mode,
        'consignment'             AS basis,
        '{POOL_BILLING}'          AS pool,
        cc.customer_account_id    AS customer_account_id,
        NULL                      AS order_id,
        NULL                      AS order_line_id,
        NULL                      AS schedule_id,
        ccl.item_id               AS item_id,
        ccl.uom_id                AS uom_id,
        COALESCE(ccl.qty, 0)      AS base_qty,
        COALESCE(ccl.unit_price, 0) AS valuation_price,
        COALESCE(ccl.price_source, 'manual') AS price_source,
        'CNY'                     AS currency_code,
        1                         AS exchange_rate,
        CAST(cc.consumption_date AS TEXT) AS posting_date,
        cc.status                 AS anchor_status,
        NULL                      AS promised_date,
        COALESCE(cc.tenant_id, 1) AS tenant_id
    FROM customer_consignment_consumption_lines ccl
    LEFT JOIN customer_consignment_consumptions cc ON cc.id = ccl.consumption_id
)
SELECT
    l.source_object || ':' || CAST(l.source_line_id AS TEXT) AS id,
    l.source_object,
    l.source_line_id,
    l.source_doc_id,
    l.source_doc_no,
    l.match_mode,
    l.basis,
    l.pool,
    l.customer_account_id,
    l.order_id,
    l.order_line_id,
    l.schedule_id,
    l.item_id,
    l.uom_id,
    l.base_qty,
    COALESCE(a.consumed_qty, 0) AS consumed_qty,
    l.base_qty - COALESCE(a.consumed_qty, 0) AS open_qty,
    COALESCE(a.draft_qty, 0)    AS draft_qty,
    COALESCE(a.returned_qty, 0) AS returned_qty,
    l.valuation_price,
    l.price_source,
    l.currency_code,
    l.exchange_rate,
    l.posting_date,
    l.anchor_status,
    l.promised_date,
    l.tenant_id,
    (l.base_qty - COALESCE(a.consumed_qty, 0))
        * COALESCE(l.valuation_price, 0) AS open_amount
FROM lines l
LEFT JOIN invoice_agg a
       ON a.anchor_kind = l.anchor_kind
      AND a.anchor_id = l.source_line_id
"""

#: 期望列（顺序即 SELECT 顺序；测试直接比对 PRAGMA table_info 顺序）
EXPECTED_COLUMNS = (
    'id', 'source_object', 'source_line_id', 'source_doc_id', 'source_doc_no',
    'match_mode', 'basis', 'pool', 'customer_account_id', 'order_id',
    'order_line_id', 'schedule_id', 'item_id', 'uom_id', 'base_qty',
    'consumed_qty', 'open_qty', 'draft_qty', 'returned_qty',
    'valuation_price', 'price_source', 'currency_code', 'exchange_rate',
    'posting_date', 'anchor_status', 'promised_date', 'tenant_id',
    'open_amount',
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _view_exists(conn, view):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [view]).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    conn.execute('DROP VIEW IF EXISTS %s' % LEDGER_VIEW)
    conn.execute(SALES_LEDGER_DDL)
    print('[v420] CREATE VIEW: %s（S1~S4 四锚点 + 发票行归因聚合）'
          % LEDGER_VIEW)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v420] 开始: 创建销售待开票台账视图 %s' % LEDGER_VIEW)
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
    if not has_view(conn, LEDGER_VIEW):
        problems.append('缺少视图 %s' % LEDGER_VIEW)
        return _report(problems)
    columns = tuple(table_columns(conn, LEDGER_VIEW))
    if columns != EXPECTED_COLUMNS:
        problems.append('列清单不符: %s' % ', '.join(columns))
    bad_open = conn.execute(
        'SELECT COUNT(*) FROM %s WHERE ABS(open_qty - (base_qty - '
        'consumed_qty)) > 0.000001' % LEDGER_VIEW).fetchone()[0]
    if bad_open:
        problems.append('open_qty 算术不一致 %s 行' % bad_open)
    bad_returned = conn.execute(
        'SELECT COUNT(*) FROM %s WHERE returned_qty < 0'
        % LEDGER_VIEW).fetchone()[0]
    if bad_returned:
        problems.append('returned_qty 为负 %s 行' % bad_returned)
    # 计划行允许带 order_line_id（对齐供应商 B1），由 credit_mixin 的
    # basis 过滤保证口径；寄售行则必须无 order_line_id，否则会污染订单行口径。
    leak = conn.execute(
        "SELECT COUNT(*) FROM %s WHERE basis = 'consignment' "
        'AND order_line_id IS NOT NULL' % LEDGER_VIEW).fetchone()[0]
    if leak:
        problems.append('寄售行带了 order_line_id %s 行' % leak)
    return _report(problems)


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    conn.execute('DROP VIEW IF EXISTS %s' % LEDGER_VIEW)
    return True


def _report(problems) -> bool:
    if problems:
        for problem in problems:
            print('[v420] FAIL: %s' % problem)
        return False
    print('[v420] PASS: %s（28 列 / 四锚点 / 余量算术）' % LEDGER_VIEW)
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v420] 开始回滚: 删除销售待开票台账视图 %s' % LEDGER_VIEW)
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