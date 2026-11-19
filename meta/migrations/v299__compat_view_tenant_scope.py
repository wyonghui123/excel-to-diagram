# -*- coding: utf-8 -*-
"""[v299 2026-11-19] 兼容视图补齐租户列（阶段二 M2/M3 收尾）

背景:
  v297/v298 把 receipts / transfer_shipments / shipments 等旧表降级为兼容视图，
  视图未暴露 tenant_id 时 `tenant_sql_guard.has_tenant_column` 探针为 False，
  租户强制过滤会被静默跳过（fail-open），读写面出现跨租户风险。

范围:
  1. deliveries / delivery_lines 确认 tenant_id 列存在（幂等 ADD）。
  2. 重建 4 个兼容视图，暴露 tenant_id：
       · receipts / receipt_lines
       · transfer_shipments / transfer_shipment_lines（同时补 departure 过滤，
         与 v297 迁移及 YAML 定义对齐，避免调拨收货串到发货面）。
  3. shipments / shipment_lines 视图（v298）已自带 tenant_id，不重建。

幂等:
  DROP VIEW IF EXISTS → CREATE，可重复执行。

回滚:
  视图重建为 v297 版本（不含 tenant_id / departure 过滤差异），数据无变化。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v299__compat_view_tenant_scope'

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'

TENANT_COLUMNS = (
    ('deliveries', ('tenant_id', 'INTEGER')),
    ('delivery_lines', ('tenant_id', 'INTEGER')),
)

#: 租户过滤索引（与 schema_generator 的 idx_<table>_tenant 同名）
TENANT_INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_deliveries_tenant ON deliveries(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_delivery_lines_tenant '
    'ON delivery_lines(tenant_id)',
)

RECEIPT_FILTER = (
    "(d.doc_type IN ('purchase_delivery', 'sales_return', 'purchase_return') "
    "OR (d.doc_type = 'internal_transfer' "
    "AND d.title_transfer_point = 'arrival'))"
)

RECEIPT_HEADER_SQL = """CREATE VIEW receipts AS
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
WHERE %s""" % RECEIPT_FILTER

RECEIPT_LINE_SQL = """CREATE VIEW receipt_lines AS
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
       l.updated_at,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT d.id FROM deliveries d WHERE %s)""" % RECEIPT_FILTER

SHIP_HEADER_SQL = """CREATE VIEW transfer_shipments AS
SELECT id,
       delivery_no AS shipment_no,
       order_id AS transfer_order_id,
       COALESCE(shipped_at, planned_date) AS ship_date,
       carrier_name,
       waybill_no,
       status,
       remark,
       created_at,
       updated_at,
       tenant_id
FROM deliveries
WHERE doc_type = 'internal_transfer'
  AND title_transfer_point = 'departure'"""

SHIP_LINE_SQL = """CREATE VIEW transfer_shipment_lines AS
SELECT l.id,
       l.delivery_id AS transfer_shipment_id,
       l.line_no,
       l.order_line_id AS transfer_order_line_id,
       l.planned_qty AS qty,
       l.remark,
       l.created_at,
       l.updated_at,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT id FROM deliveries
    WHERE doc_type = 'internal_transfer'
      AND title_transfer_point = 'departure')"""

VIEWS = (
    ('receipt_lines', RECEIPT_LINE_SQL),
    ('receipts', RECEIPT_HEADER_SQL),
    ('transfer_shipment_lines', SHIP_LINE_SQL),
    ('transfer_shipments', SHIP_HEADER_SQL),
)


def _object_type(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _add_tenant_columns(conn):
    for table, (name, ddl) in TENANT_COLUMNS:
        if name in _columns(conn, table):
            print('  - [SKIP] %s.%s 已存在' % (table, name))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
        print('  - [ADD] %s.%s %s' % (table, name, ddl))


def _rebuild_views(conn):
    for name, sql in VIEWS:
        kind = _object_type(conn, name)
        if kind == 'table':
            raise RuntimeError('%s 仍是物理表，拒绝覆盖（请先确认 v297 已执行）' % name)
        conn.execute('DROP VIEW IF EXISTS %s' % name)
        conn.execute(sql)
        print('  - [CREATE] 兼容视图 %s' % name)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v299] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v299] 开始: %s' % db_path)
        conn.execute('BEGIN IMMEDIATE')
        _add_tenant_columns(conn)
        for ddl in TENANT_INDEXES:
            conn.execute(ddl)
        _rebuild_views(conn)
        conn.commit()
        print('[v299] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v299] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v299 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table, (name, _ddl) in TENANT_COLUMNS:
            if name not in _columns(conn, table):
                print('[v299 verify] FAIL: %s 缺列 %s' % (table, name))
                ok = False
        for index in ('idx_deliveries_tenant', 'idx_delivery_lines_tenant'):
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
                (index,)).fetchone()
            if not row:
                print('[v299 verify] FAIL: 缺索引 %s' % index)
                ok = False
        for name, _sql in VIEWS:
            if _object_type(conn, name) != 'view':
                print('[v299 verify] FAIL: %s 不是视图' % name)
                ok = False
                continue
            if 'tenant_id' not in _columns(conn, name):
                print('[v299 verify] FAIL: %s 未暴露 tenant_id' % name)
                ok = False
        for name in ('transfer_shipments', 'transfer_shipment_lines'):
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
                (name,)).fetchone()
            if not row or "title_transfer_point = 'departure'" not in row[0]:
                print('[v299 verify] FAIL: %s 缺 departure 过滤' % name)
                ok = False
        if not ok:
            print('[v299 verify] FAIL')
            return False
        print('[v299 verify] receipts=%d transfer_shipments=%d'
              % (int(conn.execute('SELECT count(1) FROM receipts').fetchone()[0]),
                 int(conn.execute('SELECT count(1) FROM transfer_shipments').fetchone()[0])))
        print('[v299 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回滚：视图恢复为 v297 版本（不暴露 tenant_id），数据不受影响。"""
    from meta.migrations import v297__receipt_unified_delivery as v297

    db_path = Path(db_path)
    if not db_path.exists():
        print('[v299 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v299 rollback] 开始')
        for name, _sql in VIEWS:
            if _object_type(conn, name) == 'view':
                conn.execute('DROP VIEW %s' % name)
        conn.execute(v297.LINE_VIEW_SQL)
        conn.execute(v297.HEADER_VIEW_SQL)
        conn.execute(v297.SHIP_LINE_VIEW_SQL)
        conn.execute(v297.SHIP_HEADER_VIEW_SQL)
        conn.commit()
        print('[v299 rollback] 完成（视图已恢复 v297 定义）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v299 rollback] 失败: %s' % exc)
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
