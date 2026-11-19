# -*- coding: utf-8 -*-
"""[v297 2026-11-19] 收货统一到交付模型（阶段二 M2）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §4.2 / §4.3 / §6
  docs/specs/spec-unified-delivery-phase2-2026-11-19/spec.md §6（M2 锁定原则）

范围:
  1. deliveries / delivery_lines 补齐收货侧所需列（不新建物理表）。
  2. 旧表降级：receipts / receipt_lines 在确认为空后改为只读兼容视图，
     数据源 deliveries / delivery_lines；非空则中止（安全阀）。
  3. 重建 transfer_shipments / transfer_shipment_lines 兼容视图，补
     title_transfer_point='departure' 过滤（避免与调拨收货（arrival）串台）。

口径:
  · doc_type：采购收货 purchase_delivery / 销售退货 sales_return /
    采购退货（退货出库）purchase_return / 调拨收货 internal_transfer。
  · 调拨发运与调拨收货共用 doc_type='internal_transfer'，以
    title_transfer_point 区分：departure=发货、arrival=收货。

幂等:
  列 / 视图均先查后用，重复执行打印 [SKIP]。

回滚:
  DROP 两个兼容视图 → 重建旧的 receipts / receipt_lines 空表
  → 删除 deliveries / delivery_lines 追加列（SQLite 不支持删列，保留并注释）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v297__receipt_unified_delivery'

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
OLD_HEADER = 'receipts'
OLD_LINE = 'receipt_lines'
SHIP_HEADER = 'transfer_shipments'
SHIP_LINE = 'transfer_shipment_lines'

#: deliveries 追加列（收货头自有语义）
HEADER_COLUMNS = (
    ('document_type_id', 'INTEGER'),
    ('inventory_org_id', 'INTEGER'),
    ('return_to', 'VARCHAR(20)'),
)

#: delivery_lines 追加列
LINE_COLUMNS = (
    ('order_id', 'INTEGER'),
    ('project_task_id', 'INTEGER'),
    ('source_line_id', 'INTEGER'),
)

#: 收货兼容视图的 doc_type 过滤（调拨收货以 arrival 区分发运）
RECEIPT_DOC_TYPES = ('purchase_delivery', 'sales_return', 'purchase_return')

RECEIPT_FILTER = (
    "(d.doc_type IN ('purchase_delivery', 'sales_return', 'purchase_return') "
    "OR (d.doc_type = 'internal_transfer' "
    "AND d.title_transfer_point = 'arrival'))"
)

HEADER_VIEW_SQL = """CREATE VIEW receipts AS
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
       d.updated_at
FROM deliveries d
WHERE %s""" % RECEIPT_FILTER

LINE_VIEW_SQL = """CREATE VIEW receipt_lines AS
SELECT l.id,
       l.delivery_id AS receipt_id,
       CAST(l.line_no AS TEXT) AS line_no,
       l.schedule_id,
       l.source_line_id,
       l.order_id,
       l.order_line_id,
       l.item_id,
       l.project_task_id,
       l.uom_id,
       COALESCE(l.arrived_qty, 0) AS qty_received,
       COALESCE(l.rejected_qty, 0) AS qty_rejected,
       l.rejection_reason_code,
       l.rejection_disposition,
       l.lot_no,
       l.serial_no,
       l.hu_no,
       l.hu_type,
       l.putaway_location_id,
       l.status,
       l.reversal_of_line_id,
       l.created_at,
       l.updated_at
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT d.id FROM deliveries d WHERE %s)""" % RECEIPT_FILTER

SHIP_HEADER_VIEW_SQL = """CREATE VIEW transfer_shipments AS
SELECT id,
       delivery_no AS shipment_no,
       order_id AS transfer_order_id,
       COALESCE(shipped_at, planned_date) AS ship_date,
       carrier_name,
       waybill_no,
       status,
       remark,
       created_at,
       updated_at
FROM deliveries
WHERE doc_type = 'internal_transfer'
  AND title_transfer_point = 'departure'"""

SHIP_LINE_VIEW_SQL = """CREATE VIEW transfer_shipment_lines AS
SELECT l.id,
       l.delivery_id AS transfer_shipment_id,
       l.line_no,
       l.order_line_id AS transfer_order_line_id,
       l.planned_qty AS qty,
       l.remark,
       l.created_at,
       l.updated_at
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT id FROM deliveries
    WHERE doc_type = 'internal_transfer'
      AND title_transfer_point = 'departure')"""

#: 旧表 DDL（回滚用）
OLD_HEADER_DDL = """CREATE TABLE IF NOT EXISTS receipts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no VARCHAR(30) NOT NULL UNIQUE,
    document_type_id INTEGER,
    receipt_date DATETIME NOT NULL,
    actual_arrival_date DATETIME,
    source_doc_type VARCHAR(30),
    source_doc_id INTEGER,
    source_doc_no VARCHAR(40),
    supplier_party_id INTEGER,
    supplier_delivery_no VARCHAR(40),
    org_id INTEGER,
    purchase_org_id INTEGER,
    deliver_to_location_id INTEGER,
    project_id INTEGER,
    received_by VARCHAR(80),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    reversal_of_receipt_id INTEGER,
    reversed_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    inventory_org_id INTEGER,
    return_to VARCHAR(20),
    received_from_party_id INTEGER,
    reason_code VARCHAR(32)
)"""

OLD_LINE_DDL = """CREATE TABLE IF NOT EXISTS receipt_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    schedule_id INTEGER,
    source_line_id INTEGER,
    order_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty_received REAL NOT NULL,
    qty_rejected REAL DEFAULT 0,
    rejection_reason_code VARCHAR(30),
    rejection_disposition VARCHAR(20),
    lot_no VARCHAR(64),
    serial_no VARCHAR(200),
    putaway_location_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    reversal_of_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    project_task_id INTEGER,
    hu_no VARCHAR(40),
    hu_type VARCHAR(20)
)"""


def _object_type(conn: sqlite3.Connection, name: str):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _table_exists(conn, name):
    return _object_type(conn, name) == 'table'


def _view_exists(conn, name):
    return _object_type(conn, name) == 'view'


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _count(conn, table):
    return int(conn.execute('SELECT count(1) FROM %s' % table).fetchone()[0])


def _add_columns(conn, table, columns):
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 %s 不存在' % table)
        return
    existing = _columns(conn, table)
    for name, ddl in columns:
        if name in existing:
            print('  - [SKIP] %s.%s 已存在' % (table, name))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
        print('  - [ADD] %s.%s %s' % (table, name, ddl))


def _demote_old_tables(conn):
    """旧收货表降级为兼容视图；非空表直接中止。"""
    for table in (OLD_LINE, OLD_HEADER):
        if _table_exists(conn, table):
            rows = _count(conn, table)
            if rows:
                raise RuntimeError(
                    '旧表 %s 有 %d 行数据，拒绝降级为视图（请先人工确认）'
                    % (table, rows))
            conn.execute('DROP TABLE %s' % table)
            print('  - [DROP] 空表 %s' % table)
        else:
            print('  - [SKIP] %s 非物理表' % table)

    conn.execute('DROP VIEW IF EXISTS %s' % OLD_LINE)
    conn.execute(LINE_VIEW_SQL)
    print('  - [CREATE] 兼容视图 %s' % OLD_LINE)

    conn.execute('DROP VIEW IF EXISTS %s' % OLD_HEADER)
    conn.execute(HEADER_VIEW_SQL)
    print('  - [CREATE] 兼容视图 %s' % OLD_HEADER)


def _rebuild_shipment_views(conn):
    """调拨发运视图补 departure 过滤（与调拨收货 arrival 区分）。"""
    conn.execute('DROP VIEW IF EXISTS %s' % SHIP_LINE)
    conn.execute(SHIP_LINE_VIEW_SQL)
    conn.execute('DROP VIEW IF EXISTS %s' % SHIP_HEADER)
    conn.execute(SHIP_HEADER_VIEW_SQL)
    print('  - [REBUILD] 视图 %s / %s（departure 过滤）'
          % (SHIP_HEADER, SHIP_LINE))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v297] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v297] 开始: %s' % db_path)
        conn.execute('BEGIN IMMEDIATE')
        _add_columns(conn, DELIVERY_TABLE, HEADER_COLUMNS)
        _add_columns(conn, DELIVERY_LINE_TABLE, LINE_COLUMNS)
        _demote_old_tables(conn)
        _rebuild_shipment_views(conn)
        conn.commit()
        print('[v297] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v297] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v297 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        header_cols = _columns(conn, DELIVERY_TABLE)
        for name, _ddl in HEADER_COLUMNS:
            if name not in header_cols:
                print('[v297 verify] FAIL: deliveries 缺列 %s' % name)
                ok = False
        line_cols = _columns(conn, DELIVERY_LINE_TABLE)
        for name, _ddl in LINE_COLUMNS:
            if name not in line_cols:
                print('[v297 verify] FAIL: delivery_lines 缺列 %s' % name)
                ok = False

        for view in (OLD_HEADER, OLD_LINE):
            if not _view_exists(conn, view):
                print('[v297 verify] FAIL: %s 不是视图' % view)
                ok = False

        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
            (SHIP_HEADER,)).fetchone()
        if not row or 'title_transfer_point' not in (row[0] or ''):
            print('[v297 verify] FAIL: %s 缺 departure 过滤' % SHIP_HEADER)
            ok = False

        if not ok:
            print('[v297 verify] FAIL')
            return False

        total = _count(conn, DELIVERY_TABLE)
        receipts = _count(conn, OLD_HEADER)
        shipments = _count(conn, SHIP_HEADER)
        print('[v297 verify] deliveries=%d receipts=%d transfer_shipments=%d'
              % (total, receipts, shipments))
        print('[v297 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v297 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v297 rollback] 开始')
        for view in (OLD_LINE, OLD_HEADER):
            if _view_exists(conn, view):
                conn.execute('DROP VIEW %s' % view)
                print('  - [DROP] 视图 %s' % view)
        conn.execute(OLD_LINE_DDL)
        conn.execute(OLD_HEADER_DDL)
        print('  - [CREATE] 旧表 %s / %s' % (OLD_HEADER, OLD_LINE))

        for view in (SHIP_LINE, SHIP_HEADER):
            if _view_exists(conn, view):
                conn.execute('DROP VIEW %s' % view)
        conn.execute(
            "CREATE VIEW transfer_shipment_lines AS "
            "SELECT l.id, l.delivery_id AS transfer_shipment_id, l.line_no, "
            "l.order_line_id AS transfer_order_line_id, l.planned_qty AS qty, "
            "l.remark, l.created_at, l.updated_at FROM delivery_lines l "
            "WHERE l.delivery_id IN (SELECT id FROM deliveries "
            "WHERE doc_type = 'internal_transfer')")
        conn.execute(
            "CREATE VIEW transfer_shipments AS "
            "SELECT id, delivery_no AS shipment_no, "
            "order_id AS transfer_order_id, "
            "COALESCE(shipped_at, planned_date) AS ship_date, "
            "carrier_name, waybill_no, status, remark, created_at, updated_at "
            "FROM deliveries WHERE doc_type = 'internal_transfer'")
        print('  - [RESTORE] 调拨发运视图（无 departure 过滤）')
        print('  - [KEEP] deliveries/delivery_lines 追加列保留（SQLite 不支持删列）')

        conn.commit()
        print('[v297 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v297 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        if not migrate(db):
            sys.exit(1)
        sys.exit(0 if verify(db) else 1)
