# -*- coding: utf-8 -*-
"""[v417 2026-12-01] 分析视图租户/组织口径分离（M4-T0 方案 B）

依据:
  docs/specs/spec-analytics-view-bo-ui-2026-11-30.md §10（M4-T0）

背景（缺陷链）:
  1. 基视图 ``v_supplier_uninvoiced_line``（v405）把组织当租户：
     ``po.org_id AS tenant_id``，分析视图 v416 原样继承；
  2. OLAP 引擎按登录用户真实租户注入 ``f.tenant_id = ?``；
  3. 前端又把所选组织 ``org_id`` 下推到同一列。
  三者叠加后，只要「用户租户 ≠ 所选组织」，KPI/合计就会被静默过滤为空，
  而明细 ``/list``（只按 org_id 过滤）正常。

本迁移（只改分析投影层，基视图语义不动）:
  1. ``org_id`` 独立成列，取基视图 ``tenant_id``（其语义本来就是组织）；
  2. ``tenant_id`` 改为源单据行的真实租户，从四个锚点表取：
     purchase_order_schedules / receipt_lines / shipment_lines /
     consignment_settlement_lines；
  3. 基视图 v405/v412 保持不变——其它消费方（如 grir_accrual_service）
     仍按 ``tenant_id = org_id`` 的口径使用。

回滚:
  重建 v416 定义（``tenant_id`` 恢复为组织），``org_id`` 列消失。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v417__supplier_uninvoiced_open_line_tenant_org'

LEDGER_VIEW = 'v_supplier_uninvoiced_line'
VIEW = 'v_supplier_uninvoiced_open_line'

#: 零余量阈值，与 supplier_uninvoiced_service.ZERO_EPS 同值
ZERO_EPS = 1e-6

#: 分析视图 SELECT 体（YAML ``view_definition`` 必须与此逐字一致）
VIEW_SQL = """
SELECT
    l.id                                          AS id,
    l.source_object                               AS source_object,
    l.source_line_id                              AS source_line_id,
    l.source_doc_id                               AS source_doc_id,
    l.source_doc_no                               AS source_doc_no,
    l.match_mode                                  AS match_mode,
    l.basis                                       AS basis,
    l.pool                                        AS pool,
    l.supplier_account_id                         AS supplier_account_id,
    l.supplier_party_id                           AS supplier_party_id,
    l.item_id                                     AS item_id,
    l.uom_id                                      AS uom_id,
    l.order_id                                    AS order_id,
    l.order_line_id                               AS order_line_id,
    l.schedule_id                                 AS schedule_id,
    l.base_qty                                    AS base_qty,
    l.consumed_qty                                AS consumed_qty,
    l.open_qty                                    AS open_qty,
    l.draft_qty                                   AS draft_qty,
    l.valuation_price                             AS valuation_price,
    l.price_source                                AS price_source,
    l.currency_code                               AS currency_code,
    l.exchange_rate                               AS exchange_rate,
    l.posting_date                                AS posting_date,
    l.accrual_eligible                            AS accrual_eligible,
    l.open_amount                                 AS open_amount,
    l.anchor_status                               AS anchor_status,
    l.promised_date                               AS promised_date,
    l.tenant_id                                   AS org_id,
    COALESCE(po_s.tenant_id, rl.tenant_id, sl.tenant_id,
             csl.tenant_id)                       AS tenant_id,
    CASE
        WHEN l.open_qty < -0.000001 THEN 'invoiced_unreceived'
        WHEN l.basis = 'po' THEN 'ordered_unreceived'
        ELSE 'uninvoiced_receipt'
    END                                           AS bucket,
    CASE
        WHEN COALESCE(l.posting_date, l.promised_date) IS NULL THEN NULL
        ELSE CAST(MAX(0, julianday(date('now', 'localtime'))
                          - julianday(COALESCE(l.posting_date, l.promised_date)))
                  AS INTEGER)
    END                                           AS aging_days,
    CASE
        WHEN COALESCE(l.posting_date, l.promised_date) IS NULL
            THEN 'UNASSIGNED'
        WHEN MAX(0, julianday(date('now', 'localtime'))
                  - julianday(COALESCE(l.posting_date, l.promised_date))) <= 30
            THEN '0-30'
        WHEN MAX(0, julianday(date('now', 'localtime'))
                  - julianday(COALESCE(l.posting_date, l.promised_date))) <= 60
            THEN '31-60'
        WHEN MAX(0, julianday(date('now', 'localtime'))
                  - julianday(COALESCE(l.posting_date, l.promised_date))) <= 90
            THEN '61-90'
        ELSE '90+'
    END                                           AS aging_bucket
FROM v_supplier_uninvoiced_line l
LEFT JOIN purchase_order_schedules po_s
       ON l.source_object = 'purchase_order_schedule'
      AND po_s.id = l.source_line_id
LEFT JOIN receipt_lines rl
       ON l.source_object = 'receipt_line'
      AND rl.id = l.source_line_id
LEFT JOIN shipment_lines sl
       ON l.source_object = 'shipment_line'
      AND sl.id = l.source_line_id
LEFT JOIN consignment_settlement_lines csl
       ON l.source_object = 'consignment_settlement_line'
      AND csl.id = l.source_line_id
WHERE ABS(l.open_qty) > 0.000001
"""

VIEW_DDL = 'CREATE VIEW IF NOT EXISTS %s AS %s' % (VIEW, VIEW_SQL)

#: 期望列（顺序即 SELECT 顺序；测试直接比对 PRAGMA table_info 顺序）
EXPECTED_COLUMNS = (
    'id', 'source_object', 'source_line_id', 'source_doc_id', 'source_doc_no',
    'match_mode', 'basis', 'pool', 'supplier_account_id', 'supplier_party_id',
    'item_id', 'uom_id', 'order_id', 'order_line_id', 'schedule_id',
    'base_qty', 'consumed_qty', 'open_qty', 'draft_qty', 'valuation_price',
    'price_source', 'currency_code', 'exchange_rate', 'posting_date',
    'accrual_eligible', 'open_amount', 'anchor_status', 'promised_date',
    'org_id', 'tenant_id', 'bucket', 'aging_days', 'aging_bucket',
)

#: 计算列（基视图没有，必须由本视图补齐）
DERIVED_COLUMNS = ('bucket', 'aging_days', 'aging_bucket')


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _view_exists(conn, view):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [view]).fetchone()
    return row is not None


def migrate_conn(conn) -> bool:
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW)
    conn.execute(VIEW_DDL)
    print('[v417] CREATE VIEW: %s（tenant_id 取源单据真实租户）' % VIEW)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v417] 开始: 重定义分析口径视图 %s（org_id / tenant_id 分离）' % VIEW)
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
    if not has_view(conn, VIEW):
        problems.append('缺少视图 %s' % VIEW)
        return _report(problems)
    columns = tuple(table_columns(conn, VIEW))
    if columns != EXPECTED_COLUMNS:
        problems.append('列清单不符: %s' % ', '.join(columns))
        # 列结构不符（如已回滚到 v416）时不再继续做列级校验
        return _report(problems)
    if has_view(conn, LEDGER_VIEW):
        zero_rows = conn.execute(
            'SELECT COUNT(*) FROM %s WHERE ABS(open_qty) <= ?'
            % VIEW, [ZERO_EPS]).fetchone()[0]
        if zero_rows:
            problems.append('零余量行未过滤: %s 行' % zero_rows)
        null_tenant = conn.execute(
            'SELECT COUNT(*) FROM %s WHERE tenant_id IS NULL'
            % VIEW).fetchone()[0]
        if null_tenant:
            problems.append('tenant_id 未能从源单据解析: %s 行' % null_tenant)
        null_org = conn.execute(
            'SELECT COUNT(*) FROM %s WHERE org_id IS NULL'
            % VIEW).fetchone()[0]
        if null_org:
            problems.append('org_id 为空: %s 行' % null_org)
    return _report(problems)


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def _report(problems) -> bool:
    if problems:
        for problem in problems:
            print('[v417] 校验失败: %s' % problem)
        return False
    print('[v417] 校验通过')
    return True


def rollback_conn(conn) -> bool:
    from meta.migrations.v416__supplier_uninvoiced_open_line import (
        VIEW_DDL as PREV_VIEW_DDL,
    )
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW)
    conn.execute(PREV_VIEW_DDL)
    return True


def rollback(db_path: Path) -> bool:
    """回滚到 v416 定义（tenant_id 恢复为组织口径）。"""
    db_path = Path(db_path)
    print('[v417] 回滚: 恢复 v416 定义 %s' % VIEW)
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