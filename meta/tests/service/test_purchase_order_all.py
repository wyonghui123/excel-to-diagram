# -*- coding: utf-8 -*-
"""采购订单全链路测试（守卫 / 到货计划 / 履约派生 / 对象模型 schema）

合并自:
  · test_purchase_order_guard.py（头/行/计划守卫不变量 R-PO-0 ~ R-PO-18、
    供应商发票占用 R-VI-54、分配与项目任务轴）
  · test_purchase_order_schedule.py（到货计划序号 / 父键 / 数量上限 / 状态机）
  · test_purchase_order_fulfillment_service.py（履约状态派生与幂等）
  · test_purchase_order_schema.py（YAML 字段 / 状态机 / 索引 / 关系漂移）

测试策略：守卫与履约用内存 SQLite 真 SQL；schema 用例只读真实 YAML。
"""

import os
import sqlite3
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.doc_flow_schema import (
    DOC_FLOW_CONSUMED_VIEW,
    _build_consumed_view_meta,
)
from meta.services.purchase_order_guard_service import (
    PurchaseOrderGuardError,
    PurchaseOrderGuardService,
)

_SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, scope_bo TEXT, level TEXT,
    status TEXT, document_category TEXT, line_category TEXT,
    default_type_id INTEGER, number_sequence_id INTEGER
);
CREATE TABLE party_relations (
    id INTEGER PRIMARY KEY, party1_id INTEGER, party2_id INTEGER,
    role TEXT, status TEXT, internal_mark TEXT
);
CREATE TABLE org_functions (
    id INTEGER PRIMARY KEY, org_id INTEGER, function_type TEXT
);
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY, parent_id INTEGER, status TEXT
);
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, status TEXT, document_type_id INTEGER,
    org_id INTEGER, purchase_org_id INTEGER, purchase_legal_entity_id INTEGER,
    supplier_party_id INTEGER, currency_id INTEGER,
    exchange_rate REAL, exchange_rate_type TEXT, exchange_rate_date TEXT,
    approval_status TEXT, net_amount REAL, tax_amount REAL, gross_amount REAL,
    project_id INTEGER
);
CREATE TABLE purchase_order_lines (
    id INTEGER PRIMARY KEY, order_id INTEGER, line_no TEXT, line_type_id INTEGER,
    item_id INTEGER, uom_id INTEGER, qty REAL, unit_price REAL, tax_code_id INTEGER,
    tax_rate_percent REAL, tax_recoverable INTEGER DEFAULT 1,
    parent_line_id INTEGER, pricing_mode TEXT, source_structure_id INTEGER,
    source_structure_line_id INTEGER, component_issue_required INTEGER DEFAULT 0,
    price_source TEXT, price_trace TEXT, status TEXT DEFAULT 'open',
    header_discount_amount REAL, header_surcharge_amount REAL,
    net_amount REAL, tax_amount REAL, gross_amount REAL
);
CREATE TABLE purchase_order_schedules (
    id INTEGER PRIMARY KEY, order_id INTEGER, line_id INTEGER, schedule_no INTEGER,
    schedule_kind TEXT, promised_date TEXT, promised_qty REAL, status TEXT
);
CREATE TABLE demand_allocations (
    id INTEGER PRIMARY KEY, demand_bo TEXT, demand_id INTEGER, demand_line_id INTEGER,
    target_bo TEXT, target_id INTEGER, target_line_id INTEGER,
    target_schedule_id INTEGER, qty REAL, status TEXT, reversed_at TEXT,
    project_id INTEGER, project_task_id INTEGER, charge_basis TEXT
);
CREATE TABLE item_structure_lines (
    id INTEGER PRIMARY KEY, structure_id INTEGER, item_id INTEGER,
    uom_id INTEGER, line_no TEXT
);
CREATE TABLE requisition_lines (
    id INTEGER PRIMARY KEY, qty REAL
);
INSERT INTO requisition_lines VALUES (2, 10);
INSERT INTO type_definitions VALUES
    (1, 'PO_STD', '标准采购订单', 'purchase_order', 'header', 'active', 'standard', NULL, 116, 3),
    (2, 'SO_STD', '标准销售订单', 'sales_order', 'header', 'active', 'standard', NULL, NULL, NULL),
    (111, 'PO_GOODS', '物料行', 'purchase_order', 'line', 'active', NULL, 'material', 116, NULL),
    (112, 'PO_TEXT', '文本行', 'purchase_order', 'line', 'active', NULL, 'text', 116, NULL),
    (113, 'PO_SUBCONTRACT', '委外行', 'purchase_order', 'line', 'active', NULL, 'subcontract', 116, NULL),
    (114, 'SO_GOODS', '销售物料行', 'sales_order', 'line', 'active', NULL, 'material', NULL, NULL);
INSERT INTO party_relations VALUES (1, 1, 10, 'vendor', 'active', '外部');
INSERT INTO org_functions VALUES
    (1, 1, 'purchasing'), (2, 1, 'legal_entity'),
    (3, 2, 'legal_entity'), (4, 2, 'purchasing');
INSERT INTO orgs VALUES
    (1, NULL, 'active'), (2, NULL, 'active'),
    (10, 1, 'active'), (20, 2, 'active');
"""


class _MemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    connection.executescript(_SCHEMA)
    yield connection
    connection.close()


@pytest.fixture
def ds(conn):
    return _MemDS(conn)


def _expect_rule(call, rule):
    with pytest.raises(PurchaseOrderGuardError) as caught:
        call()
    assert caught.value.rule == rule


def _run_declarative_guard(ds, object_id, action, params=None, old_data=None,
                           row_id=None):
    """按 YAML 声明执行声明式守卫（等价 bo_api 写路径）。"""
    from types import SimpleNamespace

    from meta.core.interceptors.declarative_guard_interceptor import (
        DeclarativeGuardInterceptor,
    )

    ctx = SimpleNamespace(
        meta_object=SimpleNamespace(id=object_id), action=action,
        params=dict(params or {}), old_data=dict(old_data or {}),
        data_source=ds, object_id=row_id)
    DeclarativeGuardInterceptor().before_action(ctx)


def _order(**overrides):
    row = {
        'id': 1, 'order_no': 'PO-202611-000001', 'status': 'draft',
        'document_type_id': 1, 'org_id': 1, 'purchase_org_id': 1,
        'supplier_party_id': 10,
        'currency_id': 1, 'exchange_rate': 1, 'exchange_rate_type': 'spot',
        'exchange_rate_date': None, 'approval_status': 'not_required',
        'net_amount': 0, 'tax_amount': 0, 'gross_amount': 0,
    }
    row.update(overrides)
    return row


def _insert_order(conn, **overrides):
    row = _order(**overrides)
    conn.execute(
        'INSERT INTO purchase_orders ({0}) VALUES ({1})'.format(
            ', '.join(row.keys()), ', '.join('?' * len(row))),
        list(row.values()))


# ---------------- 头 ----------------

def test_create_requires_order_no(ds):
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_order_write(
        _order(order_no=None), is_create=True), 'PO_ORDER_NO_MISSING')


def test_create_requires_document_type(ds):
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_order_write(
        _order(document_type_id=None), is_create=True), 'PO_DOCUMENT_TYPE_REQUIRED')


def test_create_rejects_header_type_other_scope(ds):
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_order_write(
        _order(document_type_id=2), is_create=True), 'PO_TYPE_SCOPE_MISMATCH')


def test_create_requires_supplier_org_currency(ds):
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_order_write(
        _order(supplier_party_id=None), is_create=True), 'PO_REQUIRED_MISSING')


def test_exchange_rate_needs_date_when_not_one(ds):
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_order_write(
        _order(exchange_rate=7.2), is_create=True),
        'PO_EXCHANGE_RATE_DATE_REQUIRED')


def test_order_no_is_immutable(conn, ds):
    guard = PurchaseOrderGuardService(ds)
    old = _order()
    _expect_rule(lambda: guard.validate_order_write(
        dict(old, order_no='PO-OTHER'), old_data=old), 'PO_ORDER_NO_IMMUTABLE')


# R-PO-2 / R-PO-7 的头字段冻结已收敛到 purchase_order.yaml 的声明式守卫，
# 等价断言见 test_declarative_guard.py（test_purchase_order_yaml_*）。


def test_invalid_status_transition(conn, ds):
    guard = PurchaseOrderGuardService(ds)
    old = _order()
    _expect_rule(lambda: guard.validate_order_write(
        dict(old, status='confirmed'), old_data=old),
        'PO_STATUS_TRANSITION_INVALID')


def test_confirm_blocked_when_approval_pending(conn, ds):
    """R-PO-12：approval_status=pending 时禁止 confirm。"""
    guard = PurchaseOrderGuardService(ds)
    old = _order(status='submitted', approval_status='pending')
    _expect_rule(lambda: guard.validate_order_write(
        dict(old, status='confirmed'), old_data=old), 'PO_APPROVAL_PENDING')


def test_submit_requires_vendor_relation(conn, ds):
    guard = PurchaseOrderGuardService(ds)
    old = _order(supplier_party_id=99)
    _expect_rule(lambda: guard.validate_order_write(
        dict(old, status='submitted'), old_data=old),
        'PO_SUPPLIER_VENDOR_RELATION_MISSING')


def test_submit_requires_purchasing_org(conn, ds):
    guard = PurchaseOrderGuardService(ds)
    old = _order(purchase_org_id=9)
    _expect_rule(lambda: guard.validate_order_write(
        dict(old, status='submitted'), old_data=old),
        'PO_PURCHASE_ORG_FUNCTION_MISSING')


def test_delete_only_draft(conn, ds):
    """R-PO-13：仅草稿态允许删除 —— 由 YAML 声明守卫执行（服务层不再重复）。"""
    from meta.core.exceptions import ValidationFailedError

    _insert_order(conn, status='submitted')
    with pytest.raises(ValidationFailedError) as caught:
        _run_declarative_guard(ds, 'purchase_order', 'crud_delete',
                               old_data={'status': 'submitted'}, row_id=1)
    assert caught.value.details[0]['rule'] == 'PO_DELETE_ONLY_DRAFT'


# ---------------- 采购法人快照（TBD-10） ----------------

def test_create_derives_purchase_legal_entity(ds):
    guard = PurchaseOrderGuardService(ds)
    data = _order(purchase_org_id=10)
    guard.validate_order_write(data, is_create=True)
    assert data['purchase_legal_entity_id'] == 1


def test_create_leaves_snapshot_empty_when_unresolved(ds):
    guard = PurchaseOrderGuardService(ds)
    data = _order(purchase_org_id=999)
    guard.validate_order_write(data, is_create=True)
    assert data['purchase_legal_entity_id'] is None


def test_update_recomputes_snapshot_when_purchase_org_changes(ds):
    guard = PurchaseOrderGuardService(ds)
    old = _order(purchase_org_id=1, purchase_legal_entity_id=1)
    data = dict(old, purchase_org_id=20)
    guard.validate_order_write(data, old_data=old)
    assert data['purchase_legal_entity_id'] == 2


def test_update_keeps_snapshot_when_purchase_org_unchanged(ds):
    guard = PurchaseOrderGuardService(ds)
    old = _order(purchase_org_id=20, purchase_legal_entity_id=2)
    data = dict(old, org_id=2)
    guard.validate_order_write(data, old_data=old)
    assert data['purchase_legal_entity_id'] == 2


# ---------------- 行 ----------------

def _line(**overrides):
    row = {
        'id': None, 'order_id': 1, 'line_no': '10', 'line_type_id': 111,
        'item_id': 100, 'uom_id': 1, 'qty': 2, 'unit_price': 10,
        'tax_code_id': 1, 'tax_rate_percent': 13, 'tax_recoverable': 1,
        'parent_line_id': None, 'pricing_mode': 'standalone',
        'source_structure_id': None, 'source_structure_line_id': None,
        'component_issue_required': 0, 'price_source': 'manual',
        'price_trace': None, 'status': 'open',
    }
    row.update(overrides)
    return row


def test_line_qty_must_be_positive(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(qty=0), is_create=True), 'PO_LINE_QTY_POSITIVE')


def test_material_line_requires_item_and_uom(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(item_id=None), is_create=True), 'PO_LINE_ITEM_REQUIRED')
    _expect_rule(lambda: guard.validate_line_write(
        _line(uom_id=None), is_create=True), 'PO_LINE_UOM_REQUIRED')


def test_non_material_line_requires_description(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(line_type_id=112, item_id=None, uom_id=None, description=None),
        is_create=True), 'PO_LINE_DESCRIPTION_REQUIRED')


def test_line_type_must_belong_to_purchase_order(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(line_type_id=114), is_create=True), 'PO_TYPE_SCOPE_MISMATCH')


def test_line_create_only_draft_order(conn, ds):
    """R-PO-6：新增行仅草稿父单 —— 由 YAML 声明守卫执行（服务层不再重复）。"""
    from meta.core.exceptions import ValidationFailedError

    _insert_order(conn, status='submitted')
    with pytest.raises(ValidationFailedError) as caught:
        _run_declarative_guard(ds, 'purchase_order_line', 'crud_create',
                               {'order_id': 1})
    assert caught.value.details[0]['rule'] == 'PO_LINE_ONLY_DRAFT'


def test_bundle_parent_constraints(conn, ds):
    _insert_order(conn)
    _insert_order(conn, id=2)
    conn.execute(
        "INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, "
        "item_id, uom_id, qty, pricing_mode, parent_line_id) "
        "VALUES (10, 2, '10', 111, 100, 1, 5, 'bundle_price', NULL)")
    conn.execute(
        "INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, "
        "item_id, uom_id, qty, pricing_mode, parent_line_id) "
        "VALUES (11, 1, '10', 111, 100, 1, 3, 'standalone', NULL)")
    conn.execute(
        "INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, "
        "item_id, uom_id, qty, pricing_mode, parent_line_id) "
        "VALUES (12, 1, '20', 111, 100, 1, 5, 'bundle_price', NULL)")
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(parent_line_id=99), is_create=True), 'PO_BUNDLE_PARENT_NOT_FOUND')
    _expect_rule(lambda: guard.validate_line_write(
        _line(parent_line_id=10), is_create=True), 'PO_BUNDLE_PARENT_OTHER_ORDER')
    _expect_rule(lambda: guard.validate_line_write(
        _line(parent_line_id=11), is_create=True), 'PO_BUNDLE_PARENT_MODE')
    _expect_rule(lambda: guard.validate_line_write(
        _line(parent_line_id=12, qty=6), is_create=True),
        'PO_BUNDLE_CHILD_QTY_EXCEEDED')
    # 父行不得再有父（只允许两级）
    conn.execute('UPDATE purchase_order_lines SET parent_line_id = 11 WHERE id = 12')
    _expect_rule(lambda: guard.validate_line_write(
        _line(parent_line_id=12), is_create=True), 'PO_BUNDLE_PARENT_NESTED')


def test_component_issue_only_subcontract(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(component_issue_required=1), is_create=True),
        'PO_COMPONENT_ISSUE_ONLY_SUBCONTRACT')
    guard.validate_line_write(
        _line(line_type_id=113, component_issue_required=1), is_create=True)


# ================================================================ R-VI-54
# 供应商发票占用（billing 池）后，采购侧关闭 / 取消 / 删行 / 删计划 / 降量全部受限。
# 消耗口径 = v_doc_flow_consumed_qty（active normal − active red）。

_DOC_FLOW_DDL = """
CREATE TABLE doc_flow_edges (
    id TEXT PRIMARY KEY, tenant_id INTEGER DEFAULT 1,
    rule_id TEXT, source_bo TEXT, source_id TEXT,
    source_item TEXT DEFAULT '', target_bo TEXT, target_id TEXT,
    target_item TEXT DEFAULT '', quantity REAL, amount REAL DEFAULT 0,
    quantity_sign TEXT DEFAULT 'normal', pool TEXT DEFAULT 'default',
    status TEXT DEFAULT 'active'
);
"""

_CONSUMED_VIEW_SQL = (
    'CREATE VIEW {0} AS {1}'.format(
        DOC_FLOW_CONSUMED_VIEW, _build_consumed_view_meta().view_definition))


@pytest.fixture
def billing_conn(conn):
    conn.executescript(_DOC_FLOW_DDL)
    conn.execute(_CONSUMED_VIEW_SQL)
    return conn


def _seed_billing_scene(conn, *, order_status='confirmed', line_id=7101,
                        schedule_id=7201, line_qty=100.0, promised_qty=10.0):
    _insert_order(conn, status=order_status)
    conn.execute(
        'INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, '
        'item_id, uom_id, qty, unit_price, tax_code_id, tax_rate_percent, '
        'tax_recoverable, header_discount_amount, header_surcharge_amount) '
        "VALUES (?, 1, '10', 111, 100, 1, ?, 10, 1, 13, 1, 0, 0)",
        [line_id, line_qty])
    conn.execute(
        'INSERT INTO purchase_order_schedules (id, order_id, line_id, schedule_no, '
        'schedule_kind, promised_date, promised_qty, status) '
        "VALUES (?, 1, ?, 1, 'delivery', '2026-12-01', ?, 'planned')",
        [schedule_id, line_id, promised_qty])


def _insert_consumption(conn, *, source_id=7201, qty=5.0, pool='billing',
                        sign='normal', status='active'):
    import uuid
    conn.execute(
        'INSERT INTO doc_flow_edges (id, rule_id, source_bo, source_id, '
        'target_bo, target_id, quantity, pool, quantity_sign, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [uuid.uuid4().hex, 'po_schedule_to_vendor_invoice_line',
         'purchase_order_schedule', str(source_id),
         'vendor_invoice_line', '9001', qty, pool, sign, status])


def _schedule_row(**overrides):
    row = {
        'id': 7201, 'order_id': 1, 'line_id': 7101, 'schedule_no': 1,
        'schedule_kind': 'delivery', 'promised_date': '2026-12-01',
        'promised_qty': 10.0, 'status': 'planned',
    }
    row.update(overrides)
    return row


def test_close_blocked_when_invoice_consumed(billing_conn):
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0)
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))
    old = _order(status='confirmed')

    _expect_rule(lambda: guard.validate_order_write(
        dict(old, status='closed'), old_data=old), 'PO_CONSUMED_BY_VENDOR_INVOICE')


def test_cancel_blocked_when_invoice_consumed(billing_conn):
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0)
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))
    old = _order(status='confirmed')

    _expect_rule(lambda: guard.validate_order_write(
        dict(old, status='cancelled'), old_data=old), 'PO_CONSUMED_BY_VENDOR_INVOICE')


def test_close_allowed_when_consumption_fully_reversed(billing_conn):
    """红字边抵消后净额归零 → 可关闭（净额口径，不是「有边就拦」）。"""
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0, sign='normal')
    _insert_consumption(billing_conn, qty=5.0, sign='red')
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))
    old = _order(status='confirmed')

    assert guard.validate_order_write(
        dict(old, status='closed'), old_data=old) is None


def test_close_ignores_other_pool(billing_conn):
    """ap_match 池消耗不构成 billing 占用 → 可关闭。"""
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0, pool='ap_match')
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))
    old = _order(status='confirmed')

    assert guard.validate_order_write(
        dict(old, status='closed'), old_data=old) is None


def test_line_delete_blocked_when_invoice_consumed(billing_conn):
    _seed_billing_scene(billing_conn, order_status='draft')
    _insert_consumption(billing_conn, qty=5.0)
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))

    _expect_rule(lambda: guard.validate_line_delete(7101),
                 'PO_CONSUMED_BY_VENDOR_INVOICE')


def test_schedule_delete_blocked_when_invoice_consumed(billing_conn):
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0)
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))

    _expect_rule(lambda: guard.validate_schedule_delete(7201),
                 'PO_CONSUMED_BY_VENDOR_INVOICE')


def test_schedule_qty_below_consumed_rejected(billing_conn):
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0)
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))
    old = _schedule_row()

    _expect_rule(lambda: guard.validate_schedule_write(
        dict(old, promised_qty=2.0), old_data=old, is_create=False),
        'PO_CONSUMED_BY_VENDOR_INVOICE')


def test_schedule_qty_not_below_consumed_allowed(billing_conn):
    _seed_billing_scene(billing_conn)
    _insert_consumption(billing_conn, qty=5.0)
    guard = PurchaseOrderGuardService(_MemDS(billing_conn))
    old = _schedule_row()

    assert guard.validate_schedule_write(
        dict(old, promised_qty=6.0), old_data=old, is_create=False) is None


def test_non_recoverable_tax_requires_tax_code(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(tax_recoverable=0, tax_code_id=None), is_create=True),
        'PO_TAX_CODE_REQUIRED')


def test_price_source_requires_trace(conn, ds):
    _insert_order(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(price_source='agreement', price_trace=None), is_create=True),
        'PO_PRICE_TRACE_REQUIRED')


def test_source_structure_must_match_item(conn, ds):
    _insert_order(conn)
    conn.execute(
        "INSERT INTO item_structure_lines (id, structure_id, item_id, uom_id, line_no) "
        "VALUES (1, 5, 999, 1, '10')")
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_line_write(
        _line(source_structure_line_id=1), is_create=True),
        'PO_SOURCE_STRUCTURE_ITEM_MISMATCH')


def test_line_delete_only_draft_and_no_active_allocation(conn, ds):
    from meta.core.exceptions import ValidationFailedError

    _insert_order(conn, status='submitted')
    conn.execute(
        "INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id) "
        "VALUES (20, 1, '10', 111)")
    # R-PO-6「仅草稿父单可删行」由 YAML 声明守卫执行
    with pytest.raises(ValidationFailedError) as caught:
        _run_declarative_guard(ds, 'purchase_order_line', 'crud_delete',
                               old_data={'order_id': 1}, row_id=20)
    assert caught.value.details[0]['rule'] == 'PO_LINE_DELETE_ONLY_DRAFT'

    guard = PurchaseOrderGuardService(ds)
    conn.execute("UPDATE purchase_orders SET status='draft' WHERE id=1")
    conn.execute(
        "INSERT INTO demand_allocations (id, demand_bo, demand_id, demand_line_id, "
        "target_bo, target_id, target_line_id, qty, status) "
        "VALUES (1, 'requisition', 1, 2, 'purchase_order', 1, 20, 1, 'active')")
    _expect_rule(lambda: guard.validate_line_delete(20),
                 'PO_LINE_HAS_ACTIVE_ALLOCATION')


def test_cancelled_line_reverses_allocations(conn, ds):
    conn.execute(
        "INSERT INTO demand_allocations (id, demand_bo, demand_id, demand_line_id, "
        "target_bo, target_id, target_line_id, qty, status) "
        "VALUES (2, 'requisition', 1, 2, 'purchase_order', 1, 20, 1, 'active')")
    guard = PurchaseOrderGuardService(ds)
    count = guard.cascade_cancel_line(20)
    assert count == 1
    row = ds.query('SELECT status, reversed_at FROM demand_allocations WHERE id=2')[0]
    assert row['status'] == 'reversed'
    assert row['reversed_at']


# ---------------- 分配 / 项目任务轴（G15 G6） ----------------

def test_allocation_project_must_match_order(conn, ds):
    _insert_order(conn)
    conn.execute('UPDATE purchase_orders SET project_id = 7 WHERE id = 1')
    conn.execute(
        "INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, qty) "
        "VALUES (20, 1, '10', 111, 5)")
    guard = PurchaseOrderGuardService(ds)
    data = {
        'demand_bo': 'requisition', 'demand_id': 1, 'demand_line_id': 2,
        'target_bo': 'purchase_order', 'target_id': 1, 'target_line_id': 20,
        'qty': 1, 'project_id': 8, 'charge_basis': 'project',
    }
    _expect_rule(lambda: guard.validate_allocation_write(dict(data), is_create=True),
                 'PO_ALLOCATION_PROJECT_MISMATCH')
    data['project_id'] = 7
    guard.validate_allocation_write(dict(data), is_create=True)


def test_allocation_project_allowed_when_order_has_none(conn, ds):
    _insert_order(conn)
    conn.execute(
        "INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, qty) "
        "VALUES (20, 1, '10', 111, 5)")
    guard = PurchaseOrderGuardService(ds)
    assert guard.validate_allocation_write({
        'demand_bo': 'requisition', 'demand_id': 1, 'demand_line_id': 2,
        'target_bo': 'purchase_order', 'target_id': 1, 'target_line_id': 20,
        'qty': 1, 'project_id': 7, 'charge_basis': 'project',
    }, is_create=True) is None


# ================================================================ 到货计划
# 来源 test_purchase_order_schedule.py（M3 / spec §10 / §14.1 R-SCH-0 ~ R-SCH-4）

def _insert_line(conn, line_id=10, order_id=1, qty=10.0):
    conn.execute(
        'INSERT INTO purchase_order_lines (id, order_id, line_no, line_type_id, '
        'item_id, uom_id, qty, pricing_mode) '
        "VALUES (?, ?, '10', 111, 100, 1, ?, 'standalone')",
        [line_id, order_id, qty])


def _schedule(**overrides):
    row = {
        'id': None, 'order_id': 1, 'line_id': 10, 'schedule_no': None,
        'schedule_kind': 'delivery', 'promised_date': '2026-11-10',
        'promised_qty': 2.0, 'status': 'planned',
    }
    row.update(overrides)
    return row


def _insert_schedule(conn, schedule_id, line_id=10, order_id=1, schedule_no=1,
                     promised_qty=2.0, status='planned'):
    conn.execute(
        'INSERT INTO purchase_order_schedules (id, order_id, line_id, schedule_no, '
        'schedule_kind, promised_date, promised_qty, status) '
        "VALUES (?, ?, ?, ?, 'delivery', '2026-11-10', ?, ?)",
        [schedule_id, order_id, line_id, schedule_no, promised_qty, status])


# ---------------- 序号 ----------------

def test_schedule_no_auto_increment(conn, ds):
    _insert_line(conn)
    guard = PurchaseOrderGuardService(ds)
    data = _schedule()
    guard.validate_schedule_write(data, is_create=True)
    assert data['schedule_no'] == 1

    _insert_schedule(conn, schedule_id=1, schedule_no=1)
    second = _schedule()
    guard.validate_schedule_write(second, is_create=True)
    assert second['schedule_no'] == 2


def test_schedule_no_duplicated(conn, ds):
    _insert_line(conn)
    _insert_schedule(conn, schedule_id=1, schedule_no=1)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(schedule_no=1), is_create=True), 'PO_SCHEDULE_NO_DUPLICATED')


def test_schedule_no_must_be_integer(conn, ds):
    _insert_line(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(schedule_no='abc'), is_create=True), 'PO_SCHEDULE_NO_INVALID')


# ---------------- 父键 / 必填 ----------------

def test_schedule_order_must_match_line(conn, ds):
    _insert_line(conn, line_id=10, order_id=2)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(order_id=1), is_create=True), 'PO_SCHEDULE_ORDER_MISMATCH')


def test_schedule_requires_parent_line(conn, ds):
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(line_id=None), is_create=True), 'PO_SCHEDULE_PARENT_REQUIRED')


def test_schedule_requires_promised_date(conn, ds):
    _insert_line(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(promised_date=None), is_create=True),
        'PO_SCHEDULE_DATE_REQUIRED')


def test_schedule_requires_positive_qty(conn, ds):
    _insert_line(conn)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(promised_qty=0), is_create=True), 'PO_SCHEDULE_QTY_POSITIVE')


# ---------------- 数量上限 ----------------

def test_schedule_total_must_not_exceed_line_qty(conn, ds):
    _insert_line(conn, qty=10)
    _insert_schedule(conn, schedule_id=1, schedule_no=1, promised_qty=6)
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        _schedule(schedule_no=2, promised_qty=5), is_create=True),
        'PO_SCHEDULE_QTY_EXCEEDED')


def test_schedule_update_excludes_self_from_cap(conn, ds):
    _insert_line(conn, qty=10)
    _insert_schedule(conn, schedule_id=1, schedule_no=1, promised_qty=6)
    guard = PurchaseOrderGuardService(ds)
    old = _schedule(id=1, schedule_no=1, promised_qty=6)
    assert guard.validate_schedule_write(
        dict(old, promised_qty=10), old_data=old, is_create=False) is None


# ---------------- 状态 ----------------

def test_schedule_status_transition(conn, ds):
    _insert_line(conn)
    old = _schedule(id=1, status='planned')
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_write(
        dict(old, status='completed'), old_data=old, is_create=False),
        'PO_SCHEDULE_STATUS_TRANSITION_INVALID')


def test_schedule_planned_can_be_cancelled(conn, ds):
    _insert_line(conn)
    old = _schedule(id=1, status='planned')
    guard = PurchaseOrderGuardService(ds)
    assert guard.validate_schedule_write(
        dict(old, status='cancelled'), old_data=old, is_create=False) is None


def test_schedule_delete_only_planned(conn, ds):
    _insert_line(conn)
    _insert_schedule(conn, schedule_id=1, status='confirmed')
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_delete(1),
                 'PO_SCHEDULE_DELETE_NOT_PLANNED')


def test_schedule_delete_blocked_by_active_allocation(conn, ds):
    _insert_line(conn)
    _insert_schedule(conn, schedule_id=1, status='planned')
    conn.execute(
        "INSERT INTO demand_allocations (id, demand_bo, demand_id, demand_line_id, "
        "target_bo, target_id, target_line_id, target_schedule_id, qty, status) "
        "VALUES (1, 'requisition', 1, 2, 'purchase_order', 1, 10, 1, 1, 'active')")
    guard = PurchaseOrderGuardService(ds)
    _expect_rule(lambda: guard.validate_schedule_delete(1),
                 'PO_SCHEDULE_HAS_ACTIVE_ALLOCATION')


def test_scheduled_cancel_reverses_allocations(conn, ds):
    """R-PO-10：计划行作废 → 其 active 分配置 reversed 并写 reversed_at。"""
    _insert_line(conn)
    _insert_schedule(conn, schedule_id=1, schedule_no=1, status='planned')
    conn.execute(
        "INSERT INTO demand_allocations (id, demand_bo, demand_id, demand_line_id, "
        "target_bo, target_id, target_line_id, target_schedule_id, qty, status) "
        "VALUES (1, 'requisition', 1, 2, 'purchase_order', 1, 10, 1, 1, 'active')")
    guard = PurchaseOrderGuardService(ds)
    old = _schedule(id=1, schedule_no=1, status='planned')
    guard.validate_schedule_write(
        dict(old, status='cancelled'), old_data=old, is_create=False)

    row = ds.query('SELECT status, reversed_at FROM demand_allocations WHERE id = 1')[0]
    assert row['status'] == 'reversed'
    assert row['reversed_at']


# ================================================================ 履约派生
# 来源 test_purchase_order_fulfillment_service.py
#   依据: spec-receipt-object-model-2026-11-01.md §6 步 4 / §8.1
#         spec-purchase-order-object-model-2026-11-01.md §3 / §4 / §10.4

from meta.services.purchase_order_fulfillment_service import (
    FULFILL_CLOSED,
    FULFILL_DONE,
    FULFILL_OPEN,
    FULFILL_PARTIAL,
    PurchaseOrderFulfillmentService,
)
from meta.tests.shared.schema_subset import create_tables

# 被测表结构取自 generated_schema.sql（P1-4 试点），不再手写 DDL。
_SNAPSHOT_TABLES = [
    'type_definitions',
    'purchase_orders',
    'purchase_order_lines',
    'purchase_order_schedules',
]


class _DS:
    """最小数据源：query 返回 dict 行，execute 提交。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, params or [])
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        self.conn.execute(sql, params or [])
        self.conn.commit()


@pytest.fixture()
def db():
    conn = sqlite3.connect(':memory:')
    create_tables(conn, _SNAPSHOT_TABLES)
    conn.executemany(
        'INSERT INTO type_definitions (id, code, name, scope_bo, level, '
        'delivery_relevant) VALUES (?, ?, ?, ?, ?, ?)',
        [(1, 'PO_GOODS', '标准物料', 'purchase_order', 'line', 1),
         (2, 'PO_TEXT', '文本行', 'purchase_order', 'line', 0)])
    conn.commit()
    ds = _DS(conn)
    yield ds
    conn.close()


def _insert_fulfill_order(ds, status='confirmed', fulfillment=None):
    ds.execute(
        'INSERT INTO purchase_orders (id, order_no, order_date, status, '
        'supplier_party_id, org_id, purchase_org_id, currency_id, '
        'fulfillment_status) VALUES (1, ?, ?, ?, 9, 3, 2, 1, ?)',
        ['PO-001', '2026-01-01', status, fulfillment])


def _insert_fulfill_line(ds, line_id=11, qty=10, status='open', type_id=1,
                         fulfillment=None):
    ds.execute(
        'INSERT INTO purchase_order_lines '
        '(id, order_id, line_no, line_type_id, qty, status, fulfillment_status) '
        'VALUES (?, 1, ?, ?, ?, ?, ?)',
        [line_id, str(line_id), type_id, qty, status, fulfillment])


def _insert_fulfill_schedule(ds, schedule_id, line_id, promised, received, status):
    ds.execute(
        'INSERT INTO purchase_order_schedules '
        '(id, order_id, line_id, schedule_no, schedule_kind, promised_date, '
        'promised_qty, received_qty, status) '
        'VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?)',
        [schedule_id, line_id, schedule_id, 'delivery', '2026-02-01',
         promised, received, status])


def test_line_partial_when_received_below_qty(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db)
    _insert_fulfill_schedule(db, 1, 11, 10, 4, 'confirmed')
    status = PurchaseOrderFulfillmentService(db).recompute_line(11)
    assert status == FULFILL_PARTIAL


def test_line_received_when_received_reaches_qty(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db)
    _insert_fulfill_schedule(db, 1, 11, 10, 10, 'confirmed')
    status = PurchaseOrderFulfillmentService(db).recompute_line(11)
    assert status == FULFILL_DONE


def test_line_received_on_short_close(db):
    """短收结案：计划行 completed 且无 pending，行按实结案为 received。"""
    _insert_fulfill_order(db)
    _insert_fulfill_line(db, qty=10)
    _insert_fulfill_schedule(db, 1, 11, 10, 7, 'completed')
    status = PurchaseOrderFulfillmentService(db).recompute_line(11)
    assert status == FULFILL_DONE


def test_line_closed_for_non_delivery_relevant_without_schedules(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db, type_id=2)
    status = PurchaseOrderFulfillmentService(db).recompute_line(11)
    assert status == FULFILL_CLOSED


def test_line_open_for_delivery_relevant_without_schedules(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db)
    status = PurchaseOrderFulfillmentService(db).recompute_line(11)
    assert status == FULFILL_OPEN


def test_cancelled_line_closed(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db, status='cancelled')
    _insert_fulfill_schedule(db, 1, 11, 10, 3, 'cancelled')
    status = PurchaseOrderFulfillmentService(db).recompute_line(11)
    assert status == FULFILL_CLOSED


def test_order_partial_then_received(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db, line_id=11, qty=10)
    _insert_fulfill_line(db, line_id=12, qty=5)
    _insert_fulfill_schedule(db, 1, 11, 10, 10, 'confirmed')
    _insert_fulfill_schedule(db, 2, 12, 5, 2, 'confirmed')
    svc = PurchaseOrderFulfillmentService(db)
    assert svc.recompute_order(1) == FULFILL_PARTIAL

    db.execute('UPDATE purchase_order_schedules SET received_qty = 5, status = ? '
               'WHERE id = 2', ['completed'])
    assert svc.recompute_order(1) == FULFILL_DONE


def test_order_closed_when_header_closed(db):
    _insert_fulfill_order(db, status='closed')
    _insert_fulfill_line(db, qty=10)
    _insert_fulfill_schedule(db, 1, 11, 10, 10, 'completed')
    assert PurchaseOrderFulfillmentService(db).recompute_order(1) == FULFILL_CLOSED


def test_recompute_all_idempotent(db):
    _insert_fulfill_order(db)
    _insert_fulfill_line(db, qty=10)
    _insert_fulfill_schedule(db, 1, 11, 10, 3, 'confirmed')
    svc = PurchaseOrderFulfillmentService(db)
    first = svc.recompute_all()
    second = svc.recompute_all()
    assert first['lines_written'] == 1
    assert first['orders_written'] == 1
    assert second['lines_written'] == 0
    assert second['orders_written'] == 0


# ================================================================ 对象模型 schema
# 来源 test_purchase_order_schema.py（M3 / spec §14 步骤 14）
#   依据 spec-purchase-order-object-model-2026-11-01.md §3 / §4 / §5 / §9 / §10 / §15
#   口径：只读真实 YAML，字段 / 状态机 / 索引 / 关系漂移立即失败。

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'


def _load(name):
    return yaml.safe_load((_SCHEMA_DIR / name).read_text(encoding='utf-8'))


def _fields(schema):
    return {f['id']: f for f in schema['fields']}


def _rules(schema):
    return {r['id']: r for r in schema['rules']}


def test_schema_files_exist():
    for name in ('purchase_order.yaml', 'purchase_order_line.yaml',
                 'purchase_order_schedule.yaml', 'demand_allocation.yaml'):
        assert (_SCHEMA_DIR / name).exists(), name


def test_header_uses_document_type_aspect():
    schema = _load('purchase_order.yaml')
    fields = _fields(schema)
    assert 'document_type_aspect' in schema['aspects']
    assert 'document_type_id' not in fields  # 切面注入，单据 YAML 不重复声明
    assert schema['table_name'] == 'purchase_orders'


def test_header_business_key_and_required_fields():
    fields = _fields(_load('purchase_order.yaml'))
    order_no = fields['order_no']
    assert order_no['required'] is True and order_no['unique'] is True
    assert order_no['semantics'].get('immutable') is True
    for name in ('order_date', 'supplier_party_id', 'org_id',
                 'purchase_org_id', 'currency_id'):
        assert fields[name]['required'] is True, name


def test_header_status_enum():
    fields = _fields(_load('purchase_order.yaml'))
    status = {v['value']: v for v in fields['status']['enum_values']}
    assert set(status) == {'draft', 'submitted', 'confirmed', 'closed', 'cancelled'}
    assert status['draft'].get('is_initial') is True


def test_approval_status_is_orthogonal_cache():
    fields = _fields(_load('purchase_order.yaml'))
    approval = {v['value']: v for v in fields['approval_status']['enum_values']}
    assert set(approval) == {'not_required', 'pending', 'approved', 'rejected',
                             'withdrawn'}
    assert approval['not_required'].get('is_initial') is True
    assert fields['approval_status'].get('ui', {}).get('readonly') is True


def test_header_state_machine_rules():
    schema = _load('purchase_order.yaml')
    rules = _rules(schema)
    assert rules['submit_purchase_order']['from_states'] == ['draft']
    assert rules['submit_purchase_order']['to_state'] == 'submitted'
    assert rules['reject_purchase_order']['from_states'] == ['submitted']
    assert rules['reject_purchase_order']['to_state'] == 'draft'
    # [D-SU-18] 撤回不声明状态边：撤回是审批轴动作，状态回退由服务层承担
    assert 'withdraw_purchase_order' not in rules
    assert rules['confirm_purchase_order']['to_state'] == 'confirmed'
    assert rules['close_purchase_order']['from_states'] == ['confirmed']
    assert set(rules['cancel_purchase_order']['from_states']) == {'draft', 'confirmed'}
    for rule in rules.values():
        if rule['type'] == 'state_transition':
            assert rule.get('triggers') == ['before_update']


def test_header_indexes_and_relations():
    schema = _load('purchase_order.yaml')
    index_names = {i['name'] for i in schema['indexes']}
    assert 'uidx_purchase_order_no' in index_names
    assert 'idx_purchase_order_purchase_org_date' in index_names
    relations = {r['id']: r for r in schema['relations']}
    assert relations['purchase_order_to_supplier']['target'] == 'party'
    assert relations['purchase_order_to_purchase_org']['target'] == 'org'


def test_header_ui_config_has_child_sections():
    ui = _load('purchase_order.yaml')['ui_view_config']
    assert ui['list']['columns']
    assert ui['form']['sections']
    children = {c['child_object'] for c in ui['child_sections']}
    assert children == {'purchase_order_line', 'purchase_order_schedule'}


def test_line_fields_and_pricing_mode():
    fields = _fields(_load('purchase_order_line.yaml'))
    for name in ('order_id', 'line_no', 'line_type_id', 'qty', 'pricing_mode'):
        assert fields[name]['required'] is True, name
    modes = {v['value'] for v in fields['pricing_mode']['enum_values']}
    assert 'standalone' in modes and 'bundle_price' in modes
    sources = {v['value'] for v in fields['price_source']['enum_values']}
    assert sources == {'manual', 'agreement', 'quotation', 'rate_table',
                       'last_po', 'standard_cost'}


def test_line_has_no_single_demand_reference():
    """E5：需求 / 项目任务只落在分配行，PO 行不做单值引用。"""
    fields = _fields(_load('purchase_order_line.yaml'))
    assert 'requisition_line_id' not in fields
    assert 'project_task_id' not in fields
    assert 'parent_line_id' in fields
    assert 'source_structure_line_id' in fields


def test_schedule_fields_and_index():
    schema = _load('purchase_order_schedule.yaml')
    fields = _fields(schema)
    for name in ('order_id', 'line_id', 'schedule_no', 'promised_date',
                 'promised_qty', 'status', 'received_qty'):
        assert name in fields, name
    assert fields['received_qty'].get('ui', {}).get('editable') is False
    assert {'line_id', 'schedule_kind', 'schedule_no'} <= set(
        schema['indexes'][0]['fields'])
    assert schema['indexes'][0]['unique'] is True


def test_allocation_target_bo_domain():
    fields = _fields(_load('demand_allocation.yaml'))
    targets = {v['value'] for v in fields['target_bo']['enum_values']}
    assert {'purchase_order', 'transfer_order', 'work_order'} <= targets
    assert fields['project_task_id']['nullable'] is True
    indexes = _load('demand_allocation.yaml')['indexes']
    unique_names = {i['name'] for i in indexes if i.get('unique')}
    assert 'uidx_demand_alloc_target' in unique_names
    assert 'uidx_demand_alloc_target_schedule' in unique_names
