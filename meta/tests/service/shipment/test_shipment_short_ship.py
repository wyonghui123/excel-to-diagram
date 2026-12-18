# -*- coding: utf-8 -*-
"""A0 交货行实发量（短装）测试。

依据: docs/specs/spec-warehouse-delivery-factory-service-collaboration-2026-12-11.md
      §0.5.1 F-2 / F-2a、§0.5.2 SSOT-1、§3.0 A0

口径:
  · `delivery_lines.shipped_qty` 的唯一生产写入口 = `ship_confirm`；
  · `delivery_lines.arrived_qty` 的唯一生产写入口 = `receive`；
  · 计划行 `delivered_qty` = Σ COALESCE(shipped_qty, planned_qty)（三状态）。

测试策略: 内存 SQLite 真 SQL（统一库形态：deliveries + delivery_lines + 兼容视图），
逐行实发量、计划行回写、签收到货量与序列号预检口径都靠真 SQL 验证。
"""

import os
from contextlib import contextmanager
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.shipment_service import ShipmentError, ShipmentService

_ORDER_ID = 10
_ORDER_LINE_ID = 100
_SCHEDULE_ID = 1
_DELIVERY_ID = 1

_SCHEMA = """
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY,
    code TEXT
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    document_category TEXT
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    org_id INTEGER,
    order_date TEXT,
    status TEXT,
    ship_to_party_id INTEGER,
    ship_to_address_text TEXT,
    document_type_id INTEGER,
    fulfillment_status TEXT DEFAULT 'not_started',
    updated_at TEXT
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    project_task_id INTEGER DEFAULT 0,
    status TEXT,
    return_reason TEXT
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    batch_tracked INTEGER DEFAULT 0,
    serial_tracked INTEGER DEFAULT 0,
    require_on_issue INTEGER DEFAULT 0
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER DEFAULT 1,
    order_id INTEGER,
    line_id INTEGER,
    schedule_kind TEXT,
    plant_location_id INTEGER,
    promised_date TEXT,
    promised_qty REAL,
    delivered_qty REAL DEFAULT 0,
    delivery_id INTEGER,
    status TEXT,
    updated_at TEXT
);
CREATE TABLE deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    delivery_no TEXT,
    doc_type TEXT DEFAULT 'sales_delivery',
    source_doc_type TEXT,
    document_type_id INTEGER,
    document_category TEXT,
    order_id INTEGER,
    project_id INTEGER,
    status TEXT NOT NULL DEFAULT 'released',
    from_location_id INTEGER,
    to_party_id INTEGER,
    to_address_text TEXT,
    carrier_name TEXT,
    tracking_no TEXT,
    waybill_no TEXT,
    planned_date TEXT,
    released_at TEXT,
    staged_at TEXT,
    shipped_at TEXT,
    arrived_at TEXT,
    cancelled_at TEXT,
    reversed_at TEXT,
    reversal_reason TEXT,
    pod_ref TEXT,
    pod_received_at TEXT,
    transit_mode TEXT DEFAULT 'none',
    transit_location_id INTEGER,
    transit_org_id INTEGER,
    source TEXT,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE delivery_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    delivery_id INTEGER NOT NULL,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    planned_qty REAL NOT NULL DEFAULT 0,
    shipped_qty REAL,
    arrived_qty REAL,
    billed_qty REAL,
    lot_no TEXT,
    serial_no TEXT,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    hu_no TEXT,
    hu_type TEXT,
    fulfillment_line_id INTEGER,
    project_id INTEGER,
    status TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE VIEW shipments AS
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
       'standard' AS document_category,
       d.reversed_at,
       d.reversal_reason,
       d.remark,
       d.created_at,
       d.updated_at
  FROM deliveries d
 WHERE (d.doc_type = 'sales_delivery'
        OR (d.doc_type = 'sales_return'
            AND COALESCE(d.source_doc_type, '') <> 'sales_return'));
CREATE VIEW shipment_lines AS
SELECT l.id,
       l.delivery_id,
       l.schedule_id,
       l.order_line_id,
       l.item_id,
       l.uom_id,
       l.planned_qty AS qty,
       l.lot_no,
       l.serial_no,
       l.project_task_id,
       l.hu_no,
       l.hu_type,
       l.status,
       l.created_at,
       l.updated_at
  FROM delivery_lines l
 WHERE l.delivery_id IN (
       SELECT d.id FROM deliveries d
        WHERE (d.doc_type = 'sales_delivery'
               OR (d.doc_type = 'sales_return'
                   AND COALESCE(d.source_doc_type, '') <> 'sales_return')));
"""


class _MemDS:
    """sqlite3 连接 → DataSource 形状。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))

    @contextmanager
    def transaction(self):
        yield


def _db(line_specs):
    """建统一库夹具：1 张交货单 + 指定交付行，状态 released + 已拣货。"""
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    conn.execute("INSERT INTO orgs (id, code) VALUES (1, 'SH')")
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, org_id, order_date, status) "
        "VALUES (?, 'SO-1', 1, '2026-12-01', 'confirmed')", [_ORDER_ID])
    conn.execute(
        "INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, "
        "project_task_id, status) VALUES (?, ?, 900, 3, 0, 'open')",
        [_ORDER_LINE_ID, _ORDER_ID])
    conn.execute(
        "INSERT INTO sales_order_schedules (id, tenant_id, order_id, line_id, "
        "schedule_kind, plant_location_id, promised_date, promised_qty, "
        "delivered_qty, status) VALUES (?, 1, ?, ?, 'delivery', 7, "
        "'2026-12-20', 10, 0, 'confirmed')",
        [_SCHEDULE_ID, _ORDER_ID, _ORDER_LINE_ID])
    conn.execute(
        "INSERT INTO items (id, batch_tracked, serial_tracked) "
        "VALUES (900, 0, 0)")
    conn.execute(
        "INSERT INTO deliveries (id, tenant_id, delivery_no, doc_type, "
        "source_doc_type, order_id, status, from_location_id, to_party_id, "
        "to_address_text, released_at, staged_at, transit_mode, source, "
        "created_at, updated_at) VALUES (?, 1, 'DN-1', 'sales_delivery', '', "
        "?, 'released', 7, 500, '上海市浦东新区世纪大道 100 号', "
        "'2026-12-05 10:00:00', '2026-12-05 11:00:00', 'none', 'manual', "
        "'2026-12-05 10:00:00', '2026-12-05 11:00:00')",
        [_DELIVERY_ID, _ORDER_ID])
    for index, spec in enumerate(line_specs, start=1):
        conn.execute(
            "INSERT INTO delivery_lines (id, tenant_id, delivery_id, "
            "schedule_id, order_line_id, item_id, uom_id, planned_qty, "
            "hu_no, hu_type, status, created_at, updated_at) "
            "VALUES (?, 1, ?, ?, ?, 900, 3, ?, ?, ?, 'released', "
            "'2026-12-05', '2026-12-05')",
            [index, _DELIVERY_ID, _SCHEDULE_ID, _ORDER_LINE_ID,
             spec['qty'], spec.get('hu_no'), spec.get('hu_type')])
    conn.commit()
    return conn


def _line_row(conn, line_id=1):
    return conn.execute(
        'SELECT status, shipped_qty, arrived_qty FROM delivery_lines WHERE id = ?',
        [line_id]).fetchone()


def _schedule_row(conn):
    return conn.execute(
        'SELECT delivered_qty, status FROM sales_order_schedules WHERE id = ?',
        [_SCHEDULE_ID]).fetchone()


def _header_status(conn, delivery_id=_DELIVERY_ID):
    return conn.execute('SELECT status, shipped_at FROM deliveries WHERE id = ?',
                        [delivery_id]).fetchone()


def test_short_ship_writes_shipped_qty_and_counts_only_actual():
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))
    result = svc.ship_confirm(_DELIVERY_ID,
                              ship_lines=[{'line_id': 1, 'shipped_qty': 3}])

    assert result['status'] == 'shipped'
    status, shipped_qty, arrived_qty = _line_row(conn)
    assert status == 'shipped'
    assert shipped_qty == pytest.approx(3)
    assert arrived_qty is None
    delivered_qty, schedule_status = _schedule_row(conn)
    assert delivered_qty == pytest.approx(3)
    assert schedule_status != 'completed'
    header_status, shipped_at = _header_status(conn)
    assert header_status == 'shipped'
    assert shipped_at


def test_unlisted_lines_default_to_planned_qty():
    conn = _db([{'qty': 10}, {'qty': 5}])
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID,
                     ship_lines=[{'line_id': 1, 'shipped_qty': 2}])

    assert _line_row(conn, 1)[1] == pytest.approx(2)
    assert _line_row(conn, 2)[1] == pytest.approx(5)
    assert _schedule_row(conn)[0] == pytest.approx(7)


def test_no_ship_lines_means_full_ship():
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID)

    assert _line_row(conn)[1] == pytest.approx(10)
    assert _schedule_row(conn)[0] == pytest.approx(10)
    assert _schedule_row(conn)[1] == 'completed'


def test_over_ship_rejected_without_side_effects():
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))

    with pytest.raises(ShipmentError) as exc:
        svc.ship_confirm(_DELIVERY_ID,
                         ship_lines=[{'line_id': 1, 'shipped_qty': 11}])
    assert exc.value.rule == 'DN_SHIP_QTY_EXCEED'

    assert _line_row(conn) == ('released', None, None)
    assert _header_status(conn)[0] == 'released'
    assert _schedule_row(conn)[0] == pytest.approx(0)


def test_zero_qty_rejected():
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))

    with pytest.raises(ShipmentError) as exc:
        svc.ship_confirm(_DELIVERY_ID,
                         ship_lines=[{'line_id': 1, 'shipped_qty': 0}])
    assert exc.value.rule == 'DN_SHIP_QTY_EXCEED'


def test_foreign_line_rejected():
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))

    with pytest.raises(ShipmentError) as exc:
        svc.ship_confirm(_DELIVERY_ID,
                         ship_lines=[{'line_id': 99, 'shipped_qty': 1}])
    assert exc.value.rule == 'DN_LINE_NOT_FOUND'


def test_hu_line_short_ship_forbidden():
    conn = _db([{'qty': 10, 'hu_no': 'HU-1', 'hu_type': 'carton'}])
    svc = ShipmentService(_MemDS(conn))

    with pytest.raises(ShipmentError) as exc:
        svc.ship_confirm(_DELIVERY_ID,
                         ship_lines=[{'line_id': 1, 'shipped_qty': 3}])
    assert exc.value.rule == 'DN_HU_SHORT_SHIP_FORBIDDEN'
    assert _line_row(conn) == ('released', None, None)


def test_serial_precheck_uses_actual_qty(monkeypatch):
    class _FakeSerialService:
        captured = None

        def __init__(self, ds):
            self.ds = ds

        def precheck_shipment(self, shipment_id, qty_map=None):
            type(self).captured = (shipment_id, dict(qty_map or {}))

    monkeypatch.setattr(
        'meta.services.serial_number_service.serial_schema_ready',
        lambda ds: True)
    monkeypatch.setattr(
        'meta.services.serial_number_service.SerialNumberService',
        _FakeSerialService)

    conn = _db([{'qty': 10}, {'qty': 5}])
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID,
                     ship_lines=[{'line_id': 1, 'shipped_qty': 3}])

    assert _FakeSerialService.captured == (_DELIVERY_ID, {1: 3.0, 2: 5.0})


def test_receive_writes_arrived_qty_from_shipped():
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID,
                     ship_lines=[{'line_id': 1, 'shipped_qty': 3}])

    result = svc.receive(_DELIVERY_ID, signature_ref='POD-1')

    assert result['status'] == 'delivered'
    status, shipped_qty, arrived_qty = _line_row(conn)
    assert status == 'delivered'
    assert shipped_qty == pytest.approx(3)
    assert arrived_qty == pytest.approx(3)
    assert _header_status(conn)[0] == 'arrived'


def test_receive_without_shipped_qty_falls_back_to_planned():
    conn = _db([{'qty': 10}])
    # 历史数据：已 shipped 但没有实发量（A0 之前落库的行）
    conn.execute(
        "UPDATE deliveries SET status = 'shipped', shipped_at = "
        "'2026-12-06 09:00:00' WHERE id = ?", [_DELIVERY_ID])
    conn.execute(
        "UPDATE delivery_lines SET status = 'shipped' WHERE delivery_id = ?",
        [_DELIVERY_ID])
    svc = ShipmentService(_MemDS(conn))

    svc.receive(_DELIVERY_ID)

    assert _line_row(conn)[2] == pytest.approx(10)


def test_repeat_ship_confirm_is_idempotent():
    """⑤：重复发运确认幂等返回，实发量与计划行交付量都不再变化。"""
    conn = _db([{'qty': 10}])
    svc = ShipmentService(_MemDS(conn))
    first = svc.ship_confirm(_DELIVERY_ID,
                             ship_lines=[{'line_id': 1, 'shipped_qty': 3}])
    assert not first.get('idempotent')

    second = svc.ship_confirm(_DELIVERY_ID,
                              ship_lines=[{'line_id': 1, 'shipped_qty': 10}])
    assert second['idempotent'] is True
    assert second['id'] == first['id']
    assert _line_row(conn)[1] == pytest.approx(3)
    assert _schedule_row(conn)[0] == pytest.approx(3)

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
