# -*- coding: utf-8 -*-
"""[v298 2026-11-19] 出站发货统一到交付模型（阶段二 M3）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §4.2 / §4.3 / §6
  docs/specs/spec-unified-delivery-phase2-2026-11-19/spec.md §6（M3 锁定原则）

范围:
  1. deliveries / delivery_lines 补齐发货侧所需列（不新建物理表）。
  2. 旧表降级：shipments / shipment_lines 在确认为空后改为兼容视图
     （doc_type='sales_delivery'），非空则中止（安全阀）。
  3. 兼容视图挂 INSTEAD OF 触发器：
       · 保留旧 SQL 的写入口（ShipmentService / 冲销原语 / 序列号 / 装箱 /
         开票回填），物理写入只有 deliveries / delivery_lines（禁双写）；
       · 状态映射：staged → released + staged_at（备货不作为独立状态），
         delivered → arrived；视图层反向映射，旧 API 看到的仍是旧状态。
  4. POD：signature_ref → pod_ref；签收（delivered）时写 pod_received_at。

幂等:
  列 / 视图 / 触发器均先 DROP 后建，重复执行安全。

回滚:
  DROP 触发器 + 视图 → 重建旧 shipments / shipment_lines 空表；
  deliveries/delivery_lines 追加列保留（SQLite 不支持删列）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v298__shipment_unified_delivery'

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
OLD_HEADER = 'shipments'
OLD_LINE = 'shipment_lines'
DOC_TYPE = 'sales_delivery'

HEADER_COLUMNS = (
    ('document_category', 'VARCHAR(20)'),
    ('source', 'VARCHAR(20)'),
    ('staged_at', 'DATETIME'),
    ('tenant_id', 'INTEGER'),
)

LINE_COLUMNS = (
    ('billed_qty', 'REAL'),
    ('tenant_id', 'INTEGER'),
)

HEADER_VIEW_SQL = """CREATE VIEW shipments AS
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
       d.document_category,
       d.reversed_at,
       d.reversal_reason,
       d.remark,
       d.created_at,
       d.updated_at,
       d.tenant_id
FROM deliveries d
WHERE d.doc_type = 'sales_delivery'"""

LINE_VIEW_SQL = """CREATE VIEW shipment_lines AS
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
    SELECT id FROM deliveries WHERE doc_type = 'sales_delivery')"""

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
        NEW.delivery_no, 'sales_delivery', 'outbound', 'departure',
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
        NEW.source, COALESCE(NEW.document_category, 'standard'),
        NEW.reversed_at, NEW.reversal_reason, NEW.remark, NEW.tenant_id,
        COALESCE(NEW.created_at, CURRENT_TIMESTAMP),
        COALESCE(NEW.updated_at, CURRENT_TIMESTAMP));
END"""

HEADER_UPDATE_TRIGGER = """CREATE TRIGGER shipments_upd
INSTEAD OF UPDATE ON shipments
BEGIN
    UPDATE deliveries SET
        delivery_no = NEW.delivery_no,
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
        document_category = NEW.document_category,
        reversed_at = NEW.reversed_at,
        reversal_reason = NEW.reversal_reason,
        remark = NEW.remark,
        tenant_id = NEW.tenant_id,
        updated_at = COALESCE(NEW.updated_at, CURRENT_TIMESTAMP)
    WHERE id = NEW.id AND doc_type = 'sales_delivery';
END"""

HEADER_DELETE_TRIGGER = """CREATE TRIGGER shipments_del
INSTEAD OF DELETE ON shipments
BEGIN
    DELETE FROM delivery_lines WHERE delivery_id = OLD.id;
    DELETE FROM deliveries
     WHERE id = OLD.id AND doc_type = 'sales_delivery';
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

TRIGGERS = (
    ('shipments_ins', HEADER_INSERT_TRIGGER),
    ('shipments_upd', HEADER_UPDATE_TRIGGER),
    ('shipments_del', HEADER_DELETE_TRIGGER),
    ('shipment_lines_ins', LINE_INSERT_TRIGGER),
    ('shipment_lines_upd', LINE_UPDATE_TRIGGER),
    ('shipment_lines_del', LINE_DELETE_TRIGGER),
)

OLD_HEADER_DDL = """CREATE TABLE IF NOT EXISTS shipments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_no VARCHAR(30) NOT NULL UNIQUE,
    order_id INTEGER,
    ship_from_location_id INTEGER,
    ship_to_party_id INTEGER,
    ship_to_address_text VARCHAR(200),
    carrier_name VARCHAR(80),
    tracking_no VARCHAR(80),
    waybill_no VARCHAR(40),
    planned_ship_date DATE,
    actual_ship_date DATETIME,
    actual_arrival_date DATETIME,
    signature_ref VARCHAR(200),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    source VARCHAR(20) NOT NULL DEFAULT 'order',
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    document_type_id INTEGER,
    project_id INTEGER,
    reversed_at DATETIME,
    reversal_reason VARCHAR(200),
    document_category VARCHAR(20) NOT NULL DEFAULT 'standard',
    tenant_id INTEGER
)"""

OLD_LINE_DDL = """CREATE TABLE IF NOT EXISTS shipment_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL NOT NULL,
    lot_no VARCHAR(60),
    serial_no VARCHAR(200),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    created_at DATETIME,
    updated_at DATETIME,
    project_task_id INTEGER,
    hu_no VARCHAR(40),
    hu_type VARCHAR(20),
    billed_qty REAL DEFAULT 0,
    tenant_id INTEGER
)"""


def _object_type(conn, name):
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
    existing = _columns(conn, table)
    for name, ddl in columns:
        if name in existing:
            print('  - [SKIP] %s.%s 已存在' % (table, name))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
        print('  - [ADD] %s.%s %s' % (table, name, ddl))


def _demote_old_tables(conn):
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


def _create_triggers(conn):
    for name, sql in TRIGGERS:
        conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        conn.execute(sql)
    print('  - [CREATE] 写穿透触发器 %d 个' % len(TRIGGERS))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v298] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v298] 开始: %s' % db_path)
        conn.execute('BEGIN IMMEDIATE')
        _add_columns(conn, DELIVERY_TABLE, HEADER_COLUMNS)
        _add_columns(conn, DELIVERY_LINE_TABLE, LINE_COLUMNS)
        _demote_old_tables(conn)
        _create_triggers(conn)
        conn.commit()
        print('[v298] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v298] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v298 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        header_cols = _columns(conn, DELIVERY_TABLE)
        for name, _ddl in HEADER_COLUMNS:
            if name not in header_cols:
                print('[v298 verify] FAIL: deliveries 缺列 %s' % name)
                ok = False
        line_cols = _columns(conn, DELIVERY_LINE_TABLE)
        for name, _ddl in LINE_COLUMNS:
            if name not in line_cols:
                print('[v298 verify] FAIL: delivery_lines 缺列 %s' % name)
                ok = False
        for view in (OLD_HEADER, OLD_LINE):
            if not _view_exists(conn, view):
                print('[v298 verify] FAIL: %s 不是视图' % view)
                ok = False
        for name, _sql in TRIGGERS:
            if _object_type(conn, name) != 'trigger':
                print('[v298 verify] FAIL: 触发器 %s 缺失' % name)
                ok = False
        if not ok:
            print('[v298 verify] FAIL')
            return False
        print('[v298 verify] deliveries=%d shipments=%d shipment_lines=%d'
              % (_count(conn, DELIVERY_TABLE), _count(conn, OLD_HEADER),
                 _count(conn, OLD_LINE)))
        print('[v298 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v298 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v298 rollback] 开始')
        for name, _sql in TRIGGERS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        for view in (OLD_LINE, OLD_HEADER):
            if _view_exists(conn, view):
                conn.execute('DROP VIEW %s' % view)
                print('  - [DROP] 视图 %s' % view)
        conn.execute(OLD_LINE_DDL)
        conn.execute(OLD_HEADER_DDL)
        print('  - [CREATE] 旧表 %s / %s' % (OLD_HEADER, OLD_LINE))
        print('  - [KEEP] deliveries/delivery_lines 追加列保留（SQLite 不支持删列）')
        conn.commit()
        print('[v298 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v298 rollback] 失败: %s' % exc)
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
