# ALLOW_RAW_SQL: O3 售后测试需自建最小扩展表并直读落库结果验证幂等/库存/任务副作用
# -*- coding: utf-8 -*-
"""全渠道 O3 通退通换：售后策略预判 / 审核执行 / 验货回补 / 退款 / 平台协同。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meta.core import event_outbox as _event_outbox
from meta.migrations import v575__retail_returns as v575
from meta.migrations import v576__retail_return_inventory_align as v576
from meta.migrations import v591__omni_after_sale_seed as v591
from meta.services import omni_after_sale_service as _after_sale_mod
from meta.services.omni_after_sale_service import OmniAfterSaleService
from meta.services.omni_common import OmniError, dumps_json
from meta.tests.inventory_test_doubles import ITEM_ID, LOCATION_ID, ORG_ID, UOM_ID
from meta.tests.omni.omni_fixtures import add_rule, build_omni_conn

MOMENT = '2026-12-16 10:00:00'
_ACTIVE_DS = None
_DOC_SEQ = {'n': 0}

EXTRA2_DDL = """
CREATE TABLE IF NOT EXISTS case_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    domain TEXT,
    source_object_types TEXT,
    default_severity TEXT,
    stages TEXT,
    allowed_action_codes TEXT,
    liability_mode TEXT DEFAULT 'none',
    due_days INTEGER,
    action_due_days INTEGER,
    verification_days INTEGER,
    sort_order INTEGER DEFAULT 100,
    description TEXT,
    config TEXT,
    status TEXT DEFAULT 'active',
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    tenant_id INTEGER DEFAULT 1,
    uid TEXT
);
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_no TEXT NOT NULL,
    case_type_id INTEGER,
    case_type_code TEXT,
    source_object_type TEXT,
    source_object_id TEXT,
    source_doc_no TEXT,
    channel TEXT DEFAULT 'PORTAL',
    title TEXT,
    description TEXT,
    reason_code TEXT,
    reason_text TEXT,
    severity TEXT DEFAULT 'minor',
    confidential INTEGER DEFAULT 0,
    status TEXT DEFAULT 'open',
    stage TEXT DEFAULT 'triage',
    liability_party_type TEXT,
    liability_party_id TEXT,
    owner_user_id INTEGER,
    org_id INTEGER,
    currency TEXT DEFAULT 'CNY',
    total_qty REAL,
    total_amount REAL,
    detected_at DATETIME,
    opened_at DATETIME,
    opened_by TEXT,
    due_at DATETIME,
    first_response_due_at DATETIME,
    first_responded_at DATETIME,
    resolved_at DATETIME,
    resolved_by TEXT,
    closed_at DATETIME,
    closed_by TEXT,
    close_code TEXT,
    resolution_note TEXT,
    root_cause TEXT,
    containment_summary TEXT,
    reopen_count INTEGER DEFAULT 0,
    csat_score REAL,
    csat_comment TEXT,
    csat_submitted_at DATETIME,
    parent_case_id INTEGER,
    external_ref TEXT,
    doc_version INTEGER DEFAULT 1,
    remark TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    updated_at DATETIME,
    tenant_id INTEGER DEFAULT 1,
    uid TEXT
);
CREATE TABLE IF NOT EXISTS type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    line_category TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS sales_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT,
    document_type_id INTEGER,
    order_date TEXT,
    project_id INTEGER,
    contract_id INTEGER,
    customer_account_id INTEGER,
    bill_to_account_id INTEGER,
    payer_account_id INTEGER,
    org_id INTEGER,
    sales_org_id INTEGER,
    currency_id TEXT,
    exchange_rate REAL DEFAULT 1,
    status TEXT DEFAULT 'confirmed',
    customer_po_no TEXT,
    source_order_id INTEGER,
    source_order_no TEXT,
    description TEXT,
    net_amount REAL DEFAULT 0,
    gross_amount REAL DEFAULT 0,
    channel TEXT,
    order_source TEXT,
    refund_mode TEXT,
    refund_channel TEXT,
    exchange_mode TEXT,
    requested_date TEXT,
    header_discount_amount REAL DEFAULT 0,
    header_surcharge_amount REAL DEFAULT 0,
    tax_included INTEGER DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sales_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    line_no INTEGER,
    line_type_id INTEGER,
    item_id INTEGER,
    description TEXT,
    qty REAL,
    qty_authorized REAL,
    uom_id INTEGER,
    unit_price REAL,
    net_amount REAL,
    tax_base_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    tax_rate_percent REAL,
    tax_code_id INTEGER,
    customer_item_code TEXT,
    header_discount_amount REAL DEFAULT 0,
    header_surcharge_amount REAL DEFAULT 0,
    plant_location_id INTEGER,
    requested_date TEXT,
    reference_line_id INTEGER,
    return_reason TEXT,
    inventory_disposition TEXT,
    replacement_action TEXT,
    status TEXT DEFAULT 'open',
    created_at DATETIME,
    updated_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS case_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    case_id INTEGER,
    line_no INTEGER,
    source_line_type TEXT,
    source_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty_affected REAL DEFAULT 0,
    qty_dispositioned REAL DEFAULT 0,
    amount REAL DEFAULT 0,
    currency TEXT DEFAULT 'CNY',
    lot_no TEXT,
    serial_no TEXT,
    hu_no TEXT,
    location_id INTEGER,
    defect_code TEXT,
    defect_text TEXT,
    batch_key TEXT,
    remark TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS case_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    case_id INTEGER,
    relation TEXT,
    object_type TEXT,
    object_id TEXT,
    direction TEXT,
    remark TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    object_type TEXT,
    record_id TEXT,
    rule_key TEXT,
    code TEXT,
    reason TEXT,
    applied_by TEXT,
    applied_at DATETIME,
    released_by TEXT,
    released_at DATETIME
);
CREATE TABLE IF NOT EXISTS task_idempotency (
    id TEXT PRIMARY KEY,
    idem_key TEXT NOT NULL UNIQUE,
    scope TEXT NOT NULL DEFAULT 'task_attempt',
    task_id TEXT,
    workflow_run_id TEXT,
    attempt INTEGER,
    status TEXT NOT NULL DEFAULT 'claimed',
    result TEXT,
    created_at DATETIME,
    completed_at DATETIME
);
CREATE TABLE IF NOT EXISTS sales_order_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    order_id INTEGER,
    line_id INTEGER,
    schedule_no TEXT,
    schedule_kind TEXT,
    plant_location_id INTEGER,
    qty REAL,
    requested_date TEXT,
    status TEXT DEFAULT 'planned',
    created_at DATETIME,
    created_by TEXT,
    updated_at DATETIME,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS store_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    location_id INTEGER,
    store_id INTEGER,
    status TEXT DEFAULT 'active',
    day_cutoff_time TEXT DEFAULT '22:00',
    return_window_days INTEGER DEFAULT 0,
    price_adjust_window_days INTEGER DEFAULT 0,
    return_to_location_id INTEGER,
    receipt_header TEXT,
    receipt_footer TEXT,
    receipt_show_tax INTEGER DEFAULT 0,
    allow_sales_return INTEGER DEFAULT 1,
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS store_cash_registers (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER DEFAULT 1,
    store_id INTEGER,
    code TEXT,
    name TEXT,
    device_id TEXT,
    status TEXT DEFAULT 'active',
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS store_shifts (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER DEFAULT 1,
    store_id INTEGER,
    register_id INTEGER,
    shift_no TEXT,
    business_date TEXT,
    status TEXT DEFAULT 'open',
    opened_at DATETIME,
    opened_by TEXT,
    closed_at DATETIME,
    closed_by TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_by TEXT,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    delivery_no TEXT,
    doc_type TEXT,
    direction TEXT,
    document_category TEXT,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    source_doc_no TEXT,
    org_id INTEGER,
    to_location_id INTEGER,
    planned_date TEXT,
    received_by TEXT,
    status TEXT DEFAULT 'draft',
    remark TEXT,
    created_by TEXT,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS delivery_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    delivery_id INTEGER,
    line_no INTEGER,
    source_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    planned_qty REAL,
    arrived_qty REAL,
    target_stock_status TEXT,
    status TEXT DEFAULT 'draft',
    created_by TEXT,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS inventory_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    issue_no TEXT,
    issue_date TEXT,
    org_id INTEGER,
    location_id INTEGER,
    issue_type TEXT,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    requested_by TEXT,
    status TEXT DEFAULT 'draft',
    version INTEGER DEFAULT 0,
    remark TEXT,
    created_by TEXT,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS inventory_issue_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    inventory_issue_id INTEGER,
    line_no INTEGER,
    source_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    from_location_id INTEGER,
    charge_basis TEXT,
    target_stock_status TEXT,
    line_status TEXT DEFAULT 'draft',
    issued_qty REAL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS channel_order_exts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sales_order_id INTEGER,
    shop_id INTEGER,
    external_order_no TEXT,
    external_status TEXT
);
CREATE TABLE IF NOT EXISTS channel_shops (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    default_location_id INTEGER,
    default_return_location_id INTEGER,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    code TEXT,
    title TEXT,
    description TEXT,
    type TEXT DEFAULT 'task',
    status TEXT DEFAULT 'pending',
    priority TEXT DEFAULT 'P1',
    executor_type TEXT DEFAULT 'human',
    task_kind TEXT,
    inputs TEXT,
    outputs TEXT,
    created_at DATETIME,
    created_by TEXT,
    updated_at DATETIME,
    completed_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
"""


def _build(seed_v591: bool = True):
    global _ACTIVE_DS
    conn, ds = build_omni_conn()
    _ACTIVE_DS = ds
    _DOC_SEQ['n'] = 0
    conn.executescript(EXTRA2_DDL)
    conn.executescript(_event_outbox.OUTBOX_DDL)
    for sql in (_event_outbox.OUTBOX_INDEX_DDL,
                _event_outbox.OUTBOX_DEDUPE_INDEX_DDL,
                _event_outbox.OUTBOX_PENDING_INDEX_DDL):
        conn.execute(sql)
    for table, col, ddl in (
            ('retail_transactions', 'register_id', 'INTEGER'),
            ('retail_transactions', 'shift_id', 'INTEGER'),
            ('retail_transactions', 'business_date', 'TEXT'),
            ('retail_transactions', 'receipt_no', 'TEXT'),
            ('retail_transactions', 'currency', "TEXT DEFAULT 'CNY'"),
            ('retail_transactions', 'external_order_ref', 'TEXT'),
            ('retail_transactions', 'operated_by_employee_id', 'INTEGER'),
            ('retail_transactions', 'tenant_id', 'INTEGER DEFAULT 1'),
            ('retail_transaction_lines', 'unit_price', 'REAL DEFAULT 0'),
            ('retail_transaction_lines', 'uom_id', 'INTEGER'),
            ('retail_transaction_lines', 'line_no', 'INTEGER'),
            ('retail_transaction_lines', 'line_net', 'REAL DEFAULT 0'),
            ('retail_transaction_lines', 'tax_code_id', 'INTEGER'),
            ('retail_transaction_lines', 'tax_amount', 'REAL DEFAULT 0'),
            ('retail_transaction_lines', 'tenant_id', 'INTEGER DEFAULT 1'),
            ('items', 'item_type', "TEXT DEFAULT 'goods'"),
            ('items', 'is_returnable', 'INTEGER DEFAULT 1'),
            ('items', 'tenant_id', 'INTEGER DEFAULT 1')):
        try:
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, col, ddl))
        except Exception:  # noqa: BLE001
            pass
    conn.execute(
        "UPDATE items SET item_type = COALESCE(item_type, 'goods'), "
        'is_returnable = COALESCE(is_returnable, 1), '
        'tenant_id = COALESCE(tenant_id, 1)')
    for sql in v575.TABLE_SQLS:
        conn.execute(sql)
    conn.executescript(v575.PAYMENTS_V575_SQL)
    for sql in tuple(v575.PAYMENT_INDEX_SQLS) + tuple(v575.INDEX_SQLS):
        conn.execute(sql)
    conn.executescript(
        'DROP VIEW IF EXISTS v_retail_returnable_lines; '
        'CREATE VIEW v_retail_returnable_lines AS '
        + v576.VIEW_RETURNABLE_SQL + ';')
    if seed_v591:
        v591.migrate_conn(conn)
    conn.commit()
    conn.execute(
        'INSERT OR REPLACE INTO type_definitions '
        '(id, code, name, scope_bo, level, document_category, status) VALUES '
        "(1, 'SO_STD', '标准销售订单', 'sales_order', 'header', 'standard', 'active'),"
        "(2, 'SO_RTN', '退货单', 'sales_order', 'header', 'return', 'active'),"
        "(3, 'SO_EXC', '换货单', 'sales_order', 'header', 'exchange', 'active'),"
        "(4, 'RE', '销售退货抬头', 'sales_order', 'header', 'return', 'active'),"
        "(5, 'RET', '销售退货行', 'sales_order', 'line', 'return', 'active')")
    conn.execute(
        'INSERT OR REPLACE INTO sales_orders (id, order_no, document_type_id, '
        "order_date, customer_account_id, org_id, sales_org_id, currency_id, "
        "status, channel, order_source, created_at, updated_at, tenant_id) "
        "VALUES (1, 'SO-1001', 1, '2026-12-10', 1001, 1, 1, 'CNY', "
        "'confirmed', 'ecommerce', 'channel', '2026-12-10 08:00:00', "
        "'2026-12-10 08:00:00', 1)")
    conn.execute(
        'INSERT OR REPLACE INTO sales_orders (id, order_no, document_type_id, '
        "order_date, customer_account_id, org_id, sales_org_id, currency_id, "
        "status, channel, order_source, created_at, updated_at, tenant_id) "
        "VALUES (2, 'SO-2002', 1, '2026-12-10', 1001, 1, 1, 'CNY', "
        "'confirmed', 'retail', 'pos', '2026-12-10 08:00:00', "
        "'2026-12-10 08:00:00', 1)")
    conn.execute(
        'INSERT OR REPLACE INTO sales_order_lines (id, order_id, line_no, '
        'line_type_id, item_id, description, qty, qty_authorized, uom_id, '
        'unit_price, net_amount, tax_base_amount, tax_amount, gross_amount, '
        'header_discount_amount, header_surcharge_amount, plant_location_id, '
        'status, tenant_id) VALUES '
        "(1, 1, 1, 1, 900, '测试商品', 2, 2, 3, 100, 200, 200, 0, 200, 0, 0, 7, 'open', 1),"
        "(2, 2, 1, 1, 900, '高额商品', 1, 1, 3, 1500, 1500, 1500, 0, 1500, 0, 0, 7, 'open', 1)")
    conn.execute(
        'INSERT OR REPLACE INTO channel_order_exts (id, sales_order_id, shop_id, '
        "external_order_no, external_status) VALUES (1, 1, 5, 'TB-1001', 'PAID')")
    conn.execute(
        'INSERT OR REPLACE INTO channel_shops (id, code, name, '
        "default_location_id, default_return_location_id, status, tenant_id) "
        "VALUES (5, 'TB', '天猫旗舰店', 7, 7, 'active', 1)")
    conn.execute(
        'INSERT OR REPLACE INTO store_profiles (id, tenant_id, location_id, '
        "store_id, status, day_cutoff_time, return_window_days, "
        "price_adjust_window_days, return_to_location_id, allow_sales_return) "
        "VALUES (1, 1, 7, 7, 'active', '22:00', 0, 0, 8, 1)")
    conn.execute(
        'INSERT OR REPLACE INTO store_cash_registers (id, tenant_id, store_id, '
        "code, name, device_id, status) VALUES (1, 1, 7, 'C01', '收银台1', "
        "'POS-1', 'active')")
    conn.execute(
        'INSERT OR REPLACE INTO store_shifts (id, tenant_id, store_id, '
        "register_id, shift_no, business_date, status, opened_at) VALUES "
        "(1, 1, 7, 1, 'S-001', '2026-12-15', 'open', '2026-12-15 08:00:00')")
    conn.execute(
        'INSERT OR REPLACE INTO retail_transactions (id, tenant_id, store_id, '
        'occurred_at, status, register_id, shift_id, business_date, receipt_no, '
        'currency, external_order_ref, operated_by_employee_id) VALUES '
        "(101, 1, 7, '2026-12-15 09:00:00', 'posted', 1, 1, '2026-12-15', "
        "'R-001', 'CNY', 'POS-1', 5)")
    conn.execute(
        'INSERT OR REPLACE INTO retail_transaction_lines (id, tenant_id, '
        'transaction_id, item_id, quantity, unit_price, uom_id, line_no, '
        'line_net, tax_code_id, tax_amount) VALUES '
        "(201, 1, 101, 900, 1, 100, 3, 1, 100, NULL, 0)")
    conn.execute(
        'INSERT OR REPLACE INTO retail_payments (id, tenant_id, transaction_id, '
        'line_no, direction, tender_type, amount, status) VALUES '
        "(1, 1, 101, 1, 'in', 'cash', 100, 'registered')")
    conn.execute(
        "UPDATE location_fulfillment_profiles SET return_to_location_id = 8 "
        "WHERE location_id = ?", [LOCATION_ID])
    conn.commit()
    return conn, ds


class _StubRefundPort:
    """测试用退款端口：返回待 L1 审批的退款单。"""

    def __init__(self):
        self.calls = []

    def request_refund(self, request):
        self.calls.append(request)
        return {'status': 'pending_l1', 'refund_id': 'L1-STUB'}


@pytest.fixture(autouse=True)
def _after_sale_env(monkeypatch):
    import meta.services.equipment_case_executor  # noqa: F401
    import meta.services.inventory_case_executor  # noqa: F401
    from meta.core import bo_framework as _bf_mod
    from meta.services import sales_order_return_actions as _so_ra
    from meta.services.document_number_service import DocumentNumberService

    def _fake_allocate(self, object_type, payload, *, required=False):
        _DOC_SEQ['n'] += 1
        return 'SO-AS-%04d' % _DOC_SEQ['n']

    monkeypatch.setattr(DocumentNumberService, 'allocate_for', _fake_allocate)
    monkeypatch.setattr(_so_ra, 'ensure_idempotency_table', lambda ds: None)

    table_map = {
        'sales_order': 'sales_orders',
        'sales_order_line': 'sales_order_lines',
        'sales_order_schedule': 'sales_order_schedules',
    }

    def _fake_execute(object_type, action, params=None):
        if action != 'crud_create':
            raise AssertionError('unexpected bo action: %s' % action)
        table = table_map[object_type]
        ds = _ACTIVE_DS
        cols = set(ds.get_table_columns(table))
        data = {k: v for k, v in (params or {}).items() if k in cols}
        new_id = ds.insert(table, data)
        return SimpleNamespace(success=True, data={'id': new_id}, message='')

    monkeypatch.setattr(_bf_mod.bo_framework, 'execute', _fake_execute)
    yield


def _order_payload(**overrides):
    data = {
        'sales_order_id': 1, 'line_id': 1, 'after_sale_type': 'return',
        'reason_code': 'quality', 'reason_text': '质量问题', 'as_of': MOMENT,
        'delivered_at': '2026-12-12 10:00:00',
    }
    data.update(overrides)
    return data


def _platform_rule(ds):
    add_rule(ds, 'AS_PLATFORM_EM', 'after_sale',
             {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
             {'type': 'batch', 'params': {'actions': [
                 {'type': 'allow_return', 'params': {'window_days': 30}},
                 {'type': 'allow_exchange', 'params': {'allowed': True,
                                                       'window_days': 30}},
                 {'type': 'route_return_location', 'params': {}},
                 {'type': 'refund_mode', 'params': {'mode': 'original'}},
                 {'type': 'require_inspection', 'params': {'required': True}},
                 {'type': 'require_platform_sync', 'params': {'required': True}},
             ]}},
             priority=1, channel='all', is_stop_on_match=1)


# ------------------------------------------------------------------ 迁移
def test_v591_migration_seed_verify_idempotent():
    conn, _ = _build(seed_v591=False)
    first = v591.migrate_conn(conn)
    assert first['case_types'] == 3
    assert first['rules'] == 2
    assert v591.verify_conn(conn) is True
    second = v591.migrate_conn(conn)
    assert second == {'case_types': 0, 'rules': 0}
    conn.execute("DELETE FROM order_processing_rules WHERE rule_key IN "
                 "('BORIS_POLICY_DEFAULT', 'AFTER_SALE_FALLBACK')")
    conn.execute("DELETE FROM case_types WHERE code IN "
                 "('omni_after_sale', 'omni_arbitration', "
                 "'omni_fulfillment_exception')")
    assert v591.verify_conn(conn) is False
    conn.rollback()


# ------------------------------------------------------------------ 策略预判
def test_after_sale_policy_window_deny_and_fail_closed():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds)
    expired = svc.create_after_sale(_order_payload(
        delivered_at='2026-11-01 10:00:00', request_seq='exp-1'), actor='tester')
    assert expired['case']['status'] == 'cancelled'
    assert expired['prejudge']['decision'] == 'rejected'
    assert expired['prejudge']['rejection_code'] == 'AFTER_SALE_WINDOW_EXPIRED'
    assert expired['rejection']['reason_code'] == 'AFTER_SALE_WINDOW_EXPIRED'

    add_rule(ds, 'AS_DENY_EM', 'after_sale',
             {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
             {'type': 'deny_return', 'params': {
                 'reason_code': 'AFTER_SALE_DENIED_BY_POLICY',
                 'message': '活动商品不支持退货'}},
             priority=1, channel='ecommerce', is_stop_on_match=1)
    denied = svc.create_after_sale(_order_payload(
        request_seq='deny-1', after_sale_type='return'), actor='tester')
    assert denied['prejudge']['decision'] == 'rejected'
    assert denied['prejudge']['rejection_code'] == 'AFTER_SALE_DENIED_BY_POLICY'

    conn.execute("DELETE FROM order_processing_rules WHERE rule_type = 'after_sale'")
    with pytest.raises(OmniError) as exc:
        svc.create_after_sale(_order_payload(request_seq='none-1'), actor='tester')
    assert exc.value.code == 'AFTER_SALE_POLICY_UNRESOLVED'
    assert exc.value.http_status == 409


def test_after_sale_idempotent_and_platform_ref():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds)
    first = svc.create_after_sale(_order_payload(request_seq='r-1'), actor='tester')
    assert first['idempotent'] is False
    again = svc.create_after_sale(_order_payload(request_seq='r-1'), actor='tester')
    assert again['idempotent'] is True
    assert again['case']['id'] == first['case']['id']
    assert again['case']['external_ref'] == 'idem:sales_order:1:1:r-1'
    assert first['prejudge']['return_location_id'] == 7
    assert first['prejudge']['return_location_reason'] == \
        'channel_shop_default_return_location'

    platform = svc.create_after_sale(_order_payload(
        platform_after_sale_no='TB-AS-9', request_seq='r-2'), actor='tester')
    assert platform['case']['external_ref'] == 'TB-AS-9'
    dup = svc.create_after_sale(_order_payload(
        platform_after_sale_no='TB-AS-9'), actor='tester')
    assert dup['idempotent'] is True
    assert dup['case']['id'] == platform['case']['id']


# ------------------------------------------------------------------ 在线退/换货
def test_online_return_approve_inspect_refund_flow():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds, refund_port=_StubRefundPort())
    created = svc.create_after_sale(_order_payload(
        request_seq='flow-1', amount=200), actor='tester')
    case_id = created['case']['id']
    assert created['case']['status'] == 'open'
    assert created['prejudge']['refund_mode'] == 'original'
    assert created['prejudge']['require_inspection'] is True

    approved = svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    execution = approved['execution']
    assert execution['document_category'] == 'return'
    order_row = ds.query('SELECT * FROM sales_orders WHERE id = ?',
                         [execution['return_order_id']])[0]
    assert order_row['customer_po_no'] == created['case']['case_no']
    assert order_row['source_order_id'] == 1
    assert order_row['order_source'] == 'after_sale'
    line_row = ds.query('SELECT * FROM sales_order_lines WHERE order_id = ?',
                        [execution['return_order_id']])[0]
    assert line_row['reference_line_id'] == 1
    assert line_row['plant_location_id'] == 7
    task_row = ds.query("SELECT * FROM tasks WHERE code = ?",
                        ['after_sale_inspect:%s' % case_id])
    assert task_row and task_row[0]['task_kind'] == 'return_inspect'
    dup = svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    assert dup['idempotent'] is True
    assert ds.query("SELECT COUNT(*) AS n FROM sales_orders "
                    "WHERE customer_po_no = ?",
                    [created['case']['case_no']])[0]['n'] == 1

    inspected = svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 2, 'defective_qty': 1,
        'disposition': 'restock', 'location_id': LOCATION_ID,
        'photos': ['r1.jpg'], 'note': '外箱完好',
    }, actor='inspector')
    assert inspected['inspection']['sellable_qty'] == 1
    assert inspected['inspection']['postings'][0]['posted'] is True
    scrap = [p for p in inspected['inspection']['postings']
             if p['kind'] == 'defective']
    assert scrap and scrap[0]['reason'] == 'scrap'
    balance = ds.query(
        "SELECT qty_on_hand FROM inventory_balances WHERE location_id = ? "
        "AND item_id = ? AND stock_status = 'unrestricted' "
        "AND stock_segment_type = 'owned'", [LOCATION_ID, ITEM_ID])[0]
    assert balance['qty_on_hand'] == 1
    txn = ds.query("SELECT * FROM inventory_transactions "
                   "WHERE source_doc_type = 'after_sale' AND source_doc_id = ?",
                   [case_id])
    assert len(txn) == 1 and txn[0]['direction'] == 'in'
    assert txn[0]['source_event_key'] == \
        'after_sale:%s:inspect:sellable' % case_id
    assert svc.inspect_after_sale(case_id, {'as_of': MOMENT},
                                  actor='inspector')['idempotent'] is True
    inspect_task = ds.query("SELECT * FROM tasks WHERE code = ?",
                            ['after_sale_inspect:%s' % case_id])[0]
    assert inspect_task['status'] == 'done'

    refund = svc.request_refund(case_id, {'as_of': MOMENT, 'amount': 100},
                                actor='finance')
    assert refund['refund']['status'] == 'pending_l1'
    assert refund['refund']['mode'] == 'original'
    assert refund['refund']['channel'] == 'online_original'
    assert refund['refund']['refund_seq'] == 1
    dup_refund = svc.request_refund(case_id, {'as_of': MOMENT,
                                              'refund_seq': 1},
                                    actor='finance')
    assert dup_refund['idempotent'] is True
    with pytest.raises(OmniError) as exc:
        svc.request_refund(case_id, {'as_of': MOMENT, 'amount': 150},
                           actor='finance')
    assert exc.value.code == 'AFTER_SALE_REFUND_EXCEEDS'
    with pytest.raises(OmniError) as bad_mode:
        svc.request_refund(case_id, {'as_of': MOMENT, 'refund_seq': 2,
                                     'mode': 'original', 'channel': 'cash',
                                     'amount': 10}, actor='finance')
    assert bad_mode.value.code == 'AFTER_SALE_REFUND_CHANNEL_INVALID'
    assert any(ev['event'] == 'omni.after_sale.refund_requested'
               for ev in svc.emitted_events)


def test_exchange_order_and_threshold_approval_and_reject():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds)
    exchange = svc.create_after_sale(_order_payload(
        request_seq='exc-1', after_sale_type='exchange', amount=200),
        actor='tester')
    case_id = exchange['case']['id']
    assert exchange['prejudge']['can_exchange'] is True
    approved = svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    assert approved['execution']['document_category'] == 'exchange'
    line = ds.query('SELECT * FROM sales_order_lines WHERE order_id = ?',
                    [approved['execution']['return_order_id']])[0]
    assert line['replacement_action'] == 'replace'
    doc = ds.query('SELECT document_type_id FROM sales_orders WHERE id = ?',
                   [approved['execution']['return_order_id']])[0]
    assert doc['document_type_id'] == 3

    high = svc.create_after_sale(_order_payload(
        sales_order_id=2, line_id=2, request_seq='high-1',
        amount=1500), actor='tester')
    hc = high['case']['id']
    pending = svc.approve_after_sale(hc, {'as_of': MOMENT}, actor='approver')
    assert pending['pending_approval'] is True
    assert pending['execution'] is None
    assert pending['approval_task_id'] == 'after_sale_approval:%s' % hc
    done = svc.approve_after_sale(hc, {'as_of': MOMENT, 'approved': True},
                                  actor='boss')
    assert done['pending_approval'] is False
    assert done['execution']['return_order_id']
    task = ds.query('SELECT status FROM alert_events WHERE alert_key = ?',
                    ['after_sale_approval:%s' % hc])[0]
    assert task['status'] == 'resolved'

    rej_case = svc.create_after_sale(_order_payload(
        request_seq='rej-1', amount=50), actor='tester')['case']['id']
    with pytest.raises(OmniError) as exc:
        svc.reject_after_sale(rej_case, {}, actor='approver')
    assert exc.value.code == 'AFTER_SALE_REJECT_REASON_REQUIRED'
    rejected = svc.reject_after_sale(rej_case, {
        'reason_code': 'CUSTOMER_CANCEL', 'as_of': MOMENT}, actor='approver')
    assert rejected['case']['status'] == 'cancelled'
    assert rejected['rejection']['reason_code'] == 'CUSTOMER_CANCEL'
    assert rejected['idempotent'] is False
    with pytest.raises(OmniError) as approved_err:
        svc.approve_after_sale(rej_case, {'as_of': MOMENT}, actor='approver')
    assert approved_err.value.code == 'AFTER_SALE_ALREADY_REJECTED'


# ------------------------------------------------------------------ BORIS 门店通退
def test_boris_retail_return_full_flow_and_refund_failure_retry():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds, refund_port=_StubRefundPort())
    created = svc.create_after_sale({
        'retail_transaction_id': 101, 'line_id': 201,
        'after_sale_type': 'return', 'reason_code': 'wrong_size',
        'qty': 1, 'amount': 100, 'as_of': MOMENT,
        'platform_after_sale_no': 'POS-AS-1',
    }, actor='clerk')
    case_id = created['case']['id']
    prejudge = created['prejudge']
    assert created['case']['status'] == 'open'
    assert prejudge['can_return'] is True
    assert prejudge['refund_mode'] == 'original'
    assert prejudge['refund_channel'] == 'pos_original'
    assert prejudge['return_location_id'] == 8
    assert prejudge['return_location_reason'] == 'boris_return_center'

    approved = svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='clerk')
    retail_return_id = approved['execution']['retail_return_id']
    assert retail_return_id
    ret = ds.query('SELECT * FROM retail_returns WHERE id = ?',
                   [retail_return_id])[0]
    assert ret['original_transaction_id'] == 101
    assert ret['device_id'] == 'omni_as'
    assert ret['local_seq'] == case_id
    ret_line = ds.query('SELECT * FROM retail_return_lines WHERE retail_return_id = ?',
                        [retail_return_id])[0]
    assert ret_line['original_line_id'] == 201
    assert ret_line['inventory_disposition'] == 'restock'

    inspected = svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 1, 'disposition': 'restock'},
        actor='clerk')
    assert inspected['inspection']['sellable_qty'] == 1
    balance = ds.query(
        "SELECT qty_on_hand FROM inventory_balances WHERE location_id = 8 "
        "AND item_id = ? AND stock_status = 'unrestricted' "
        "AND stock_segment_type = 'owned'", [ITEM_ID])[0]
    assert balance['qty_on_hand'] == 1

    refund = svc.request_refund(case_id, {'as_of': MOMENT}, actor='clerk')
    assert refund['refund']['mode'] == 'original'
    assert refund['refund']['channel'] == 'pos_original'
    assert refund['refund']['status'] == 'pending_l1'

    class _BrokenPort:
        def request_refund(self, request):
            raise RuntimeError('l1 down')

    failed_case = svc.create_after_sale({
        'sales_order_id': 1, 'line_id': 1, 'after_sale_type': 'return',
        'reason_code': 'quality', 'amount': 100, 'as_of': MOMENT,
        'delivered_at': '2026-12-12 10:00:00',
        'request_seq': 'port-fail-1',
    }, actor='tester')['case']['id']
    svc.approve_after_sale(failed_case, {'as_of': MOMENT}, actor='approver')
    svc.inspect_after_sale(failed_case, {
        'as_of': MOMENT, 'inspect_qty': 1, 'defective_qty': 0,
        'disposition': 'restock', 'location_id': LOCATION_ID,
    }, actor='inspector')
    svc_fail = OmniAfterSaleService(ds, refund_port=_BrokenPort())
    failed = svc_fail.request_refund(failed_case, {'as_of': MOMENT,
                                                   'amount': 100},
                                     actor='finance')
    assert failed['refund']['status'] == 'failed'
    assert 'l1 down' in failed['refund']['error']
    retry_task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                          ['after_sale_refund_retry:%s:1' % failed_case])
    assert retry_task and retry_task[0]['alert_type'] == 'channel_order_exception'


def test_refund_port_missing_fail_closed():
    """未注入退款端口时必须 fail-closed（AFTER_SALE_REFUND_PORT_UNAVAILABLE / 503）。"""
    conn, ds = _build()
    svc = OmniAfterSaleService(ds, refund_port=_StubRefundPort())
    created = svc.create_after_sale(_order_payload(
        request_seq='no-port-1', amount=100), actor='tester')
    case_id = created['case']['id']
    svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 1, 'defective_qty': 0,
        'disposition': 'restock', 'location_id': LOCATION_ID,
    }, actor='inspector')
    svc_no_port = OmniAfterSaleService(ds)
    with pytest.raises(OmniError) as exc:
        svc_no_port.request_refund(case_id, {'as_of': MOMENT, 'amount': 100},
                                   actor='finance')
    assert exc.value.code == 'AFTER_SALE_REFUND_PORT_UNAVAILABLE'
    assert exc.value.http_status == 503


# ------------------------------------------------------------------ 平台时效 / 仲裁
def test_platform_sla_overdue_escalation_and_sync(monkeypatch):
    monkeypatch.setattr(_after_sale_mod, 'now', lambda: MOMENT)
    conn, ds = _build()
    _platform_rule(ds)
    svc = OmniAfterSaleService(ds)
    created = svc.create_after_sale(_order_payload(
        request_seq='plat-1', amount=200,
        platform_after_sale_no='TB-AS-77', shop_id=5), actor='tester')
    case_id = created['case']['id']
    platform = created['platform']
    assert platform['required'] is True
    assert platform['status'] == 'pending'
    assert platform['external_after_sale_no'] == 'TB-AS-77'
    assert platform['due_at'] == '2026-12-18 10:00:00'
    deadline = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                        ['after_sale_deadline:%s' % case_id])
    assert deadline and deadline[0]['alert_type'] == 'after_sale_deadline'

    escalated = svc.check_platform_sla(case_id, {
        'as_of': '2026-12-19 10:00:00', 'owner_user_id': 88}, actor='system')
    arb_case_id = escalated['sla']['arbitration_case_id']
    assert escalated['sla']['overdue'] is True
    assert arb_case_id
    arb = ds.query('SELECT * FROM cases WHERE id = ?', [arb_case_id])[0]
    assert arb['case_type_code'] == 'omni_arbitration'
    assert arb['parent_case_id'] == case_id
    assert arb['source_object_type'] == 'case'
    assert arb['owner_user_id'] == 88
    arb_task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                        ['after_sale_arbitration:%s' % case_id])
    assert arb_task and arb_task[0]['alert_type'] == 'after_sale_arbitration'
    assert ds.query('SELECT status FROM alert_events WHERE alert_key = ?',
                    ['after_sale_deadline:%s' % case_id]
                    )[0]['status'] == 'resolved'
    dup = svc.check_platform_sla(case_id, {'as_of': '2026-12-20 10:00:00'},
                                 actor='system')
    assert dup['idempotent'] is True
    assert ds.query("SELECT COUNT(*) AS n FROM cases "
                    "WHERE case_type_code = 'omni_arbitration'")[0]['n'] == 1
    assert any(ev['event'] == 'omni.after_sale.platform_overdue'
               for ev in svc.emitted_events)

    synced_case = svc.create_after_sale(_order_payload(
        request_seq='plat-2', amount=100,
        platform_after_sale_no='TB-AS-78', shop_id=5), actor='tester')['case']['id']
    resynced = svc.record_platform_sync(synced_case, {
        'status': 'failed', 'as_of': MOMENT, 'message': 'timeout'},
        actor='system')
    assert resynced['platform']['status'] == 'failed'
    assert ds.query('SELECT id FROM alert_events WHERE alert_key = ?',
                    ['after_sale_platform_retry:%s' % synced_case])
    synced = svc.record_platform_sync(synced_case, {
        'status': 'synced', 'as_of': '2026-12-16 12:00:00'}, actor='system')
    assert synced['platform']['status'] == 'synced'
    no_overdue = svc.check_platform_sla(synced_case, {
        'as_of': '2026-12-20 10:00:00'}, actor='system')
    assert no_overdue['sla']['overdue'] is False


# ------------------------------------------------------------------ API 辅助：PII 脱敏
def test_api_pii_masking():
    from meta.api.omni_after_sale_api import _pii_masked
    masked = _pii_masked({
        'receiver_phone': '13800000000', 'shipping_address': '上海市浦东新区某路1号',
        'note': '尽快处理'})
    assert masked['receiver_phone'] == '13***'
    assert masked['shipping_address'] == '上海***'
    assert masked['note'] == '尽快处理'
