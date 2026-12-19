# -*- coding: utf-8 -*-
"""P1 守卫：供应商寄售 S9（拦截器）+ S11（出货分支）验收。

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §7 守卫表 / §9 接线点

覆盖:
  · 寄售 PO 缺供应商 → CONSIGN_OWNER_NOT_VENDOR
  · 寄售 PO 行物料未开白名单 → CONSIGN_ITEM_NOT_ENABLED
  · 消耗头供应商与来源 PO 不一致 → CONSIGN_OWNER_MISMATCH
  · consignment_based 发票行锚定收货行 → CONSIGN_ANCHOR_INVALID
  · 寄售段销售出库 → CONSIGN_SEGMENT_FORBIDDEN

夹具：内存 SQLite 精简库（inventory_test_doubles + v323 寄售表），
所有 DB 读取守卫均 fail-open，因此只需目标守卫相关的表。
"""

import os
import types

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.services.consignment_guard_interceptor import (
    ConsignmentGuardInterceptor,
)
from meta.migrations.v323__consignment_core import INDEX_DDL, TABLE_DDL
from meta.services.inventory_guard_service import (
    CONSIGN_SEGMENT_FORBIDDEN,
    InventoryGuardService,
)
from meta.services.shipment_service import ShipmentError, ShipmentService
from meta.tests.inventory_test_doubles import (
    ITEM_ID,
    LOCATION_ID,
    ORG_ID,
    UOM_ID,
    MemDS,
    build_db,
    seed,
)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

SUPPLIER_ID = 88
OTHER_SUPPLIER_ID = 99

_INTERCEPTOR = ConsignmentGuardInterceptor()

_EXTRA_SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY, code TEXT, scope_bo TEXT, level TEXT,
    document_category TEXT, number_sequence_id INTEGER
);
CREATE TABLE party_relations (
    id INTEGER PRIMARY KEY, party1_id INTEGER, party2_id INTEGER,
    role TEXT, status TEXT
);
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, document_type_id INTEGER,
    supplier_party_id INTEGER, org_id INTEGER
);
CREATE TABLE purchase_order_lines (
    id INTEGER PRIMARY KEY, order_id INTEGER, item_id INTEGER,
    uom_id INTEGER, qty REAL
);
CREATE TABLE vendor_invoices (
    id INTEGER PRIMARY KEY, match_mode TEXT
);
CREATE TABLE vendor_invoice_lines (
    id INTEGER PRIMARY KEY, invoice_id INTEGER, line_no INTEGER,
    receipt_line_id INTEGER, return_line_id INTEGER, schedule_id INTEGER,
    shipment_line_id INTEGER, consignment_settlement_line_id INTEGER
);
"""


def _columns(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def _env():
    conn = seed(build_db())
    for _table, ddl in TABLE_DDL:
        conn.execute(ddl)
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    conn.executescript(_EXTRA_SCHEMA)
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, "
        "document_category) VALUES (1, 'PO_CONSIGN', 'purchase_order', "
        "'header', 'consignment')")
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, "
        "document_category) VALUES (2, 'PO_STD', 'purchase_order', "
        "'header', 'standard')")
    conn.execute(
        "INSERT INTO party_relations (id, party1_id, party2_id, role, status) "
        "VALUES (1, 1, ?, 'vendor', 'active')", [SUPPLIER_ID])
    conn.execute(
        'INSERT INTO purchase_orders (id, document_type_id, supplier_party_id, '
        'org_id) VALUES (1, 1, ?, ?)', [SUPPLIER_ID, ORG_ID])
    if 'consignment_enabled' not in _columns(conn, 'items'):
        conn.execute('ALTER TABLE items ADD COLUMN consignment_enabled INTEGER')
    conn.commit()
    return conn


def _ctx(ds, object_id, action, params, old_data=None):
    return types.SimpleNamespace(
        meta_object=types.SimpleNamespace(id=object_id),
        action=action,
        params=params,
        old_data=old_data or {},
        extra={},
        data_source=ds,
        result=None,
    )


def _rule(error):
    assert isinstance(error.value, ValidationFailedError)
    return error.value.details[0]['rule']


# ---------------------------------------------------------------- S9 守卫

def test_consignment_po_without_supplier_rejected():
    conn = _env()
    ds = MemDS(conn)

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'purchase_order', 'crud_create', {'document_type_id': 1}))

    assert _rule(error) == 'CONSIGN_OWNER_NOT_VENDOR'
    assert error.value.details[0]['field_name'] == 'supplier_party_id'


def test_consignment_po_line_item_not_enabled_rejected():
    conn = _env()
    ds = MemDS(conn)
    conn.execute('UPDATE items SET consignment_enabled = 0 WHERE id = ?',
                 [ITEM_ID])
    conn.commit()

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'purchase_order_line', 'crud_create',
            {'order_id': 1, 'item_id': ITEM_ID}))

    assert _rule(error) == 'CONSIGN_ITEM_NOT_ENABLED'
    assert error.value.details[0]['field_name'] == 'item_id'


def test_consumption_supplier_mismatch_rejected():
    conn = _env()
    ds = MemDS(conn)

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'consignment_consumption', 'crud_create',
            {'supplier_party_id': OTHER_SUPPLIER_ID,
             'source_doc_type': 'purchase_order', 'source_doc_id': 1}))

    assert _rule(error) == 'CONSIGN_OWNER_MISMATCH'
    assert error.value.details[0]['field_name'] == 'supplier_party_id'


def test_consignment_invoice_line_anchor_receipt_rejected():
    conn = _env()
    ds = MemDS(conn)
    conn.execute(
        "INSERT INTO vendor_invoices (id, match_mode) "
        "VALUES (1, 'consignment_based')")
    conn.commit()

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'vendor_invoice_line', 'crud_create',
            {'invoice_id': 1, 'receipt_line_id': 5,
             'consignment_settlement_line_id': 9}))

    assert _rule(error) == 'CONSIGN_ANCHOR_INVALID'
    assert error.value.details[0]['field_name'] == 'receipt_line_id'


def test_consignment_invoice_line_requires_settlement_anchor():
    conn = _env()
    ds = MemDS(conn)
    conn.execute(
        "INSERT INTO vendor_invoices (id, match_mode) "
        "VALUES (1, 'consignment_based')")
    conn.commit()

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'vendor_invoice_line', 'crud_create', {'invoice_id': 1}))

    assert _rule(error) == 'CONSIGN_ANCHOR_INVALID'
    assert error.value.details[0]['field_name'] == \
        'consignment_settlement_line_id'


def test_consignment_invoice_line_settlement_anchor_only_passes():
    """寄售模式只锚结算行 → 通过（规则由 YAML anchor_policy 声明）。"""
    conn = _env()
    ds = MemDS(conn)
    conn.execute(
        "INSERT INTO vendor_invoices (id, match_mode) "
        "VALUES (1, 'consignment_based')")
    conn.commit()

    assert _INTERCEPTOR.before_action(_ctx(
        ds, 'vendor_invoice_line', 'crud_create',
        {'invoice_id': 1, 'consignment_settlement_line_id': 9})) is None


def test_consignment_invoice_line_two_lines_one_rejected():
    """同一发票两条行：正例通过，反例（多锚一个计划行）拒绝。"""
    conn = _env()
    ds = MemDS(conn)
    conn.execute(
        "INSERT INTO vendor_invoices (id, match_mode) "
        "VALUES (1, 'consignment_based')")
    conn.commit()

    _INTERCEPTOR.before_action(_ctx(
        ds, 'vendor_invoice_line', 'crud_create',
        {'invoice_id': 1, 'line_no': 1, 'consignment_settlement_line_id': 9}))

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'vendor_invoice_line', 'crud_create',
            {'invoice_id': 1, 'line_no': 2,
             'consignment_settlement_line_id': 10, 'schedule_id': 3}))

    assert _rule(error) == 'CONSIGN_ANCHOR_INVALID'
    assert error.value.details[0]['field_name'] == 'schedule_id'


def test_non_consignment_invoice_line_settlement_anchor_rejected():
    """非寄售模式禁止锚定寄售结算行；其他锚点不受影响。"""
    conn = _env()
    ds = MemDS(conn)
    conn.execute(
        "INSERT INTO vendor_invoices (id, match_mode) "
        "VALUES (1, 'po_based')")
    conn.commit()

    _INTERCEPTOR.before_action(_ctx(
        ds, 'vendor_invoice_line', 'crud_create',
        {'invoice_id': 1, 'schedule_id': 3}))

    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            ds, 'vendor_invoice_line', 'crud_create',
            {'invoice_id': 1, 'consignment_settlement_line_id': 9}))

    assert _rule(error) == 'CONSIGN_ANCHOR_INVALID'
    assert error.value.details[0]['field_name'] == \
        'consignment_settlement_line_id'


def test_consignment_anchor_policy_declared_in_invoice_line_yaml():
    """单一真源：锚点策略必须由 YAML anchor_policy 声明，而非拦截器硬编码。"""
    import os

    from meta.core.models import RuleType
    from meta.core.yaml_loader import (
        get_meta_object, get_yaml_schema_dir, load_yaml_file,
    )

    meta = get_meta_object('vendor_invoice_line')
    if meta is None:
        meta = load_yaml_file(os.path.join(
            get_yaml_schema_dir(), 'vendor_invoice_line.yaml'))
    rules = {rule.id: rule for rule in (meta.rules or [])}
    rule = rules['consignment_line_anchor']

    assert rule.rule_type == RuleType.ANCHOR_POLICY
    assert rule.required_field == 'consignment_settlement_line_id'
    assert rule.required_when == \
        "header.match_mode == 'consignment_based'"
    assert rule.forbidden_fields == [
        'receipt_line_id', 'return_line_id', 'schedule_id',
        'shipment_line_id']
    assert rule.error_code == 'CONSIGN_ANCHOR_INVALID'


# ---------------------------------------------------------------- S11 出货

def _shipment_env():
    conn = seed(build_db())
    conn.execute(
        'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, order_no TEXT, '
        'org_id INTEGER, order_date TEXT, status TEXT, '
        'ship_to_party_id INTEGER, ship_to_address_text TEXT)')
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, org_id, status) "
        "VALUES (10, 'SO1', ?, 'open')", [ORG_ID])
    conn.commit()
    return conn


class _FakeSegmentService:
    """模拟段解析返回供应商寄售段（真实解析已不再从发货头取 owner）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def item_flags(self, item_id):
        return {'consignment_enabled': 1, 'so_segment_enabled': 0}

    def resolve_segment(self, ctx):
        return {
            'stock_segment_type': 'supplier_consignment',
            'project_id': 0,
            'project_task_id': 0,
            'sales_order_line_id': 0,
            'owner_party_id': SUPPLIER_ID,
        }


def test_shipment_consignment_segment_forbidden(monkeypatch):
    import meta.services.stock_segment_service as segment_module

    conn = _shipment_env()
    service = ShipmentService(MemDS(conn))
    monkeypatch.setattr(segment_module, 'StockSegmentService',
                        _FakeSegmentService)
    monkeypatch.setattr(InventoryGuardService, 'posting_enabled',
                        lambda self: True)

    header = {
        'id': 1,
        'delivery_no': 'DN-1',
        'order_id': 10,
        'ship_from_location_id': LOCATION_ID,
    }
    lines = [{'id': 1, 'item_id': ITEM_ID, 'uom_id': UOM_ID, 'qty': 5}]

    with pytest.raises(ShipmentError) as error:
        service._post_issue_inventory(header, lines, '2026-11-20 10:00:00')

    assert error.value.rule == CONSIGN_SEGMENT_FORBIDDEN
