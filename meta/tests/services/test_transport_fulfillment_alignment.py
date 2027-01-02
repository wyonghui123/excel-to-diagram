# ALLOW_SQLITE_SYNTAX: 内存 sqlite3 自建 v508 视图/触发器 + PRAGMA 索引校验（已登记 sqlite-only 文件）
# ALLOW_RAW_SQL: 统一库形态夹具需自建物理表 + 兼容视图（v508 模板）+ 写穿透触发器。
# -*- coding: utf-8 -*-
"""运输 ↔ 履约对齐（A1 / A2 / A3）与验收 S1–S7。

依据: docs/specs/spec-warehouse-delivery-factory-service-collaboration-2026-12-11.md
      §3.1 A1 / §3.2 A2 / §3.3 A3、§5 验收清单

口径:
  · `shipment_lines` 视图露出 `fulfillment_line_id` / `shipped_qty`，物理列
    `delivery_lines` 是唯一真源；视图 INSERT/UPDATE 触发器**不映射** `shipped_qty`；
  · `deliveries` 外部业务键 `(tenant_id, external_system, external_ref)` 幂等建单：
    同键同指纹返回既有单，同键异指纹拒绝（DN_EXTERNAL_REF_CONFLICT）；
  · 交付量 = Σ `COALESCE(shipped_qty, planned_qty)`，只认物理行状态
    `shipped / delivered / closed`（不认视图别名 `arrived → delivered`）。

测试策略: 内存 SQLite 真 SQL；视图与触发器直接复用 v508 迁移模板，
确保测试夹具与线上 DDL 同源。
"""

import ast
import inspect
import os
import sqlite3
import sys
from contextlib import contextmanager

import pytest
from meta.tests import test_db_support as _b227_tds

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

from meta.core.models import registry  # noqa: E402
from meta.core.schema_generator import SchemaGenerator  # noqa: E402
from meta.migrations import (  # noqa: E402
    v508__transport_fulfillment_alignment as v508,
)
from meta.services import transport_fulfillment_summary as summary_module  # noqa: E402
from meta.services.internal_iso_match_service import InternalIsoMatchService  # noqa: E402
from meta.services.shipment_service import ShipmentError, ShipmentService  # noqa: E402
from meta.services.transport_fulfillment_summary import summarize_by_delivery  # noqa: E402

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: 运输履约对齐测试依赖内存 SQLite 视图/触发器，PG 下模块级 skip'),
]

SCHEMA_DIR = os.path.join(ROOT, 'meta', 'schemas')

_ORDER_ID = 10
_ORDER_LINE_ID = 100
_SCHEDULE_FULL = 1
_SCHEDULE_PARTIAL = 2
_DELIVERY_ID = 1
_FULFILLMENT_LINE = 501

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
    source_purchase_order_id INTEGER,
    document_type_id INTEGER,
    document_category TEXT,
    ship_to_party_id INTEGER,
    ship_to_address_text TEXT,
    updated_at TEXT
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    line_no INTEGER,
    order_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    project_task_id INTEGER DEFAULT 0,
    status TEXT,
    source_purchase_order_id INTEGER,
    source_purchase_order_line_id INTEGER
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    batch_tracked INTEGER DEFAULT 0,
    serial_tracked INTEGER DEFAULT 0,
    require_on_issue INTEGER DEFAULT 0
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER NOT NULL DEFAULT 1,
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
    tenant_id INTEGER NOT NULL DEFAULT 1,
    delivery_no TEXT,
    doc_type TEXT NOT NULL DEFAULT 'sales_delivery',
    direction TEXT,
    title_transfer_point TEXT,
    source_doc_type TEXT,
    document_type_id INTEGER,
    document_category TEXT,
    order_id INTEGER,
    project_id INTEGER,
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
    pod_ref TEXT,
    pod_received_at TEXT,
    transit_mode TEXT DEFAULT 'none',
    transit_location_id INTEGER,
    transit_org_id INTEGER,
    status TEXT NOT NULL DEFAULT 'draft',
    source TEXT,
    remark TEXT,
    reversed_at TEXT,
    reversal_reason TEXT,
    external_system TEXT,
    external_ref TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE UNIQUE INDEX uq_deliveries_external_ref
    ON deliveries (tenant_id, external_system, external_ref)
 WHERE external_system IS NOT NULL AND external_ref IS NOT NULL;
CREATE TABLE delivery_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    delivery_id INTEGER NOT NULL,
    line_no INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    fulfillment_line_id INTEGER,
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
    status TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY,
    fulfillment_no TEXT
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY,
    fulfillment_order_id INTEGER,
    fulfillment_line_no TEXT,
    item_id INTEGER
);
CREATE TABLE receipts (
    id INTEGER PRIMARY KEY,
    status TEXT
);
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY,
    receipt_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    qty_received REAL
);
CREATE TABLE purchase_order_schedules (
    id INTEGER PRIMARY KEY,
    line_id INTEGER
);
CREATE TABLE vendor_invoices (
    id INTEGER PRIMARY KEY,
    status TEXT
);
CREATE TABLE vendor_invoice_lines (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER,
    schedule_id INTEGER,
    receipt_line_id INTEGER,
    shipment_line_id INTEGER,
    qty REAL
);
"""

_VIEW_PARAMS = {
    'category': "COALESCE(d.document_category, 'standard')",
    'filter': v508.SHIPMENT_FILTER,
}
_TRIGGER_PARAMS = {
    'category': "COALESCE(NEW.document_category, 'standard')",
    'filter': v508.SHIPMENT_FILTER,
}

_DDL = (
    v508.HEADER_VIEW_TEMPLATE % _VIEW_PARAMS,
    v508.LINE_VIEW_TEMPLATE % _VIEW_PARAMS,
    v508.HEADER_INSERT_TRIGGER % _TRIGGER_PARAMS,
    v508.HEADER_UPDATE_TRIGGER % _TRIGGER_PARAMS,
    v508.LINE_INSERT_TRIGGER % _TRIGGER_PARAMS,
    v508.LINE_UPDATE_TRIGGER % _TRIGGER_PARAMS,
)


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


@pytest.fixture(scope='module', autouse=True)
def _load_schema_registry():
    registry.reload(SCHEMA_DIR)


def _db(seed_delivery=False):
    """统一库形态夹具：物理表 + v508 视图/触发器 + 主数据。"""
    conn = sqlite3.connect(':memory:')
    conn.executescript(_SCHEMA)
    for sql in _DDL:
        conn.execute(sql)
    conn.execute("INSERT INTO orgs (id, code) VALUES (1, 'SH')")
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, org_id, order_date, status, "
        "ship_to_party_id, ship_to_address_text) VALUES (?, 'SO-1', 1, "
        "'2026-12-01', 'confirmed', 500, '上海市浦东新区世纪大道 100 号')",
        [_ORDER_ID])
    conn.execute(
        "INSERT INTO sales_order_lines (id, line_no, order_id, item_id, uom_id, "
        "project_task_id, status) VALUES (?, 10, ?, 900, 3, 0, 'open')",
        [_ORDER_LINE_ID, _ORDER_ID])
    conn.execute(
        "INSERT INTO sales_order_schedules (id, tenant_id, order_id, line_id, "
        "schedule_kind, plant_location_id, promised_date, promised_qty, "
        "delivered_qty, status) VALUES (?, 1, ?, ?, 'delivery', 7, "
        "'2026-12-20', 10, 0, 'confirmed')",
        [_SCHEDULE_FULL, _ORDER_ID, _ORDER_LINE_ID])
    conn.execute(
        "INSERT INTO sales_order_schedules (id, tenant_id, order_id, line_id, "
        "schedule_kind, plant_location_id, promised_date, promised_qty, "
        "delivered_qty, status) VALUES (?, 1, ?, ?, 'delivery', 7, "
        "'2026-12-20', 5, 0, 'confirmed')",
        [_SCHEDULE_PARTIAL, _ORDER_ID, _ORDER_LINE_ID])
    conn.execute(
        "INSERT INTO items (id, batch_tracked, serial_tracked, require_on_issue) "
        "VALUES (900, 0, 0, 0)")
    conn.execute(
        "INSERT INTO items (id, batch_tracked, serial_tracked, require_on_issue) "
        "VALUES (901, 0, 0, 0)")
    if seed_delivery:
        conn.execute(
            "INSERT INTO deliveries (id, tenant_id, delivery_no, doc_type, "
            "order_id, status, from_location_id, to_party_id, to_address_text, "
            "released_at, staged_at, transit_mode, source, created_at, updated_at) "
            "VALUES (?, 1, 'DN-1', 'sales_delivery', ?, 'released', 7, 500, "
            "'上海市浦东新区世纪大道 100 号', '2026-12-05 10:00:00', "
            "'2026-12-05 11:00:00', 'none', 'manual', '2026-12-05 10:00:00', "
            "'2026-12-05 11:00:00')",
            [_DELIVERY_ID, _ORDER_ID])
        conn.execute(
            "INSERT INTO delivery_lines (id, tenant_id, delivery_id, line_no, "
            "schedule_id, order_line_id, fulfillment_line_id, item_id, uom_id, "
            "planned_qty, status, created_at, updated_at) VALUES (1, 1, ?, 10, "
            "?, ?, ?, 900, 3, 10, 'released', '2026-12-05', '2026-12-05')",
            [_DELIVERY_ID, _SCHEDULE_FULL, _ORDER_LINE_ID, _FULFILLMENT_LINE])
    conn.commit()
    return conn


def _header(order_id=_ORDER_ID, **extra):
    header = {
        'order_id': order_id,
        'ship_from_location_id': 7,
        'ship_to_address_text': '上海市浦东新区世纪大道 100 号',
    }
    header.update(extra)
    return header


# --------------------------------------------------------------------- A1 契约


def test_view_definitions_expose_fulfillment_and_shipped_columns():
    """S4：YAML 视图定义 → 生成 DDL 含履约行 / 实发量列（视图集合 ⊆ 物理列）。"""
    generator = SchemaGenerator()
    header_sql = generator.generate_create_table(registry.get('shipment'))
    line_sql = generator.generate_create_table(registry.get('shipment_line'))

    assert 'd.external_system' in header_sql
    assert 'd.external_ref' in header_sql
    assert 'l.fulfillment_line_id' in line_sql
    assert 'l.shipped_qty' in line_sql


def test_external_ref_index_is_partial_unique():
    """S1：外部业务键索引在生成器输出中为 partial unique，前导 tenant_id。"""
    generator = SchemaGenerator()
    indexes = generator.generate_create_index(registry.get('delivery'))
    matched = [sql for sql in indexes
               if 'uq_deliveries_external_ref' in sql]
    assert matched, 'deliveries 未声明 uq_deliveries_external_ref'
    ddl = matched[0]
    assert 'UNIQUE' in ddl.upper()
    assert 'tenant_id' in ddl
    assert 'external_system' in ddl and 'external_ref' in ddl
    assert 'WHERE external_system IS NOT NULL' in ddl


def test_view_mirrors_physical_shipped_qty_and_fulfillment_link():
    """S4：视图列值 = 物理列值（同源）。"""
    conn = _db(seed_delivery=True)
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID,
                     ship_lines=[{'line_id': 1, 'shipped_qty': 3}])

    physical = conn.execute(
        'SELECT fulfillment_line_id, shipped_qty, planned_qty '
        'FROM delivery_lines WHERE id = 1').fetchone()
    view = conn.execute(
        'SELECT fulfillment_line_id, shipped_qty, qty '
        'FROM shipment_lines WHERE id = 1').fetchone()
    assert physical[0] == view[0] == _FULFILLMENT_LINE
    assert view[1] == pytest.approx(physical[1]) == pytest.approx(3)
    assert view[2] == pytest.approx(physical[2]) == pytest.approx(10)


def test_view_update_cannot_write_shipped_qty():
    """S3：视图 UPDATE 触发器不映射 shipped_qty ⇒ 没有第二写入口。"""
    conn = _db(seed_delivery=True)
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID,
                     ship_lines=[{'line_id': 1, 'shipped_qty': 3}])

    conn.execute('UPDATE shipment_lines SET shipped_qty = 99, tenant_id = 1 '
                 'WHERE id = 1')
    conn.commit()
    shipped = conn.execute(
        'SELECT shipped_qty FROM delivery_lines WHERE id = 1').fetchone()[0]
    assert shipped == pytest.approx(3)


# --------------------------------------------------------------------- A2 外部键


def test_create_persists_external_keys_and_view_exposes_them():
    conn = _db()
    svc = ShipmentService(_MemDS(conn))

    created = svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-1'),
        [{'schedule_id': _SCHEDULE_FULL, 'qty': 10}])

    row = conn.execute(
        'SELECT tenant_id, external_system, external_ref, status, doc_type '
        'FROM deliveries WHERE id = ?', [created['id']]).fetchone()
    assert row == (1, 'ERP', 'EXT-1', 'draft', 'sales_delivery')
    view = conn.execute(
        'SELECT external_system, external_ref FROM shipments WHERE id = ?',
        [created['id']]).fetchone()
    assert view == ('ERP', 'EXT-1')
    line = conn.execute(
        'SELECT planned_qty, shipped_qty, fulfillment_line_id, status '
        'FROM delivery_lines WHERE delivery_id = ?', [created['id']]).fetchone()
    assert line == (10, None, None, 'draft')


def test_repeat_create_with_same_external_ref_is_idempotent():
    conn = _db()
    svc = ShipmentService(_MemDS(conn))
    lines = [{'schedule_id': _SCHEDULE_FULL, 'qty': 10}]

    created = svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-1'), lines)
    again = svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-1'), lines)

    assert again['id'] == created['id']
    assert again['delivery_no'] == created['delivery_no']
    assert again.get('idempotent') is True
    assert again['status'] == 'draft'
    assert conn.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0] == 1
    assert conn.execute(
        'SELECT COUNT(*) FROM delivery_lines').fetchone()[0] == 1


def test_external_ref_conflict_rejects_without_rows():
    conn = _db()
    svc = ShipmentService(_MemDS(conn))
    svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-1'),
        [{'schedule_id': _SCHEDULE_FULL, 'qty': 10}])

    with pytest.raises(ShipmentError) as exc:
        svc.create_shipment(
            _header(external_system='ERP', external_ref='EXT-1'),
            [{'schedule_id': _SCHEDULE_FULL, 'qty': 4}])
    assert exc.value.rule == 'DN_EXTERNAL_REF_CONFLICT'
    assert conn.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0] == 1
    assert conn.execute(
        'SELECT COUNT(*) FROM delivery_lines').fetchone()[0] == 1


def test_distinct_external_ref_creates_second_shipment():
    conn = _db()
    svc = ShipmentService(_MemDS(conn))

    first = svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-1'),
        [{'schedule_id': _SCHEDULE_FULL, 'qty': 10}])
    second = svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-2'),
        [{'schedule_id': _SCHEDULE_PARTIAL, 'qty': 5}])

    assert second['id'] != first['id']
    assert conn.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0] == 2


def test_external_keys_immutable_after_creation():
    """F-8：UPDATE 触发器不映射外部键 ⇒ 创建后不可变。"""
    conn = _db()
    svc = ShipmentService(_MemDS(conn))
    created = svc.create_shipment(
        _header(external_system='ERP', external_ref='EXT-1'),
        [{'schedule_id': _SCHEDULE_FULL, 'qty': 10}])

    conn.execute("UPDATE shipments SET external_ref = 'EXT-X', tenant_id = 1 "
                 "WHERE id = ?", [created['id']])
    conn.commit()
    ref = conn.execute(
        'SELECT external_ref FROM deliveries WHERE id = ?',
        [created['id']]).fetchone()[0]
    assert ref == 'EXT-1'


# --------------------------------------------------------------------- S6 短装链路


def test_short_ship_then_remaining_then_over_ship_rejected():
    conn = _db(seed_delivery=True)
    svc = ShipmentService(_MemDS(conn))
    svc.ship_confirm(_DELIVERY_ID,
                     ship_lines=[{'line_id': 1, 'shipped_qty': 3}])
    assert conn.execute(
        'SELECT delivered_qty FROM sales_order_schedules WHERE id = ?',
        [_SCHEDULE_FULL]).fetchone()[0] == pytest.approx(3)

    with pytest.raises(ShipmentError) as exc:
        svc.create_shipment(_header(),
                            [{'schedule_id': _SCHEDULE_FULL, 'qty': 8}])
    assert exc.value.rule == 'DN_QTY_EXCEED'

    remaining = svc.create_shipment(
        _header(), [{'schedule_id': _SCHEDULE_FULL, 'qty': 7}])
    svc.release(remaining['id'])
    svc.stage(remaining['id'])
    svc.ship_confirm(remaining['id'])

    delivered_qty, schedule_status = conn.execute(
        'SELECT delivered_qty, status FROM sales_order_schedules WHERE id = ?',
        [_SCHEDULE_FULL]).fetchone()
    assert delivered_qty == pytest.approx(10)
    assert schedule_status == 'completed'


# --------------------------------------------------------------------- A3 聚合


def _seed_summary(conn):
    """两张交货单 + 两条履约行；含延迟到货、跨单合并、已取消行。"""
    for delivery_id, status, doc_type in (
            (1, 'arrived', 'sales_delivery'),
            (2, 'shipped', 'sales_delivery'),
            (3, 'shipped', 'sales_return')):
        conn.execute(
            'INSERT INTO deliveries (id, tenant_id, delivery_no, doc_type, '
            'order_id, status, created_at, updated_at) VALUES (?, 1, ?, ?, ?, ?, '
            "'2026-12-05', '2026-12-05')",
            [delivery_id, 'DN-%s' % delivery_id, doc_type, _ORDER_ID, status])
    conn.execute(
        "INSERT INTO fulfillment_orders (id, fulfillment_no) VALUES (1, 'FO-1')")
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
        "fulfillment_line_no, item_id) VALUES "
        "(501, 1, '10', 900), (502, 1, '20', 901)")
    seed = (
        (1, 1, 501, 900, 10, 3, 'shipped'),
        (2, 2, 501, 900, 10, None, 'delivered'),
        (3, 2, 502, 901, 5, 4, 'shipped'),
        (4, 1, 502, 901, 5, 5, 'cancelled'),
        (5, 3, 501, 900, 2, 2, 'closed'),
    )
    for line_id, delivery_id, fulfillment_line_id, item_id, planned, shipped, status in seed:
        conn.execute(
            'INSERT INTO delivery_lines (id, tenant_id, delivery_id, line_no, '
            'fulfillment_line_id, item_id, uom_id, planned_qty, shipped_qty, '
            'status, created_at, updated_at) VALUES (?, 1, ?, ?, ?, ?, 3, ?, ?, ?, '
            "'2026-12-05', '2026-12-05')",
            [line_id, delivery_id, line_id * 10, fulfillment_line_id, item_id,
             planned, shipped, status])
    conn.commit()


def test_summary_merges_across_deliveries_and_honours_physical_status():
    """A3/S5：跨单合并同履约行；实发量缺省按计划量；物理状态过滤。"""
    conn = _db()
    _seed_summary(conn)

    rows = summarize_by_delivery(_MemDS(conn), delivery_ids=[1, 2])
    by_line = {row['fulfillment_line_id']: row for row in rows}

    assert by_line[501]['fulfillment_no'] == '10'
    assert by_line[501]['shipped_qty'] == pytest.approx(13)
    assert by_line[501]['line_count'] == 2
    assert by_line[501]['item_id'] == 900
    assert by_line[502]['shipped_qty'] == pytest.approx(4)
    assert by_line[502]['line_count'] == 1


def test_summary_scopes_by_delivery_ids_and_skips_empty():
    conn = _db()
    _seed_summary(conn)
    ds = _MemDS(conn)

    only_first = summarize_by_delivery(ds, delivery_ids=[1])
    assert [(r['fulfillment_line_id'], r['shipped_qty'], r['line_count'])
            for r in only_first] == [(501, 3.0, 1)]

    assert summarize_by_delivery(ds, delivery_ids=[]) == []
    assert summarize_by_delivery(ds, delivery_ids=[999]) == []


def test_summary_is_read_only_module():
    """S7：只读聚合，不得读视图（shipment_lines）或提供写入口。"""
    tree = ast.parse(inspect.getsource(summary_module))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:] or [ast.Pass()]
    code = ast.unparse(tree).upper()
    assert 'SHIPMENT_LINES' not in code
    assert 'INSERT' not in code
    assert 'UPDATE' not in code
    assert 'DELETE' not in code


# ----------------------------------------------------------- A0 ⑧ 内部购销口径


def test_iso_match_counts_shipped_qty_for_arrived_delivery():
    """A0 ⑧：内部购销的发货量按实发量计，物理状态 arrived 必须计入。"""
    conn = _db()
    conn.execute(
        'UPDATE sales_orders SET source_purchase_order_id = 900, status = '
        "'confirmed' WHERE id = ?", [_ORDER_ID])
    conn.execute(
        'UPDATE sales_order_lines SET source_purchase_order_id = 900, '
        'source_purchase_order_line_id = 9001 WHERE id = ?', [_ORDER_LINE_ID])
    conn.execute(
        'INSERT INTO deliveries (id, tenant_id, delivery_no, doc_type, order_id, '
        "status, created_at, updated_at) VALUES (1, 1, 'DN-1', 'sales_delivery', "
        "?, 'arrived', '2026-12-05', '2026-12-05')", [_ORDER_ID])
    conn.execute(
        'INSERT INTO deliveries (id, tenant_id, delivery_no, doc_type, order_id, '
        "status, created_at, updated_at) VALUES (2, 1, 'DN-2', 'sales_delivery', "
        "?, 'shipped', '2026-12-05', '2026-12-05')", [_ORDER_ID])
    conn.execute(
        'INSERT INTO delivery_lines (id, tenant_id, delivery_id, line_no, '
        'schedule_id, order_line_id, item_id, uom_id, planned_qty, shipped_qty, '
        "status, created_at, updated_at) VALUES (1, 1, 1, 10, ?, ?, 900, 3, 10, 3, "
        "'shipped', '2026-12-05', '2026-12-05')",
        [_SCHEDULE_FULL, _ORDER_LINE_ID])
    conn.execute(
        'INSERT INTO delivery_lines (id, tenant_id, delivery_id, line_no, '
        'schedule_id, order_line_id, item_id, uom_id, planned_qty, shipped_qty, '
        "status, created_at, updated_at) VALUES (2, 1, 2, 10, ?, ?, 900, 3, 10, "
        "NULL, 'shipped', '2026-12-05', '2026-12-05')",
        [_SCHEDULE_FULL, _ORDER_LINE_ID])
    conn.commit()

    rows = InternalIsoMatchService(_MemDS(conn))._line_rows(900)

    assert len(rows) == 1
    assert rows[0]['shipped_qty'] == pytest.approx(13)
    assert rows[0]['received_qty'] == pytest.approx(0)