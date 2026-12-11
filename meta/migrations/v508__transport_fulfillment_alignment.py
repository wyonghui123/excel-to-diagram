# -*- coding: utf-8 -*-
"""v508 运输 ↔ 履约对齐：外部业务键 + 履约行/实发量对运输可见。

对应规格：docs/specs/spec-warehouse-delivery-factory-service-collaboration-2026-12-11.md
  - A1：`shipment_line` 视图暴露 `fulfillment_line_id` / `shipped_qty`（F-2 / F-9 只读投影）
  - A2：`deliveries` 外部业务键 `(external_system, external_ref)` + partial unique index（F-8 / F-10）

约束（SSOT）：
  - `shipped_qty` 只由 `shipment_service.ship_confirm` 直写物理表，视图 INSERT/UPDATE
    触发器**不映射**该列，避免出现第二个写入口；
  - `external_*` 仅在 INSERT 触发器映射，UPDATE 触发器不映射 ⇒ 创建后不可变；
  - `fulfillment_line_id` 允许建行一次性写入，UPDATE 不映射（不回填存量）。

幂等：加列前查 `PRAGMA table_info`，建索引用 `IF NOT EXISTS`，重复执行为空操作。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v508__transport_fulfillment_alignment'

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
SHIPMENT_HEADER = 'shipments'
SHIPMENT_LINE = 'shipment_lines'
RECEIPT_HEADER = 'receipts'
RECEIPT_LINE = 'receipt_lines'
LEDGER_HEADER = 'v_delivery_unified'
LEDGER_LINE = 'v_delivery_line_unified'

EXTERNAL_INDEX = 'uq_deliveries_external_ref'

#: 发货面过滤（与 shipment_line.yaml / v302 保持一致）
SHIPMENT_FILTER = (
    "(d.doc_type = 'sales_delivery' "
    "OR (d.doc_type = 'sales_return' "
    "AND COALESCE(d.source_doc_type, '') <> 'sales_return'))")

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
       d.external_system,
       d.external_ref,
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
       l.fulfillment_line_id,
       l.item_id,
       l.uom_id,
       l.planned_qty AS qty,
       l.shipped_qty,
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
        remark, external_system, external_ref, tenant_id, created_at, updated_at)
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
        NEW.reversed_at, NEW.reversal_reason, NEW.remark,
        NEW.external_system, NEW.external_ref, NEW.tenant_id,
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
        id, delivery_id, line_no, schedule_id, order_line_id, fulfillment_line_id,
        item_id, uom_id, planned_qty, lot_no, serial_no, status, project_task_id,
        hu_no, hu_type, billed_qty, tenant_id, created_at, updated_at)
    VALUES (
        COALESCE(NEW.id, (SELECT COALESCE(MAX(id), 0) + 1 FROM delivery_lines)),
        NEW.delivery_id,
        (SELECT COALESCE(MAX(line_no), 0) + 10 FROM delivery_lines
          WHERE delivery_id = NEW.delivery_id),
        NEW.schedule_id, NEW.order_line_id, NEW.fulfillment_line_id,
        NEW.item_id, NEW.uom_id,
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

#: 需要新增的物理列：(表, 列, 类型)
NEW_COLUMNS = (
    (DELIVERY_TABLE, 'external_system', 'TEXT'),
    (DELIVERY_TABLE, 'external_ref', 'TEXT'),
    (DELIVERY_LINE_TABLE, 'fulfillment_line_id', 'INTEGER'),
    (DELIVERY_LINE_TABLE, 'shipped_qty', 'REAL'),
)

INDEX_SQL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s '
    '(tenant_id, external_system, external_ref) '
    'WHERE external_system IS NOT NULL AND external_ref IS NOT NULL'
    % (EXTERNAL_INDEX, DELIVERY_TABLE))


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _view_exists(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'view'


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _index_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        (name,)).fetchone()
    return bool(row)


def _count(conn, table):
    return int(conn.execute('SELECT count(1) FROM %s' % table).fetchone()[0])


def _category_expr(conn, trigger: bool):
    """单据类别表达式：z 优先 type_definitions，其次订单上的类型，最后行上冗余值。"""
    table = 'type_definitions'
    if not _table_exists(conn, table):
        return ("COALESCE(NEW.document_category, 'standard')" if trigger
                else "COALESCE(d.document_category, 'standard')")
    if trigger:
        parts = ["NULLIF((SELECT td.document_category FROM type_definitions td "
                 "WHERE td.id = NEW.document_type_id), '')"]
        if _table_exists(conn, 'sales_orders'):
            parts.append("NULLIF((SELECT td2.document_category FROM sales_orders so "
                         "JOIN type_definitions td2 ON td2.id = so.document_type_id "
                         "WHERE so.id = NEW.order_id), '')")
        parts.append("COALESCE(NEW.document_category, 'standard')")
        return 'COALESCE(%s)' % ', '.join(parts)
    return ("COALESCE(NULLIF((SELECT td.document_category "
            "FROM type_definitions td WHERE td.id = d.document_type_id), ''), "
            "d.document_category, 'standard')")


def _ledger_sql():
    """复用 v302 的台账视图 SQL（发货方向按类别派生）。"""
    from meta.migrations import v302__shipment_return_classification as v302
    return v302._ledger_sql()


def _ensure_columns(conn):
    added = []
    for table, column, sql_type in NEW_COLUMNS:
        if not _table_exists(conn, table):
            raise RuntimeError('缺表 %s，无法补列 %s' % (table, column))
        if column in _columns(conn, table):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, sql_type))
        added.append('%s.%s' % (table, column))
    return added


def _rebuild_views(conn):
    """先拆依赖 shipments 的台账视图，再重建发货视图 + 写穿透触发器。"""
    for view in (LEDGER_LINE, LEDGER_HEADER):
        if _view_exists(conn, view):
            conn.execute('DROP VIEW %s' % view)
    conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_LINE)
    conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_HEADER)
    conn.execute(HEADER_VIEW_TEMPLATE % {
        'category': _category_expr(conn, trigger=False),
        'filter': SHIPMENT_FILTER})
    conn.execute(LINE_VIEW_TEMPLATE % {'filter': SHIPMENT_FILTER})

    category = _category_expr(conn, trigger=True)
    triggers = (
        ('shipments_ins', HEADER_INSERT_TRIGGER % {'category': category}),
        ('shipments_upd', HEADER_UPDATE_TRIGGER % {'category': category}),
        ('shipments_del', HEADER_DELETE_TRIGGER),
        ('shipment_lines_ins', LINE_INSERT_TRIGGER),
        ('shipment_lines_upd', LINE_UPDATE_TRIGGER),
        ('shipment_lines_del', LINE_DELETE_TRIGGER),
    )
    for name, sql in triggers:
        conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        conn.execute(sql)

    if _view_exists(conn, 'transfer_shipments') and _view_exists(conn, RECEIPT_HEADER):
        header_sql, line_sql = _ledger_sql()
        conn.execute('CREATE VIEW %s AS\n%s' % (LEDGER_HEADER, header_sql))
        conn.execute('CREATE VIEW %s AS\n%s' % (LEDGER_LINE, line_sql))


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v508] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v508] 开始: 运输履约对齐（外部业务键 + 履约行可见）')
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, DELIVERY_TABLE):
            raise RuntimeError('缺表 %s' % DELIVERY_TABLE)

        before = {table: _count(conn, table)
                  for table, _, _ in NEW_COLUMNS if _table_exists(conn, table)}

        added = _ensure_columns(conn)
        if added:
            print('  - [ALTER] 补列 %s' % ', '.join(added))
        else:
            print('  - [SKIP] 物理列已就绪')

        conn.execute(INDEX_SQL)
        print('  - [INDEX] %s' % EXTERNAL_INDEX)

        _rebuild_views(conn)
        print('  - [CREATE] shipments / shipment_lines 视图 + 写穿透触发器')
        if _view_exists(conn, LEDGER_HEADER):
            print('  - [CREATE] 统一台账视图')

        for table, count in before.items():
            if _count(conn, table) != count:
                raise RuntimeError('%s 行数被改变: %d -> %d'
                                   % (table, count, _count(conn, table)))

        conn.commit()
        print('[v508] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v508] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v508 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table, column, _ in NEW_COLUMNS:
            if column not in _columns(conn, table):
                print('[v508 verify] FAIL: 缺列 %s.%s' % (table, column))
                ok = False
        if not _index_exists(conn, EXTERNAL_INDEX):
            print('[v508 verify] FAIL: 缺索引 %s' % EXTERNAL_INDEX)
            ok = False
        for view in (SHIPMENT_HEADER, SHIPMENT_LINE, RECEIPT_HEADER, RECEIPT_LINE,
                     LEDGER_HEADER, LEDGER_LINE):
            if _view_exists(conn, view) is False and view in (
                    LEDGER_HEADER, LEDGER_LINE):
                continue
            if _view_exists(conn, view) is False:
                print('[v508 verify] FAIL: 视图 %s 不存在' % view)
                ok = False
        for column in ('external_system', 'external_ref'):
            if column not in _columns(conn, SHIPMENT_HEADER):
                print('[v508 verify] FAIL: 视图缺列 %s.%s' % (SHIPMENT_HEADER, column))
                ok = False
        for column in ('fulfillment_line_id', 'shipped_qty'):
            if column not in _columns(conn, SHIPMENT_LINE):
                print('[v508 verify] FAIL: 视图缺列 %s.%s' % (SHIPMENT_LINE, column))
                ok = False
        return ok
    finally:
        conn.close()


def down(db_path):
    """回滚：恢复 v302 视图/触发器，删除外部键索引（列保留，SQLite 删列有版本限制）。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v508 down] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v508 down] 回滚: 删除外部键索引并恢复旧视图')
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP INDEX IF EXISTS %s' % EXTERNAL_INDEX)
        for view in (LEDGER_LINE, LEDGER_HEADER):
            if _view_exists(conn, view):
                conn.execute('DROP VIEW %s' % view)
        conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_LINE)
        conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_HEADER)

        from meta.migrations import v302__shipment_return_classification as v302
        conn.execute(v302.HEADER_VIEW_TEMPLATE % {
            'category': _category_expr(conn, trigger=False),
            'filter': v302.SHIPMENT_FILTER})
        conn.execute(v302.LINE_VIEW_TEMPLATE % {'filter': v302.SHIPMENT_FILTER})
        for name, sql in v302._build_triggers(conn):
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
            conn.execute(sql)
        if _view_exists(conn, 'transfer_shipments') and _view_exists(conn, RECEIPT_HEADER):
            header_sql, line_sql = _ledger_sql()
            conn.execute('CREATE VIEW %s AS\n%s' % (LEDGER_HEADER, header_sql))
            conn.execute('CREATE VIEW %s AS\n%s' % (LEDGER_LINE, line_sql))
        conn.commit()
        print('[v508 down] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v508 down] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def rollback(db_path):
    return down(db_path)


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print('用法: python -m meta.migrations.v508__transport_fulfillment_alignment <db_path>')
        sys.exit(1)
    sys.exit(0 if migrate(sys.argv[1]) else 1)