# -*- coding: utf-8 -*-
"""[v294 2026-11-19] 统一交付只读视图（阶段一）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §4.2 / §4.3 / §8.1

范围:
  1. v_delivery_unified       — 头级视图，把 shipments / receipts /
     transfer_shipments 三张旧表映射为统一交付字段（方向派生、状态归一）。
  2. v_delivery_line_unified  — 行级视图，映射三张旧行表，并冗余头级
     delivery_no / doc_type / direction / header_status，供台账单页筛选。

口径:
  - direction 由来源对象与来源单据类型派生：shipment=outbound；
    receipt 取 source_doc_type（transfer_order/work_order/intercompany=internal，
    其余=inbound）；transfer_shipment=internal。
  - status 归一为里程碑：shipments 的 staged→released、delivered→arrived；
    receipts / transfer_shipments 原样保留。
  - shipments 在 shipped 节点同时过账（见 spec §4.6），故 posted_at 取
    actual_ship_date；receipt 以 receipt_date 作为过账时刻。
  - 合成主键 id = source_object || ':' || 源主键（schema 元模型要求单列主键）。
  - 本迁移只新增只读视图，不改任何写入路径，不动旧表数据。

回滚:
  DROP VIEW 两个视图（不动表与数据）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v294__delivery_unified_view'

HEADER_VIEW = 'v_delivery_unified'
LINE_VIEW = 'v_delivery_line_unified'

HEADER_SQL = """SELECT
    'shipment' || ':' || CAST(s.id AS TEXT)         AS id,
    'shipment'                                      AS source_object,
    s.id                                            AS source_id,
    s.delivery_no                                   AS delivery_no,
    CASE WHEN COALESCE(s.document_category, 'standard') = 'return'
         THEN 'sales_return' ELSE 'sales_delivery' END AS doc_type,
    'outbound'                                      AS direction,
    s.order_id                                      AS order_id,
    NULL                                            AS source_doc_type,
    NULL                                            AS source_doc_id,
    NULL                                            AS source_doc_no,
    NULL                                            AS from_party_id,
    s.ship_from_location_id                         AS from_location_id,
    s.ship_to_party_id                              AS to_party_id,
    NULL                                            AS to_location_id,
    s.ship_to_address_text                          AS to_address_text,
    s.carrier_name                                  AS carrier_name,
    s.tracking_no                                   AS tracking_no,
    s.waybill_no                                    AS waybill_no,
    NULL                                            AS asn_no,
    s.planned_ship_date                             AS planned_date,
    s.actual_ship_date                              AS shipped_at,
    s.actual_arrival_date                           AS arrived_at,
    CASE WHEN s.status IN ('shipped', 'delivered', 'closed')
         THEN s.actual_ship_date END                AS posted_at,
    NULL                                            AS posted_out_at,
    NULL                                            AS posted_in_at,
    s.signature_ref                                 AS pod_ref,
    CASE WHEN s.signature_ref IS NOT NULL AND TRIM(s.signature_ref) <> ''
         THEN s.actual_arrival_date END             AS pod_received_at,
    CASE s.status WHEN 'staged' THEN 'released'
                  WHEN 'delivered' THEN 'arrived'
                  ELSE s.status END                 AS status,
    NULL                                            AS org_id,
    NULL                                            AS purchase_org_id,
    s.project_id                                    AS project_id,
    NULL                                            AS reversal_of_id,
    s.reversed_at                                   AS reversed_at,
    s.reversal_reason                               AS reversal_reason,
    NULL                                            AS reason_code,
    NULL                                            AS received_by,
    s.remark                                        AS remark,
    s.created_at                                    AS created_at,
    s.updated_at                                    AS updated_at
FROM shipments s
UNION ALL
SELECT
    'receipt' || ':' || CAST(r.id AS TEXT)          AS id,
    'receipt'                                       AS source_object,
    r.id                                            AS source_id,
    r.receipt_no                                    AS delivery_no,
    CASE WHEN r.source_doc_type = 'sales_return' THEN 'sales_return'
         WHEN r.source_doc_type = 'transfer_order' THEN 'internal_transfer'
         ELSE 'purchase_delivery' END               AS doc_type,
    CASE WHEN r.source_doc_type IN ('transfer_order', 'work_order', 'intercompany')
         THEN 'internal' ELSE 'inbound' END         AS direction,
    NULL                                            AS order_id,
    r.source_doc_type                               AS source_doc_type,
    r.source_doc_id                                 AS source_doc_id,
    r.source_doc_no                                 AS source_doc_no,
    COALESCE(r.supplier_party_id, r.received_from_party_id) AS from_party_id,
    NULL                                            AS from_location_id,
    NULL                                            AS to_party_id,
    r.deliver_to_location_id                        AS to_location_id,
    NULL                                            AS to_address_text,
    NULL                                            AS carrier_name,
    NULL                                            AS tracking_no,
    NULL                                            AS waybill_no,
    r.supplier_delivery_no                          AS asn_no,
    r.receipt_date                                  AS planned_date,
    NULL                                            AS shipped_at,
    r.actual_arrival_date                           AS arrived_at,
    CASE WHEN r.status = 'posted' THEN r.receipt_date END AS posted_at,
    NULL                                            AS posted_out_at,
    NULL                                            AS posted_in_at,
    NULL                                            AS pod_ref,
    NULL                                            AS pod_received_at,
    r.status                                        AS status,
    COALESCE(r.inventory_org_id, r.org_id)          AS org_id,
    r.purchase_org_id                               AS purchase_org_id,
    r.project_id                                    AS project_id,
    r.reversal_of_receipt_id                        AS reversal_of_id,
    r.reversed_at                                   AS reversed_at,
    NULL                                            AS reversal_reason,
    r.reason_code                                   AS reason_code,
    r.received_by                                   AS received_by,
    r.remark                                        AS remark,
    r.created_at                                    AS created_at,
    r.updated_at                                    AS updated_at
FROM receipts r
UNION ALL
SELECT
    'transfer_shipment' || ':' || CAST(t.id AS TEXT) AS id,
    'transfer_shipment'                             AS source_object,
    t.id                                            AS source_id,
    t.shipment_no                                   AS delivery_no,
    'internal_transfer'                             AS doc_type,
    'internal'                                      AS direction,
    t.transfer_order_id                             AS order_id,
    NULL                                            AS source_doc_type,
    NULL                                            AS source_doc_id,
    o.transfer_order_no                             AS source_doc_no,
    NULL                                            AS from_party_id,
    o.from_location_id                              AS from_location_id,
    NULL                                            AS to_party_id,
    o.to_location_id                                AS to_location_id,
    NULL                                            AS to_address_text,
    t.carrier_name                                  AS carrier_name,
    NULL                                            AS tracking_no,
    t.waybill_no                                    AS waybill_no,
    NULL                                            AS asn_no,
    NULL                                            AS planned_date,
    t.ship_date                                     AS shipped_at,
    NULL                                            AS arrived_at,
    CASE WHEN t.status = 'posted' THEN t.ship_date END AS posted_at,
    NULL                                            AS posted_out_at,
    NULL                                            AS posted_in_at,
    NULL                                            AS pod_ref,
    NULL                                            AS pod_received_at,
    t.status                                        AS status,
    o.from_org_id                                   AS org_id,
    NULL                                            AS purchase_org_id,
    o.project_id                                    AS project_id,
    NULL                                            AS reversal_of_id,
    NULL                                            AS reversed_at,
    NULL                                            AS reversal_reason,
    NULL                                            AS reason_code,
    NULL                                            AS received_by,
    t.remark                                        AS remark,
    t.created_at                                    AS created_at,
    t.updated_at                                    AS updated_at
FROM transfer_shipments t
LEFT JOIN transfer_orders o ON o.id = t.transfer_order_id"""

LINE_SQL = """SELECT
    'shipment' || ':' || CAST(l.id AS TEXT)         AS id,
    'shipment'                                      AS source_object,
    l.id                                            AS source_line_id,
    l.delivery_id                                   AS source_doc_id,
    h.delivery_no                                   AS delivery_no,
    CASE WHEN COALESCE(h.document_category, 'standard') = 'return'
         THEN 'sales_return' ELSE 'sales_delivery' END AS doc_type,
    'outbound'                                      AS direction,
    CASE h.status WHEN 'staged' THEN 'released'
                  WHEN 'delivered' THEN 'arrived'
                  ELSE h.status END                 AS header_status,
    NULL                                            AS line_no,
    l.schedule_id                                   AS schedule_id,
    l.order_line_id                                 AS order_line_id,
    l.item_id                                       AS item_id,
    l.uom_id                                        AS uom_id,
    l.qty                                           AS planned_qty,
    CASE WHEN h.status IN ('shipped', 'delivered', 'closed')
         THEN l.qty END                             AS shipped_qty,
    CASE WHEN h.status IN ('delivered', 'closed')
         THEN l.qty END                             AS arrived_qty,
    CASE WHEN h.status IN ('shipped', 'delivered', 'closed')
         THEN l.qty END                             AS posted_qty,
    NULL                                            AS rejected_qty,
    NULL                                            AS rejection_reason_code,
    NULL                                            AS rejection_disposition,
    l.lot_no                                        AS lot_no,
    l.serial_no                                     AS serial_no,
    l.hu_no                                         AS hu_no,
    l.hu_type                                       AS hu_type,
    NULL                                            AS putaway_location_id,
    NULL                                            AS reversal_of_line_id,
    l.status                                        AS status,
    l.created_at                                    AS created_at,
    l.updated_at                                    AS updated_at
FROM shipment_lines l
JOIN shipments h ON h.id = l.delivery_id
UNION ALL
SELECT
    'receipt' || ':' || CAST(l.id AS TEXT)          AS id,
    'receipt'                                       AS source_object,
    l.id                                            AS source_line_id,
    l.receipt_id                                    AS source_doc_id,
    h.receipt_no                                    AS delivery_no,
    CASE WHEN h.source_doc_type = 'sales_return' THEN 'sales_return'
         WHEN h.source_doc_type = 'transfer_order' THEN 'internal_transfer'
         ELSE 'purchase_delivery' END               AS doc_type,
    CASE WHEN h.source_doc_type IN ('transfer_order', 'work_order', 'intercompany')
         THEN 'internal' ELSE 'inbound' END         AS direction,
    h.status                                        AS header_status,
    l.line_no                                       AS line_no,
    l.schedule_id                                   AS schedule_id,
    l.order_line_id                                 AS order_line_id,
    l.item_id                                       AS item_id,
    l.uom_id                                        AS uom_id,
    l.qty_received                                  AS planned_qty,
    NULL                                            AS shipped_qty,
    l.qty_received                                  AS arrived_qty,
    CASE WHEN h.status = 'posted'
         THEN l.qty_received - COALESCE(l.qty_rejected, 0) END AS posted_qty,
    COALESCE(l.qty_rejected, 0)                     AS rejected_qty,
    l.rejection_reason_code                         AS rejection_reason_code,
    l.rejection_disposition                         AS rejection_disposition,
    l.lot_no                                        AS lot_no,
    l.serial_no                                     AS serial_no,
    l.hu_no                                         AS hu_no,
    l.hu_type                                       AS hu_type,
    l.putaway_location_id                           AS putaway_location_id,
    l.reversal_of_line_id                           AS reversal_of_line_id,
    l.status                                        AS status,
    l.created_at                                    AS created_at,
    l.updated_at                                    AS updated_at
FROM receipt_lines l
JOIN receipts h ON h.id = l.receipt_id
UNION ALL
SELECT
    'transfer_shipment' || ':' || CAST(l.id AS TEXT) AS id,
    'transfer_shipment'                             AS source_object,
    l.id                                            AS source_line_id,
    l.transfer_shipment_id                          AS source_doc_id,
    h.shipment_no                                   AS delivery_no,
    'internal_transfer'                             AS doc_type,
    'internal'                                      AS direction,
    h.status                                        AS header_status,
    l.line_no                                       AS line_no,
    NULL                                            AS schedule_id,
    l.transfer_order_line_id                        AS order_line_id,
    ol.item_id                                      AS item_id,
    ol.uom_id                                       AS uom_id,
    l.qty                                           AS planned_qty,
    CASE WHEN h.status = 'posted' THEN l.qty END    AS shipped_qty,
    NULL                                            AS arrived_qty,
    CASE WHEN h.status = 'posted' THEN l.qty END    AS posted_qty,
    NULL                                            AS rejected_qty,
    NULL                                            AS rejection_reason_code,
    NULL                                            AS rejection_disposition,
    NULL                                            AS lot_no,
    NULL                                            AS serial_no,
    NULL                                            AS hu_no,
    NULL                                            AS hu_type,
    NULL                                            AS putaway_location_id,
    NULL                                            AS reversal_of_line_id,
    h.status                                        AS status,
    l.created_at                                    AS created_at,
    l.updated_at                                    AS updated_at
FROM transfer_shipment_lines l
JOIN transfer_shipments h ON h.id = l.transfer_shipment_id
LEFT JOIN transfer_order_lines ol ON ol.id = l.transfer_order_line_id"""

HEADER_DDL = 'CREATE VIEW %s AS\n%s' % (HEADER_VIEW, HEADER_SQL)
LINE_DDL = 'CREATE VIEW %s AS\n%s' % (LINE_VIEW, LINE_SQL)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _view_exists(conn, view):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view' AND name = ?",
        [view]).fetchone()
    return row is not None


def _scalar(conn, sql):
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v294] 开始: 统一交付只读视图')
    conn = _connect(db_path)
    try:
        # 定义变更须重建（schema_generator 只发 IF NOT EXISTS，不会改列）
        conn.execute('DROP VIEW IF EXISTS %s' % LINE_VIEW)
        conn.execute('DROP VIEW IF EXISTS %s' % HEADER_VIEW)
        conn.execute(HEADER_DDL)
        print('[v294] CREATE VIEW: %s' % HEADER_VIEW)
        conn.execute(LINE_DDL)
        print('[v294] CREATE VIEW: %s' % LINE_VIEW)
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
        for view in (HEADER_VIEW, LINE_VIEW):
            if not _view_exists(conn, view):
                problems.append('缺少视图 %s' % view)
        if not problems:
            legacy_head = (
                _scalar(conn, 'SELECT COUNT(*) FROM shipments')
                + _scalar(conn, 'SELECT COUNT(*) FROM receipts')
                + _scalar(conn, 'SELECT COUNT(*) FROM transfer_shipments'))
            unified_head = _scalar(conn, 'SELECT COUNT(*) FROM %s' % HEADER_VIEW)
            if legacy_head != unified_head:
                problems.append('头级条数不一致: 旧表合计=%s, 视图=%s'
                                % (legacy_head, unified_head))
            legacy_line = (
                _scalar(conn, 'SELECT COUNT(*) FROM shipment_lines')
                + _scalar(conn, 'SELECT COUNT(*) FROM receipt_lines')
                + _scalar(conn, 'SELECT COUNT(*) FROM transfer_shipment_lines'))
            unified_line = _scalar(conn, 'SELECT COUNT(*) FROM %s' % LINE_VIEW)
            if legacy_line != unified_line:
                problems.append('行级条数不一致: 旧表合计=%s, 视图=%s'
                                % (legacy_line, unified_line))
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v294] FAIL: %s' % problem)
        return False
    print('[v294] PASS: %s / %s 齐备，条数与旧表合计一致'
          % (HEADER_VIEW, LINE_VIEW))
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v294] 开始回滚: 删除两个视图')
    conn = _connect(db_path)
    try:
        for view in (LINE_VIEW, HEADER_VIEW):
            conn.execute('DROP VIEW IF EXISTS %s' % view)
            print('[v294] DROP VIEW: %s' % view)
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
