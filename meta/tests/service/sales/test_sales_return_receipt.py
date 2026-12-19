"""销售退货收货复用 receipt（reverse_policy 中期方案）。

覆盖：契约 lint/resolve、R-RV-0 模式开关、R-RV-2 来源校验、R-RV-5 超收、
R-RV-7 过账写 RETURN_IN、T7 已入库禁止重复收货、T8 发运确认分流、
T11 退货原因必填。
"""

import importlib
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.services.reverse_policy_service import (
    lint_reverse_policies, resolve_reverse_contract)
from meta.tests import inventory_test_doubles as inv
from meta.tests import receipt_test_doubles as rt

DOC_TYPE_STD = 1
ORG_ID = 1
INVENTORY_ORG_ID = 2
LOCATION_ID = 8
ITEM_ID = 900
UOM_ID = 3
CUSTOMER_ID = 700

SO_ID = 60
SO_LINE_ID = 600
SHIPMENT_ID = 50
SHIPMENT_LINE_ID = 500
SHIPMENT_TYPE_ID = 901

_REVERSE_DDL = """
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    org_id INTEGER,
    order_date TEXT,
    status TEXT,
    ship_to_party_id INTEGER,
    document_type_id INTEGER,
    updated_at TEXT
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_no TEXT,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    status TEXT,
    reference_line_id INTEGER,
    return_reason TEXT,
    updated_at TEXT
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY,
    delivery_no TEXT,
    order_id INTEGER,
    document_type_id INTEGER,
    ship_from_location_id INTEGER,
    status TEXT,
    actual_ship_date TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY,
    delivery_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    lot_no TEXT,
    serial_no TEXT,
    status TEXT,
    created_at TEXT,
    updated_at TEXT
);
"""


def _seeded(mode='receipt', ship_status='posted'):
    """库存表 + 收货表 + 销售订单 / 退货发运 + 逆向开关。"""
    conn = rt.seeded_db()
    inv.install_inventory(conn, enable=True)
    rt.add_item(conn, item_id=ITEM_ID, base_uom=UOM_ID)
    rt.add_uom(conn, uom_id=UOM_ID)
    conn.executescript(_REVERSE_DDL)
    conn.execute(
        "INSERT OR IGNORE INTO inventory_transaction_types "
        "(code, name, category, direction, affects_on_hand, status, sort_order, "
        " description, created_at) VALUES "
        "('RETURN_IN', '退货入库', 'receipt', 'in', 1, 'active', 15, "
        "'销售退货收货过账形成的入库', datetime('now'))")
    conn.execute(
        'INSERT INTO type_definitions (id, code, scope_bo, level, '
        "document_category, delivery_relevant) "
        "VALUES (?, 'SHIP_RETURN', 'shipment', 'header', 'return', 1)",
        [SHIPMENT_TYPE_ID])
    conn.execute(
        'INSERT INTO sales_orders (id, order_no, org_id, order_date, status, '
        'ship_to_party_id, document_type_id) VALUES (?, ?, ?, ?, ?, ?, NULL)',
        [SO_ID, 'SO-RET-001', INVENTORY_ORG_ID, '2026-11-01', 'confirmed',
         CUSTOMER_ID])
    conn.execute(
        'INSERT INTO sales_order_lines (id, order_id, line_no, item_id, uom_id, '
        "qty, status, return_reason) VALUES (?, ?, '1', ?, ?, 10, 'open', ?)",
        [SO_LINE_ID, SO_ID, ITEM_ID, UOM_ID, 'defective'])
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, order_id, document_type_id, '
        "ship_from_location_id, status) VALUES (?, 'DN-RET-001', ?, ?, ?, ?)",
        [SHIPMENT_ID, SO_ID, SHIPMENT_TYPE_ID, LOCATION_ID, ship_status])
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, schedule_id, order_line_id, '
        "item_id, uom_id, qty, status) VALUES (?, ?, 1, ?, ?, ?, 10, 'shipped')",
        [SHIPMENT_LINE_ID, SHIPMENT_ID, SO_LINE_ID, ITEM_ID, UOM_ID])
    if mode is not None:
        rt.add_param_def(conn, 'sales_return_receipt_mode', mode, param_id=99)
    conn.commit()
    return conn


def _svc(conn):
    return ReceiptService(rt.MemDS(conn))


_SERIAL_MIGRATION = importlib.import_module('meta.migrations.v202__serial_number_model')


def _enable_serial(conn, serial_no='SN-RET-2'):
    """序列化退货：已由原发运（虚构交货 9001）发出，挂在退货交货行上。"""
    for _table, ddl in _SERIAL_MIGRATION.TABLES:
        conn.executescript(ddl)
    for column in ('serial_tracked', 'require_on_receipt', 'require_on_issue'):
        conn.execute('ALTER TABLE items ADD COLUMN %s INTEGER DEFAULT 0'
                     % column)
    conn.execute('UPDATE items SET serial_tracked = 1 WHERE id = ?', [ITEM_ID])
    conn.execute(
        'INSERT INTO serial_numbers (item_id, org_id, serial_no, usage_status, '
        'quality_status, source_type, current_location_id) '
        "VALUES (?, ?, ?, 'shipped', 'unrestricted', 'received', NULL)",
        [ITEM_ID, INVENTORY_ORG_ID, serial_no])
    serial_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        "serial_id, direction) VALUES ('shipment', 9001, 9001, ?, 'out')",
        [serial_id])
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        "serial_id, direction) VALUES ('shipment', ?, ?, ?, 'out')",
        [SHIPMENT_ID, SHIPMENT_LINE_ID, serial_id])
    conn.execute(
        'INSERT INTO serial_transactions (serial_id, txn_type, txn_date, '
        "doc_type, doc_id, line_id, usage_to, created_at) VALUES (?, 'ship', "
        "'2026-10-30 10:00:00', 'shipment', 9001, 9001, 'shipped', "
        "'2026-10-30 10:00:00')", [serial_id])
    conn.commit()
    return serial_id


def _header(**over):
    header = {
        'document_type_id': DOC_TYPE_STD,
        'receipt_date': '2026-11-18',
        'source_doc_type': 'sales_return',
        'source_doc_id': SHIPMENT_ID,
        'org_id': ORG_ID,
        'inventory_org_id': INVENTORY_ORG_ID,
        'deliver_to_location_id': LOCATION_ID,
    }
    header.update(over)
    return header


def _line(**over):
    line = {'source_line_id': SHIPMENT_LINE_ID, 'qty_received': 10.0}
    line.update(over)
    return line


def _rule(exc_info):
    return getattr(exc_info.value, 'rule', None) or getattr(
        exc_info.value, 'code', None)


# ---------------------------------------------------------------- 契约

def test_reverse_contract_lint_and_resolve():
    assert lint_reverse_policies() == []
    contract = resolve_reverse_contract('receipt_line', 'sales_return')
    assert contract is not None
    assert contract['enabled'] is True
    assert contract['direction'] == 'inbound'
    assert resolve_reverse_contract('receipt_line', 'purchase_order') is None


# ---------------------------------------------------------------- 建单

def test_create_reverse_receipt_in_receipt_mode():
    conn = _seeded(mode='receipt')
    result = _svc(conn).create_receipt(_header(), [_line(qty_received=6.0)])

    header = rt.MemDS(conn).query(
        'SELECT * FROM deliveries WHERE id = ?', [result['id']])[0]
    assert header['doc_type'] == 'sales_return'
    assert header['direction'] == 'inbound'
    assert header['source_doc_type'] == 'sales_return'
    assert header['source_doc_no'] == 'DN-RET-001'
    assert header['from_party_id'] == CUSTOMER_ID
    assert header['to_party_id'] is None
    assert header['inventory_org_id'] == INVENTORY_ORG_ID
    assert header['to_location_id'] == LOCATION_ID

    line = rt.MemDS(conn).query(
        'SELECT * FROM receipt_lines WHERE receipt_id = ?', [result['id']])[0]
    assert line['schedule_id'] is None
    assert line['source_line_id'] == SHIPMENT_LINE_ID
    assert line['order_id'] == SO_ID
    assert line['order_line_id'] == SO_LINE_ID


def test_create_reverse_receipt_rejected_when_mode_shipment():
    conn = _seeded(mode=None)  # 参数缺失 → 回落现状 shipment
    with pytest.raises(ReceiptError) as exc:
        _svc(conn).create_receipt(_header(), [_line()])
    assert _rule(exc) == 'RV_MODE_DISABLED'


def test_create_reverse_receipt_rejects_draft_shipment():
    conn = _seeded(mode='receipt', ship_status='draft')
    with pytest.raises(ReceiptError) as exc:
        _svc(conn).create_receipt(_header(), [_line()])
    assert _rule(exc) == 'RV_SHIPMENT_INVALID'


def test_reverse_shipment_category_falls_back_to_order_type():
    """交货单未落类型（旧入口建单）时，按来源订单类别识别退货，不误拒。"""
    conn = _seeded(mode='receipt')
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, document_category) "
        "VALUES (902, 'SO_RETURN', 'sales_order', 'header', 'return')")
    conn.execute('UPDATE sales_orders SET document_type_id = 902 WHERE id = ?',
                 [SO_ID])
    conn.execute('UPDATE shipments SET document_type_id = NULL WHERE id = ?',
                 [SHIPMENT_ID])
    conn.commit()

    created = _svc(conn).create_receipt(_header(), [_line()])
    assert created['id']


def test_reverse_receipt_over_receive_rejected():
    conn = _seeded(mode='receipt')
    with pytest.raises(ReceiptError) as exc:
        _svc(conn).create_receipt(_header(), [_line(qty_received=12.0)])
    assert _rule(exc) == 'RV_RECEIVE_EXCEEDED'


def test_reverse_receipt_already_posted_shipment_line_rejected():
    conn = _seeded(mode='receipt')
    conn.execute(
        'INSERT INTO inventory_transactions (transaction_no, '
        'transaction_type_id, transaction_date, org_id, location_id, item_id, '
        'uom_id, qty, base_qty, direction, source_doc_type, source_doc_id, '
        'source_line_id, source_event_key) VALUES '
        "('OLD-RET-1', (SELECT id FROM inventory_transaction_types "
        "WHERE code='RETURN_IN'), '2026-11-01', ?, ?, ?, ?, 10, 10, 'in', "
        "'shipment', ?, ?, 'shipment:1:return')",
        [INVENTORY_ORG_ID, LOCATION_ID, ITEM_ID, UOM_ID, SHIPMENT_ID,
         SHIPMENT_LINE_ID])
    conn.commit()
    with pytest.raises(ReceiptError) as exc:
        _svc(conn).create_receipt(_header(), [_line()])
    assert _rule(exc) == 'RV_ALREADY_POSTED'


# ---------------------------------------------------------------- 过账

def test_reverse_receipt_post_writes_return_in():
    conn = _seeded(mode='receipt')
    svc = _svc(conn)
    created = svc.create_receipt(_header(), [_line(qty_received=10.0)])
    result = svc.post(created['id'])
    assert result['status'] == 'posted'

    txns = rt.MemDS(conn).query(
        'SELECT t.*, tt.code AS type_code FROM inventory_transactions t '
        'JOIN inventory_transaction_types tt ON tt.id = t.transaction_type_id')
    assert len(txns) == 1
    assert txns[0]['type_code'] == 'RETURN_IN'
    assert txns[0]['source_doc_type'] == 'receipt'
    assert txns[0]['source_event_key'] == 'receipt:%s:post' % created['id']
    assert float(txns[0]['qty']) == 10.0

    header = rt.MemDS(conn).query(
        'SELECT * FROM receipts WHERE id = ?', [created['id']])[0]
    assert header['status'] == 'posted'


def test_receipt_mode_registers_serial_returned():
    """M3 T-18：receipt 模式退货收货过账后，序列 shipped→returned 且锚定事务。"""
    conn = _seeded(mode='receipt')
    serial_id = _enable_serial(conn)
    svc = _svc(conn)
    created = svc.create_receipt(_header(), [_line(qty_received=10.0)])
    svc.post(created['id'])

    serial = rt.MemDS(conn).query(
        'SELECT * FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial['usage_status'] == 'returned'
    assert serial['current_location_id'] == LOCATION_ID
    event = rt.MemDS(conn).query(
        "SELECT * FROM serial_transactions WHERE serial_id = ? "
        "AND txn_type = 'return'", [serial_id])[0]
    assert event['doc_id'] == SHIPMENT_ID
    assert event['usage_from'] == 'shipped'
    assert event['usage_to'] == 'returned'
    assert event['inventory_transaction_id'] is not None


# ---------------------------------------------------------------- 发运分流

def test_shipment_return_deferred_in_receipt_mode():
    from meta.tests.service.shipment.test_shipment_return_doc_flow import (
        _RETURN_TYPE_ID, _count, _db, _seed_balance, _ship)

    conn = _db(return_in=True)
    _seed_balance(conn, 100.0)
    conn.execute(
        'INSERT INTO control_parameter_defs (code, default_value, status) '
        "VALUES ('sales_return_receipt_mode', 'receipt', 'active')")
    conn.commit()

    _svc_, _created, result = _ship(
        conn, qty=10, order_type_id=_RETURN_TYPE_ID)
    assert result['inventory_mode'] == 'deferred'
    assert _count(conn, 'inventory_transactions') == 0
    assert _count(conn, 'doc_flow_edges') == 0


def test_return_reason_required_on_ship_confirm():
    from meta.services.shipment_service import ShipmentError
    from meta.tests.service.shipment.test_shipment_return_doc_flow import (
        _RETURN_TYPE_ID, _ShipDS, _add_order, _add_order_line, _add_schedule,
        _db, _seed_balance)
    from meta.services.shipment_service import ShipmentService

    conn = _db(return_in=True)
    _seed_balance(conn, 100.0)
    ds = _ShipDS(conn)
    svc = ShipmentService(ds, platform_data_source=ds)
    _add_order(conn, document_type_id=_RETURN_TYPE_ID)
    _add_order_line(conn)
    conn.execute(
        "UPDATE sales_order_lines SET return_reason = NULL WHERE id = 100")
    _add_schedule(conn)
    created = svc.create_shipment(
        {'order_id': 10, 'document_type_id': _RETURN_TYPE_ID},
        [{'schedule_id': 1, 'qty': 10}])
    svc.release(created['id'])
    svc.stage(created['id'])
    with pytest.raises(ShipmentError) as exc:
        svc.ship_confirm(created['id'])
    assert getattr(exc.value, 'rule', None) == 'RV_REASON_REQUIRED'


# ---------------------------------------------------------------- 红冲

def test_reverse_receipt_reversal_without_schedule_lines():
    """红字：销售退货收货行没有计划行，也能整单冲销并反向库存。"""
    conn = _seeded(mode='receipt')
    svc = _svc(conn)
    created = svc.create_receipt(_header(), [_line(qty_received=10.0)])
    svc.post(created['id'])

    result = svc.reverse(created['id'])

    assert result['status'] == 'reversed'
    assert result['reversal_receipt_id']
    ds = rt.MemDS(conn)
    assert ds.query('SELECT status FROM receipts WHERE id = ?',
                    [created['id']])[0]['status'] == 'reversed'

    red = ds.query('SELECT * FROM receipts WHERE id = ?',
                   [result['reversal_receipt_id']])[0]
    assert red['reversal_of_receipt_id'] == created['id']
    category = ds.query(
        'SELECT document_category FROM type_definitions WHERE id = ?',
        [red['document_type_id']])[0]['document_category']
    assert category == 'red'

    red_line = ds.query('SELECT * FROM receipt_lines WHERE receipt_id = ?',
                        [result['reversal_receipt_id']])[0]
    assert red_line['source_line_id'] == SHIPMENT_LINE_ID
    assert red_line['schedule_id'] is None
    assert float(red_line['qty_received']) == 10.0
    assert float(red_line['qty_rejected']) == 0.0

    # 库存按 receipt:{id}:post 事件键回退：原 RETURN_IN 生成反向事务
    txns = ds.query('SELECT reversal_of_transaction_id FROM inventory_transactions')
    assert len(txns) == 2
    assert any(row['reversal_of_transaction_id'] for row in txns)



@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
