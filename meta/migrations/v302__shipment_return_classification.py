# -*- coding: utf-8 -*-
"""[v302 2026-11-19] 退货交货分类修复（T0）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §33.0 / §33.1 T0

问题:
  v222 用 `type_definitions.document_category='return'` 标记退货交货，而
  v298 的 `shipments` 视图 / 触发器把 doc_type / direction / 货权转移点
  硬编码为 sales_delivery / outbound / departure，导致退货交货在统一台账里
  被当成正向销售发货。

范围:
  1. 重建 `shipments` / `shipment_lines` 兼容视图与 6 个写穿透触发器：
     doc_type 由 document_category 派生（return → sales_return），
     direction=inbound，title_transfer_point=arrival；
     交货单无类型时按来源销售订单类型继承类别。
  2. 重建 `receipts` / `receipt_lines` 视图，把 shipment 来源的销售退货
     从收货面排除（收货面仅保留 source_doc_type='sales_return' 的行），
     避免同一行同时出现在发货面与收货面。
  3. 重建统一台账 `v_delivery_unified` / `v_delivery_line_unified`：
     发货分支的 direction 由单据类别派生（return → inbound）。
  4. 回填存量：发货来源（source_doc_type 为空）且单据类型类别为 return 的
     交付行，修正 doc_type / direction / title_transfer_point /
     document_category。

幂等:
  视图 / 触发器先 DROP 后建；回填 UPDATE 仅命中错误分类行，重复执行为空操作。

回滚:
  还原 v298 视图 + 触发器、v297 收货视图、v294 台账视图，并把本次回填的
  行改回 sales_delivery / outbound / departure。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v302__shipment_return_classification'

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
SHIPMENT_HEADER = 'shipments'
SHIPMENT_LINE = 'shipment_lines'
RECEIPT_HEADER = 'receipts'
RECEIPT_LINE = 'receipt_lines'
TRANSFER_HEADER = 'transfer_shipments'
TRANSFER_LINE = 'transfer_shipment_lines'
LEDGER_HEADER = 'v_delivery_unified'
LEDGER_LINE = 'v_delivery_line_unified'
TYPE_DEF_TABLE = 'type_definitions'
SALES_ORDER_TABLE = 'sales_orders'

RETURN_CATEGORY = 'return'
SHIP_DOC_TYPE = 'sales_delivery'
RETURN_DOC_TYPE = 'sales_return'

#: 发货面：旧 shipments 的全部行 + 非收货来源的销售退货行
SHIPMENT_FILTER = (
    "(d.doc_type = 'sales_delivery' "
    "OR (d.doc_type = 'sales_return' "
    "AND COALESCE(d.source_doc_type, '') <> 'sales_return'))")

#: 收货面：销售退货只保留收货入口创建的行（source_doc_type='sales_return'）
RECEIPT_FILTER = (
    "(d.doc_type IN ('purchase_delivery', 'purchase_return') "
    "OR (d.doc_type = 'sales_return' AND d.source_doc_type = 'sales_return') "
    "OR (d.doc_type = 'internal_transfer' "
    "AND d.title_transfer_point = 'arrival'))")

HEADER_VIEW_TEMPLATE = """CREATE VIEW shipments AS
SELECT d.id,
       d.delivery_no,
       d.document_type_id,
       d.order_id,
       d.project_id,
       d.from_location_id AS ship_from_location_id,
       d.to_party_id AS ship_to_party_id,
       d.to_address_text AS ship_to_address_text,
       d.carrier_name,
       d.tracking_no,
       d.waybill_no,
       d.planned_date AS planned_ship_date,
       d.shipped_at AS actual_ship_date,
       d.arrived_at AS actual_arrival_date,
       d.pod_ref AS signature_ref,
       CASE d.status
            WHEN 'released' THEN
                 CASE WHEN d.staged_at IS NOT NULL THEN 'staged' ELSE 'released' END
            WHEN 'arrived' THEN 'delivered'
            ELSE d.status END AS status,
       d.source,
       CASE WHEN (%(category)s) = 'return' THEN 'return' ELSE 'standard' END
            AS document_category,
       d.reversed_at,
       d.reversal_reason,
       d.remark,
       d.created_at,
       d.updated_at,
       d.tenant_id
FROM deliveries d
WHERE %(filter)s"""

LINE_VIEW_TEMPLATE = """CREATE VIEW shipment_lines AS
SELECT l.id,
       l.delivery_id,
       l.schedule_id,
       l.order_line_id,
       l.item_id,
       l.uom_id,
       l.planned_qty AS qty,
       l.lot_no,
       l.serial_no,
       l.status,
       l.created_at,
       l.updated_at,
       l.project_task_id,
       l.hu_no,
       l.hu_type,
       l.billed_qty,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT d.id FROM deliveries d WHERE %(filter)s)"""

RECEIPT_HEADER_VIEW_TEMPLATE = """CREATE VIEW receipts AS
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
WHERE %(filter)s"""

RECEIPT_LINE_VIEW_TEMPLATE = """CREATE VIEW receipt_lines AS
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
    SELECT d.id FROM deliveries d WHERE %(filter)s)"""

HEADER_INSERT_TRIGGER = """CREATE TRIGGER shipments_ins
INSTEAD OF INSERT ON shipments
BEGIN
    INSERT INTO deliveries (
        id, delivery_no, doc_type, direction, title_transfer_point,
        document_type_id, order_id, project_id,
        from_location_id, to_party_id, to_address_text,
        carrier_name, tracking_no, waybill_no,
        planned_date, shipped_at, arrived_at, pod_ref,
        pod_received_at, staged_at, status,
        source, document_category, reversed_at, reversal_reason,
        remark, tenant_id, created_at, updated_at)
    VALUES (
        COALESCE(NEW.id, (SELECT COALESCE(MAX(id), 0) + 1 FROM deliveries)),
        NEW.delivery_no,
        CASE WHEN (%(category)s) = 'return'
             THEN 'sales_return' ELSE 'sales_delivery' END,
        CASE WHEN (%(category)s) = 'return' THEN 'inbound' ELSE 'outbound' END,
        CASE WHEN (%(category)s) = 'return' THEN 'arrival' ELSE 'departure' END,
        NEW.document_type_id, NEW.order_id, NEW.project_id,
        NEW.ship_from_location_id, NEW.ship_to_party_id,
        NEW.ship_to_address_text,
        NEW.carrier_name, NEW.tracking_no, NEW.waybill_no,
        NEW.planned_ship_date, NEW.actual_ship_date, NEW.actual_arrival_date,
        NEW.signature_ref,
        CASE WHEN NEW.status = 'delivered'
             THEN COALESCE(NEW.actual_arrival_date, NEW.updated_at,
                           CURRENT_TIMESTAMP) END,
        CASE WHEN NEW.status = 'staged'
             THEN COALESCE(NEW.created_at, NEW.updated_at,
                           CURRENT_TIMESTAMP) END,
        CASE NEW.status
             WHEN 'staged' THEN 'released'
             WHEN 'delivered' THEN 'arrived'
             ELSE COALESCE(NEW.status, 'draft') END,
        NEW.source,
        CASE WHEN (%(category)s) = 'return' THEN 'return' ELSE 'standard' END,
        NEW.reversed_at, NEW.reversal_reason, NEW.remark, NEW.tenant_id,
        COALESCE(NEW.created_at, CURRENT_TIMESTAMP),
        COALESCE(NEW.updated_at, CURRENT_TIMESTAMP));
END"""

HEADER_UPDATE_TRIGGER = """CREATE TRIGGER shipments_upd
INSTEAD OF UPDATE ON shipments
BEGIN
    UPDATE deliveries SET
        delivery_no = NEW.delivery_no,
        doc_type = CASE WHEN (%(category)s) = 'return'
                        THEN 'sales_return' ELSE 'sales_delivery' END,
        direction = CASE WHEN (%(category)s) = 'return'
                         THEN 'inbound' ELSE 'outbound' END,
        title_transfer_point = CASE WHEN (%(category)s) = 'return'
                                    THEN 'arrival' ELSE 'departure' END,
        document_type_id = NEW.document_type_id,
        order_id = NEW.order_id,
        project_id = NEW.project_id,
        from_location_id = NEW.ship_from_location_id,
        to_party_id = NEW.ship_to_party_id,
        to_address_text = NEW.ship_to_address_text,
        carrier_name = NEW.carrier_name,
        tracking_no = NEW.tracking_no,
        waybill_no = NEW.waybill_no,
        planned_date = NEW.planned_ship_date,
        shipped_at = NEW.actual_ship_date,
        arrived_at = NEW.actual_arrival_date,
        pod_ref = NEW.signature_ref,
        status = CASE NEW.status
                      WHEN 'staged' THEN 'released'
                      WHEN 'delivered' THEN 'arrived'
                      ELSE NEW.status END,
        staged_at = CASE WHEN NEW.status = 'staged'
                         THEN COALESCE(staged_at, NEW.updated_at,
                                       CURRENT_TIMESTAMP)
                         ELSE staged_at END,
        pod_received_at = CASE WHEN NEW.status = 'delivered'
                               THEN COALESCE(pod_received_at,
                                             NEW.actual_arrival_date,
                                             NEW.updated_at,
                                             CURRENT_TIMESTAMP)
                               ELSE pod_received_at END,
        source = NEW.source,
        document_category = CASE WHEN (%(category)s) = 'return'
                                 THEN 'return' ELSE 'standard' END,
        reversed_at = NEW.reversed_at,
        reversal_reason = NEW.reversal_reason,
        remark = NEW.remark,
        tenant_id = NEW.tenant_id,
        updated_at = COALESCE(NEW.updated_at, CURRENT_TIMESTAMP)
    WHERE id = NEW.id
      AND doc_type IN ('sales_delivery', 'sales_return');
END"""

HEADER_DELETE_TRIGGER = """CREATE TRIGGER shipments_del
INSTEAD OF DELETE ON shipments
BEGIN
    DELETE FROM delivery_lines WHERE delivery_id = OLD.id;
    DELETE FROM deliveries
     WHERE id = OLD.id
       AND doc_type IN ('sales_delivery', 'sales_return');
END"""

LINE_INSERT_TRIGGER = """CREATE TRIGGER shipment_lines_ins
INSTEAD OF INSERT ON shipment_lines
BEGIN
    INSERT INTO delivery_lines (
        id, delivery_id, line_no, schedule_id, order_line_id, item_id, uom_id,
        planned_qty, lot_no, serial_no, status, project_task_id,
        hu_no, hu_type, billed_qty, tenant_id, created_at, updated_at)
    VALUES (
        COALESCE(NEW.id, (SELECT COALESCE(MAX(id), 0) + 1 FROM delivery_lines)),
        NEW.delivery_id,
        (SELECT COALESCE(MAX(line_no), 0) + 10 FROM delivery_lines
          WHERE delivery_id = NEW.delivery_id),
        NEW.schedule_id, NEW.order_line_id, NEW.item_id, NEW.uom_id,
        COALESCE(NEW.qty, 0), NEW.lot_no, NEW.serial_no,
        COALESCE(NEW.status, 'draft'), NEW.project_task_id,
        NEW.hu_no, NEW.hu_type, NEW.billed_qty, NEW.tenant_id,
        COALESCE(NEW.created_at, CURRENT_TIMESTAMP),
        COALESCE(NEW.updated_at, CURRENT_TIMESTAMP));
END"""

LINE_UPDATE_TRIGGER = """CREATE TRIGGER shipment_lines_upd
INSTEAD OF UPDATE ON shipment_lines
BEGIN
    UPDATE delivery_lines SET
        schedule_id = NEW.schedule_id,
        order_line_id = NEW.order_line_id,
        item_id = NEW.item_id,
        uom_id = NEW.uom_id,
        planned_qty = COALESCE(NEW.qty, planned_qty),
        lot_no = NEW.lot_no,
        serial_no = NEW.serial_no,
        status = NEW.status,
        project_task_id = NEW.project_task_id,
        hu_no = NEW.hu_no,
        hu_type = NEW.hu_type,
        billed_qty = NEW.billed_qty,
        tenant_id = NEW.tenant_id,
        updated_at = COALESCE(NEW.updated_at, CURRENT_TIMESTAMP)
    WHERE id = NEW.id;
END"""

LINE_DELETE_TRIGGER = """CREATE TRIGGER shipment_lines_del
INSTEAD OF DELETE ON shipment_lines
BEGIN
    DELETE FROM delivery_lines WHERE id = OLD.id;
END"""

_OLD_LEDGER_DIRECTION = re.compile(r"'outbound'\s+AS direction")
_NEW_HEADER_DIRECTION = (
    "CASE WHEN COALESCE(s.document_category, 'standard') = 'return'\n"
    "         THEN 'inbound' ELSE 'outbound' END AS direction")
_NEW_LINE_DIRECTION = (
    "CASE WHEN COALESCE(h.document_category, 'standard') = 'return'\n"
    "         THEN 'inbound' ELSE 'outbound' END AS direction")


def _object_type(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _view_exists(conn, name):
    return _object_type(conn, name) == 'view'


def _table_exists(conn, name):
    return _object_type(conn, name) == 'table'


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _count(conn, table):
    return int(conn.execute('SELECT count(1) FROM %s' % table).fetchone()[0])


def _view_category_expr(conn):
    if _table_exists(conn, TYPE_DEF_TABLE):
        return ("COALESCE(NULLIF((SELECT td.document_category "
                "FROM type_definitions td WHERE td.id = d.document_type_id), ''), "
                "d.document_category, 'standard')")
    return "COALESCE(d.document_category, 'standard')"


def _trigger_category_expr(conn):
    parts = []
    if _table_exists(conn, TYPE_DEF_TABLE):
        parts.append("NULLIF((SELECT td.document_category "
                     "FROM type_definitions td WHERE td.id = NEW.document_type_id), '')")
        if _table_exists(conn, SALES_ORDER_TABLE):
            parts.append("NULLIF((SELECT td2.document_category "
                         "FROM sales_orders so JOIN type_definitions td2 "
                         "ON td2.id = so.document_type_id "
                         "WHERE so.id = NEW.order_id), '')")
    parts.append("COALESCE(NEW.document_category, 'standard')")
    return 'COALESCE(%s)' % ', '.join(parts)


def _build_triggers(conn):
    category = _trigger_category_expr(conn)
    return (
        ('shipments_ins', HEADER_INSERT_TRIGGER % {'category': category}),
        ('shipments_upd', HEADER_UPDATE_TRIGGER % {'category': category}),
        ('shipments_del', HEADER_DELETE_TRIGGER),
        ('shipment_lines_ins', LINE_INSERT_TRIGGER),
        ('shipment_lines_upd', LINE_UPDATE_TRIGGER),
        ('shipment_lines_del', LINE_DELETE_TRIGGER),
    )


def _ledger_sql():
    """复用 v294 台账视图 SQL，仅把发货分支的出站方向改为按类别派生。"""
    from meta.migrations import v294__delivery_unified_view as v294
    header, n1 = _OLD_LEDGER_DIRECTION.subn(_NEW_HEADER_DIRECTION, v294.HEADER_SQL, count=1)
    line, n2 = _OLD_LEDGER_DIRECTION.subn(_NEW_LINE_DIRECTION, v294.LINE_SQL, count=1)
    if n1 != 1 or n2 != 1:
        raise RuntimeError('v294 台账视图方向表达式未匹配（header=%d line=%d）' % (n1, n2))
    return header, line


def _backfill(conn):
    """回填存量：发货来源且单据类型类别为 return 的行改判为销售退货。"""
    if not _table_exists(conn, TYPE_DEF_TABLE):
        print('  - [SKIP] 缺表 %s，跳过存量回填' % TYPE_DEF_TABLE)
        return 0
    return_type_ids = [r[0] for r in conn.execute(
        "SELECT id FROM type_definitions WHERE document_category = 'return'")]
    if not return_type_ids:
        print('  - [SKIP] 无 document_category=return 的单据类型')
        return 0

    where = [
        "COALESCE(source_doc_type, '') = ''",
        "doc_type IN ('sales_delivery', 'sales_return')",
        "document_type_id IN (%s)" % ', '.join('?' * len(return_type_ids)),
    ]
    params = list(return_type_ids)
    if _table_exists(conn, SALES_ORDER_TABLE):
        where.append(
            "(document_type_id IS NULL AND order_id IN ("
            "SELECT so.id FROM sales_orders so JOIN type_definitions td "
            "ON td.id = so.document_type_id "
            "WHERE td.document_category = 'return'))")
    clause = ' AND '.join(where)

    before = conn.execute(
        'SELECT count(1) FROM deliveries WHERE ' + clause, params).fetchone()[0]
    conn.execute(
        "UPDATE deliveries SET doc_type = 'sales_return', direction = 'inbound', "
        "title_transfer_point = 'arrival', document_category = 'return' "
        "WHERE " + clause, params)
    print('  - [BACKFILL] 退货交货行 %d 条' % before)
    return int(before)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v302] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v302] 开始: 退货交货分类修复')
        conn.execute('BEGIN IMMEDIATE')

        if not _table_exists(conn, DELIVERY_TABLE):
            raise RuntimeError('缺表 %s，v296 未执行' % DELIVERY_TABLE)

        rows_before = _count(conn, DELIVERY_TABLE)

        # 1. 先拆台账视图（依赖发货 / 收货视图）
        for view in (LEDGER_LINE, LEDGER_HEADER):
            conn.execute('DROP VIEW IF EXISTS %s' % view)
        print('  - [DROP] 台账视图 %s / %s' % (LEDGER_HEADER, LEDGER_LINE))

        # 2. 重建发货面视图与触发器
        conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_LINE)
        conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_HEADER)
        category = _view_category_expr(conn)
        conn.execute(HEADER_VIEW_TEMPLATE % {
            'category': category, 'filter': SHIPMENT_FILTER})
        conn.execute(LINE_VIEW_TEMPLATE % {'filter': SHIPMENT_FILTER})
        triggers = _build_triggers(conn)
        for name, sql in triggers:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
            conn.execute(sql)
        print('  - [CREATE] 发货视图 + 写穿透触发器 %d 个' % len(triggers))

        # 3. 重建收货面视图（排除发货来源的销售退货）
        if _view_exists(conn, RECEIPT_HEADER):
            conn.execute('DROP VIEW IF EXISTS %s' % RECEIPT_LINE)
            conn.execute('DROP VIEW IF EXISTS %s' % RECEIPT_HEADER)
            conn.execute(RECEIPT_HEADER_VIEW_TEMPLATE % {'filter': RECEIPT_FILTER})
            conn.execute(RECEIPT_LINE_VIEW_TEMPLATE % {'filter': RECEIPT_FILTER})
            print('  - [CREATE] 收货视图（排除发货来源退货）')
        else:
            print('  - [SKIP] receipts 视图不存在，跳过收货面重建')

        # 4. 重建统一台账视图
        if _view_exists(conn, TRANSFER_HEADER) and _view_exists(conn, RECEIPT_HEADER):
            header_sql, line_sql = _ledger_sql()
            conn.execute('CREATE VIEW %s AS\n%s' % (LEDGER_HEADER, header_sql))
            conn.execute('CREATE VIEW %s AS\n%s' % (LEDGER_LINE, line_sql))
            print('  - [CREATE] 台账视图（发货方向按类别派生）')
        else:
            print('  - [SKIP] 台账基础视图不齐，跳过重建')

        # 5. 回填存量（不改行数）
        _backfill(conn)

        rows_after = _count(conn, DELIVERY_TABLE)
        if rows_before != rows_after:
            raise RuntimeError('回填改变了 deliveries 行数: %d -> %d'
                               % (rows_before, rows_after))

        conn.commit()
        print('[v302] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v302] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v302 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for view in (SHIPMENT_HEADER, SHIPMENT_LINE, RECEIPT_HEADER, RECEIPT_LINE):
            if not _view_exists(conn, view):
                print('[v302 verify] FAIL: %s 不是视图' % view)
                ok = False
        for name in ('shipments_ins', 'shipments_upd', 'shipments_del',
                     'shipment_lines_ins', 'shipment_lines_upd',
                     'shipment_lines_del'):
            if _object_type(conn, name) != 'trigger':
                print('[v302 verify] FAIL: 触发器 %s 缺失' % name)
                ok = False

        if ok and _table_exists(conn, TYPE_DEF_TABLE):
            misclassified = conn.execute(
                "SELECT count(1) FROM shipments s "
                "JOIN deliveries d ON d.id = s.id "
                "JOIN type_definitions td ON td.id = d.document_type_id "
                "WHERE td.document_category = 'return' "
                "AND d.doc_type <> 'sales_return'").fetchone()[0]
            if misclassified:
                print('[v302 verify] FAIL: %d 条退货交货仍被标为正向'
                      % misclassified)
                ok = False

            wrong_direction = conn.execute(
                "SELECT count(1) FROM deliveries d "
                "JOIN type_definitions td ON td.id = d.document_type_id "
                "WHERE td.document_category = 'return' "
                "AND COALESCE(d.source_doc_type, '') = '' "
                "AND (d.doc_type <> 'sales_return' "
                "     OR d.direction <> 'inbound' "
                "     OR d.title_transfer_point <> 'arrival')").fetchone()[0]
            if wrong_direction:
                print('[v302 verify] FAIL: %d 条退货交货方向/转换点错误'
                      % wrong_direction)
                ok = False

        if _view_exists(conn, SHIPMENT_HEADER) and _view_exists(conn, RECEIPT_HEADER):
            overlap = conn.execute(
                'SELECT count(1) FROM shipments s '
                'JOIN receipts r ON r.id = s.id').fetchone()[0]
            if overlap:
                print('[v302 verify] FAIL: %d 行同时出现在发货面与收货面'
                      % overlap)
                ok = False

        if _view_exists(conn, LEDGER_HEADER) and all(
                _view_exists(conn, v) for v in
                (SHIPMENT_HEADER, RECEIPT_HEADER, TRANSFER_HEADER)):
            legacy = (_count(conn, SHIPMENT_HEADER) + _count(conn, RECEIPT_HEADER)
                      + _count(conn, TRANSFER_HEADER))
            unified = _count(conn, LEDGER_HEADER)
            print('[v302 verify] 台账头=%d 旧面合计=%d' % (unified, legacy))
            if legacy != unified:
                print('[v302 verify] FAIL: 台账条数与旧面合计不一致')
                ok = False

        print('[v302 verify] %s' % ('PASS' if ok else 'FAIL'))
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v302 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        from meta.migrations import v294__delivery_unified_view as v294
        from meta.migrations import v299__compat_view_tenant_scope as v299
        from meta.migrations import v298__shipment_unified_delivery as v298

        print('[v302 rollback] 开始')
        conn.execute('BEGIN IMMEDIATE')

        # 1. 分类回退
        if _table_exists(conn, TYPE_DEF_TABLE):
            conn.execute(
                "UPDATE deliveries SET doc_type = 'sales_delivery', "
                "direction = 'outbound', title_transfer_point = 'departure', "
                "document_category = 'standard' "
                "WHERE doc_type = 'sales_return' "
                "AND COALESCE(source_doc_type, '') = '' "
                "AND document_type_id IN (SELECT id FROM type_definitions "
                "WHERE document_category = 'return')")
            print('  - [RESTORE] 退货交货分类回退为销售发货')

        # 2. 拆视图
        for view in (v294.LINE_VIEW, v294.HEADER_VIEW,
                     RECEIPT_LINE, RECEIPT_HEADER,
                     TRANSFER_LINE, TRANSFER_HEADER,
                     SHIPMENT_LINE, SHIPMENT_HEADER):
            conn.execute('DROP VIEW IF EXISTS %s' % view)

        # 3. 还原 v298 发货视图 + 触发器
        conn.execute(v298.HEADER_VIEW_SQL)
        conn.execute(v298.LINE_VIEW_SQL)
        for name, sql in v298.TRIGGERS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
            conn.execute(sql)
        print('  - [RESTORE] v298 发货视图 + 触发器')

        # 4. 还原 v299 收货 / 调拨视图（含 tenant_id 与 departure 过滤）
        conn.execute(v299.RECEIPT_HEADER_SQL)
        conn.execute(v299.RECEIPT_LINE_SQL)
        conn.execute(v299.SHIP_HEADER_SQL)
        conn.execute(v299.SHIP_LINE_SQL)
        print('  - [RESTORE] v299 收货 / 调拨视图')

        # 5. 还原 v294 台账视图
        conn.execute(v294.HEADER_DDL)
        conn.execute(v294.LINE_DDL)
        print('  - [RESTORE] v294 台账视图')

        conn.commit()
        print('[v302 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v302 rollback] 失败: %s' % exc)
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
