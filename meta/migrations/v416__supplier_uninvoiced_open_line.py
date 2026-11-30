# -*- coding: utf-8 -*-
"""[v416 2026-11-30] 待开票台账分析口径视图（分析 BO 事实表）

依据:
  docs/specs/spec-analytics-view-bo-ui-2026-11-30.md §5.3 / §10（M2）
  docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §5（F6 / F14）

范围:
  1. 新建只读视图 ``v_supplier_uninvoiced_open_line``：在 v412 基视图
     ``v_supplier_uninvoiced_line`` 之上投影 32 列，供 OLAP 引擎直接聚合。
  2. 过滤零余量行（``ABS(open_qty) > 1e-6``），与列表页 `ABS(open_qty) > ?`
     口径一致（F6：零余量行不可操作，不参与桶/KPI）。
  3. 计算列 ``bucket`` / ``aging_days`` / ``aging_bucket`` 落库，使
     ``GROUP BY bucket`` 与旧页面 SQL 分桶语义一致（直接借鉴 SQL 表达，
     不是第二套业务逻辑：标签与边界仍是 F6/F14 的唯一 owner）。

为什么另建视图而不改建 v412 基视图:
  ``meta/tests/service/test_supplier_uninvoiced_actions.py`` 的开票后断言
  依赖基视图仍能读到 open_qty = 0 的行；基视图必须保持全量，分析口径
  的零行过滤只能发生在投影层。

账龄口径:
  锚点 ``COALESCE(posting_date, promised_date)``，皆空 → ``UNASSIGNED``；
  天数 ``max(0, as_of - anchor)``，边界 30/60/90（与
  ``supplier_uninvoiced_service.classify_aging`` 一致）。

回滚:
  DROP VIEW IF EXISTS ``v_supplier_uninvoiced_open_line``（基视图不受影响）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v416__supplier_uninvoiced_open_line'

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
    l.tenant_id                                   AS tenant_id,
    CASE
        WHEN l.open_qty < -0.000001 THEN 'invoiced_unreceived'
        WHEN l.basis = 'po' THEN 'ordered_unreceived'
        ELSE 'uninvoiced_receipt'
    END                                           AS bucket,
    CAST(MAX(0, julianday(date('now', 'localtime'))
                - julianday(COALESCE(l.posting_date, l.promised_date)))
         AS INTEGER)                              AS aging_days,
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
    'tenant_id', 'bucket', 'aging_days', 'aging_bucket',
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


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v416] 开始: 创建分析口径视图 %s' % VIEW)
    conn = _connect(db_path)
    try:
        conn.execute('DROP VIEW IF EXISTS %s' % VIEW)
        conn.execute(VIEW_DDL)
        print('[v416] CREATE VIEW: %s（过滤零余量行 + 桶/账龄列）' % VIEW)
        conn.commit()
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
        if not _view_exists(conn, VIEW):
            problems.append('缺少视图 %s' % VIEW)
            return _report(problems)
        columns = tuple(row[1] for row in
                        conn.execute('PRAGMA table_info(%s)' % VIEW))
        if columns != EXPECTED_COLUMNS:
            problems.append('列清单不符: %s' % ', '.join(columns))
        if _view_exists(conn, LEDGER_VIEW):
            zero_rows = conn.execute(
                'SELECT COUNT(*) FROM %s WHERE ABS(open_qty) <= ?'
                % VIEW, [ZERO_EPS]).fetchone()[0]
            if zero_rows:
                problems.append('零余量行未过滤: %s 行' % zero_rows)
            bad_bucket = conn.execute(
                "SELECT COUNT(*) FROM %s WHERE bucket NOT IN "
                "('uninvoiced_receipt', 'ordered_unreceived', "
                "'invoiced_unreceived')" % VIEW).fetchone()[0]
            if bad_bucket:
                problems.append('bucket 取值非法 %s 行' % bad_bucket)
            bad_aging = conn.execute(
                "SELECT COUNT(*) FROM %s WHERE aging_days IS NOT NULL "
                'AND aging_days < 0' % VIEW).fetchone()[0]
            if bad_aging:
                problems.append('aging_days 为负 %s 行' % bad_aging)
            orphan_anchor = conn.execute(
                "SELECT COUNT(*) FROM %s WHERE aging_bucket = 'UNASSIGNED' "
                'AND (posting_date IS NOT NULL OR promised_date IS NOT NULL)'
                % VIEW).fetchone()[0]
            if orphan_anchor:
                problems.append('有锚点却标 UNASSIGNED %s 行' % orphan_anchor)
    finally:
        conn.close()

    return _report(problems)


def _report(problems) -> bool:
    if problems:
        for problem in problems:
            print('[v416] FAIL: %s' % problem)
        return False
    print('[v416] PASS: %s（32 列 / 零行过滤 / 桶与账龄口径）' % VIEW)
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v416] 开始回滚: 删除分析口径视图 %s' % VIEW)
    conn = _connect(db_path)
    try:
        conn.execute('DROP VIEW IF EXISTS %s' % VIEW)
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