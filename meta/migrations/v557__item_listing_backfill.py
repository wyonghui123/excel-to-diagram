# -*- coding: utf-8 -*-
"""v557 —— item_listings 门店可售回填（M-6，N=90 天口径）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §6 M-6 / §12.2 T11
  · 只对「当前有库存」或「近 90 天有销售」的商品 × 门店建 listed 行，
    避免全量铺开成脏数据；
  · 只落门店（locations.warehouse_role = 'store'）与启用商品
    （items.status='active' 且 structure_role <> 'model'）；
  · 本仓无 POS 销售流水表，销售口径取「出库流水挂 sales_order_line_id」，
    即真实销售订单驱动的出库；后续接入 POS 时在此扩展来源；
  · uq_item_listing_scope 保证幂等：重复执行 INSERT OR IGNORE 不新增。

回滚: 只删本迁移创建的 rule 行（source='rule' AND created_by=本标记），不动手工行。
"""

import sqlite3
from datetime import date, datetime
from pathlib import Path

MIGRATION_NAME = 'v557__item_listing_backfill'

TABLE = 'item_listings'
MARKER = 'migration:v557'
DEFAULT_DAYS = 90

#: 来源一：当前有库存（门店）
STOCK_SQL = """
INSERT OR IGNORE INTO item_listings
    (item_id, location_id, status, source, tenant_id, created_at, created_by)
SELECT DISTINCT ib.item_id, ib.location_id, 'listed', 'rule', ib.tenant_id,
       CURRENT_TIMESTAMP, ?
FROM inventory_balances ib
JOIN locations l
  ON l.id = ib.location_id AND l.tenant_id = ib.tenant_id
JOIN items i
  ON i.id = ib.item_id AND i.tenant_id = ib.tenant_id
WHERE ib.qty_on_hand > 0
  AND l.warehouse_role = 'store'
  AND l.status = 'active'
  AND i.status = 'active'
  AND (i.structure_role IS NULL OR i.structure_role <> 'model')
"""

#: 来源二：近 N 天销售（销售订单驱动的出库流水，门店）
SALES_SQL = """
INSERT OR IGNORE INTO item_listings
    (item_id, location_id, status, source, tenant_id, created_at, created_by)
SELECT DISTINCT it.item_id, it.location_id, 'listed', 'rule', it.tenant_id,
       CURRENT_TIMESTAMP, ?
FROM inventory_transactions it
JOIN locations l
  ON l.id = it.location_id AND l.tenant_id = it.tenant_id
JOIN items i
  ON i.id = it.item_id AND i.tenant_id = it.tenant_id
WHERE it.direction = 'out'
  AND it.sales_order_line_id > 0
  AND date(it.transaction_date) >= date(?, ?)
  AND l.warehouse_role = 'store'
  AND l.status = 'active'
  AND i.status = 'active'
  AND (i.structure_role IS NULL OR i.structure_role <> 'model')
"""


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def backfill_conn(conn, as_of=None, days=DEFAULT_DAYS):
    """执行回填，返回 {'stock': n, 'sales': n, 'total': n}。"""
    as_of = str(as_of or date.today())[:10]
    modifier = '-%d days' % int(days)
    before = conn.total_changes
    conn.execute(STOCK_SQL, (MARKER,))
    stock = conn.total_changes - before
    before = conn.total_changes
    conn.execute(SALES_SQL, (MARKER, as_of, modifier))
    sales = conn.total_changes - before
    print('  + 门店可售回填: 库存来源 %d 行 / 销售来源 %d 行（基准日 %s，N=%d）'
          % (stock, sales, as_of, days))
    return {'stock': stock, 'sales': sales, 'total': stock + sales}


def migrate_conn(conn):
    return backfill_conn(conn) is not None


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v557] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v557] 开始: item_listings 门店可售回填（N=%d）' % DEFAULT_DAYS)
        conn.execute('BEGIN IMMEDIATE')
        backfill_conn(conn)
        conn.commit()
        print('[v557] 迁移提交完成')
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
        if not _has_table(conn, TABLE):
            print('[v557 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE)
            return True
        total, rule_total = conn.execute(
            "SELECT COUNT(*), SUM(CASE WHEN source = 'rule' THEN 1 ELSE 0 END)"
            ' FROM item_listings').fetchone()
        bad = conn.execute(
            "SELECT COUNT(*) FROM item_listings il"
            " LEFT JOIN locations l ON l.id = il.location_id"
            " WHERE il.source = 'rule'"
            " AND (l.id IS NULL OR l.warehouse_role IS NULL"
            "      OR l.warehouse_role <> 'store')").fetchone()[0]
        if bad:
            print('[v557 verify] FAIL: %d 条 rule 行落在非门店位置' % bad)
            return False
        print('[v557 verify] OK: item_listings 共 %d 行（rule %d）'
              % (total, rule_total or 0))
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v557 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        deleted = conn.execute(
            'DELETE FROM item_listings WHERE source = ? AND created_by = ?',
            ('rule', MARKER)).rowcount
        conn.commit()
        print('[v557 rollback] 删除回填行 %d 条' % deleted)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys

    db = sys.argv[1] if len(sys.argv) > 1 else 'data/app.db'
    print('backfill at', datetime.now().isoformat(timespec='seconds'))
    print(migrate(db))