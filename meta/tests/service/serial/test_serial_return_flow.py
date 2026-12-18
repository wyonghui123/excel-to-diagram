# -*- coding: utf-8 -*-
"""销售退货序列校验（spec-serial-domain M3 / T-14~T-18）。

覆盖：shipped→returned 落账与入库事务锚点 / 原发运追溯校验（warn / block）/
非 shipped 拒绝 / return_serial 接受 shipped / 退回后可再次领用发运。
"""

import importlib
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.serial_number_service import (  # noqa: E402
    SerialNumberError,
    SerialNumberService,
)
from meta.tests.receipt_test_doubles import MemDS  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

_MIGRATION = importlib.import_module('meta.migrations.v202__serial_number_model')

_SCHEMA = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY, serial_tracked INTEGER DEFAULT 1,
    require_on_receipt INTEGER DEFAULT 0, require_on_issue INTEGER DEFAULT 0
);
CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT, org_id INTEGER);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY, batch_no TEXT, item_id INTEGER, org_id INTEGER
);
CREATE TABLE receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, receipt_no TEXT, org_id INTEGER,
    inventory_org_id INTEGER, deliver_to_location_id INTEGER,
    actual_arrival_date TEXT, status TEXT
);
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, receipt_id INTEGER, item_id INTEGER,
    qty_received REAL, qty_rejected REAL DEFAULT 0, serial_no TEXT,
    lot_no TEXT, putaway_location_id INTEGER, status TEXT
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY, delivery_no TEXT, ship_from_location_id INTEGER,
    actual_ship_date TEXT, actual_arrival_date TEXT, status TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY, delivery_id INTEGER, item_id INTEGER,
    qty REAL, serial_no TEXT, status TEXT
);
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY, source_event_key TEXT, source_line_id INTEGER
);
"""

ITEM_ID = 900
ORG_ID = 1
LOCATION_ID = 7
ORIGIN_DELIVERY = 1
ORIGIN_LINE = 1
RETURN_DELIVERY = 2
RETURN_LINE = 2


def _db():
    conn = _tds.new_compat_conn()
    conn.executescript(_SCHEMA)
    for _table, ddl in _MIGRATION.TABLES:
        conn.executescript(ddl)
    conn.execute('INSERT INTO orgs (id, code) VALUES (?, ?)', [ORG_ID, 'ORG1'])
    conn.execute(
        'INSERT INTO locations (id, name, org_id) VALUES (?, ?, ?)',
        [LOCATION_ID, 'LOC7', ORG_ID])
    conn.execute('INSERT INTO items (id) VALUES (?)', [ITEM_ID])
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "actual_ship_date, status) VALUES (?, 'DN-ORIG', ?, "
        "'2026-11-01 09:00:00', 'shipped')",
        [ORIGIN_DELIVERY, LOCATION_ID])
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "status) VALUES (?, 'DN-RET', ?, 'staged')",
        [RETURN_DELIVERY, LOCATION_ID])
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, status) '
        "VALUES (?, ?, ?, 1, 'shipped')",
        [ORIGIN_LINE, ORIGIN_DELIVERY, ITEM_ID])
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, status) '
        "VALUES (?, ?, ?, 1, 'open')",
        [RETURN_LINE, RETURN_DELIVERY, ITEM_ID])
    conn.commit()
    return conn


def _add_serial(conn, serial_no='SN-RET-1', status='shipped'):
    conn.execute(
        'INSERT INTO serial_numbers (item_id, org_id, serial_no, usage_status, '
        'quality_status, source_type, current_location_id) '
        "VALUES (?, ?, ?, ?, 'unrestricted', 'received', ?)",
        [ITEM_ID, ORG_ID, serial_no, status,
         LOCATION_ID if status != 'shipped' else None])
    conn.commit()
    return conn.execute('SELECT last_insert_rowid()').fetchone()[0]


def _add_link(conn, doc_id, line_id, serial_id, direction='out'):
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        'serial_id, direction) VALUES (?, ?, ?, ?, ?)',
        ['shipment', doc_id, line_id, serial_id, direction])
    conn.commit()


def _add_inv_txn(conn, txn_id, event_key, line_id, doc_id):
    conn.execute(
        'INSERT INTO inventory_transactions (id, source_event_key, '
        'source_line_id) VALUES (?, ?, ?)', [txn_id, event_key, line_id])
    conn.commit()


def _ship_event(conn, serial_id, doc_id=ORIGIN_DELIVERY, txn_id=100):
    conn.execute(
        'INSERT INTO serial_transactions (serial_id, inventory_transaction_id, '
        "txn_type, txn_date, doc_type, doc_id, line_id, usage_to, created_at) "
        "VALUES (?, ?, 'ship', '2026-11-01 09:00:00', 'shipment', ?, ?, "
        "'shipped', '2026-11-01 09:00:00')",
        [serial_id, txn_id, doc_id, ORIGIN_LINE])
    conn.commit()


def _serial(conn, serial_id):
    return MemDS(conn).query(
        'SELECT * FROM serial_numbers WHERE id = ?', [serial_id])[0]


def _return_events(conn, serial_id):
    return MemDS(conn).query(
        "SELECT * FROM serial_transactions WHERE serial_id = ? "
        "AND txn_type = 'return' ORDER BY id", [serial_id])


def _seed_return_delivery(conn, serial_id):
    _add_link(conn, RETURN_DELIVERY, RETURN_LINE, serial_id)
    _add_inv_txn(conn, 200, 'shipment:2:return', RETURN_LINE, RETURN_DELIVERY)


# ---------------- 登记 / 幂等 ----------------

def test_register_sales_return_marks_returned_and_binds_inbound_txn():
    conn = _db()
    serial_id = _add_serial(conn)
    _add_link(conn, ORIGIN_DELIVERY, ORIGIN_LINE, serial_id)
    _add_inv_txn(conn, 100, 'shipment:1:ship', ORIGIN_LINE, ORIGIN_DELIVERY)
    _ship_event(conn, serial_id)
    _seed_return_delivery(conn, serial_id)

    result = SerialNumberService(MemDS(conn)).register_sales_return(
        RETURN_DELIVERY, {RETURN_LINE: 200})

    assert result == {'delivery_id': RETURN_DELIVERY, 'registered': 1}
    row = _serial(conn, serial_id)
    assert row['usage_status'] == 'returned'
    assert row['current_location_id'] == LOCATION_ID
    events = _return_events(conn, serial_id)
    assert len(events) == 1
    assert events[0]['inventory_transaction_id'] == 200
    assert events[0]['doc_type'] == 'shipment'
    assert events[0]['doc_id'] == RETURN_DELIVERY
    assert events[0]['usage_from'] == 'shipped'
    assert events[0]['usage_to'] == 'returned'

    again = SerialNumberService(MemDS(conn)).register_sales_return(
        RETURN_DELIVERY, {RETURN_LINE: 200})
    assert again['registered'] == 0
    assert len(_return_events(conn, serial_id)) == 1


def test_register_sales_return_falls_back_to_return_event_key():
    conn = _db()
    serial_id = _add_serial(conn)
    _add_link(conn, ORIGIN_DELIVERY, ORIGIN_LINE, serial_id)
    _ship_event(conn, serial_id)
    _seed_return_delivery(conn, serial_id)

    SerialNumberService(MemDS(conn)).register_sales_return(RETURN_DELIVERY)

    assert _return_events(conn, serial_id)[0]['inventory_transaction_id'] == 200


# ---------------- 原发运追溯校验（D5） ----------------

def test_register_sales_return_warns_when_origin_missing_by_default():
    conn = _db()
    serial_id = _add_serial(conn)
    _seed_return_delivery(conn, serial_id)

    result = SerialNumberService(MemDS(conn)).register_sales_return(
        RETURN_DELIVERY, {RETURN_LINE: 200})

    assert result['registered'] == 1
    assert _serial(conn, serial_id)['usage_status'] == 'returned'


def test_register_sales_return_blocks_unknown_origin_in_block_mode(monkeypatch):
    conn = _db()
    serial_id = _add_serial(conn)
    _seed_return_delivery(conn, serial_id)
    service = SerialNumberService(MemDS(conn))
    monkeypatch.setattr(service, '_param',
                        lambda code, org_id: 'block')

    with pytest.raises(SerialNumberError) as exc:
        service.register_sales_return(RETURN_DELIVERY, {RETURN_LINE: 200})

    assert exc.value.rule == 'SERIAL_RETURN_MISMATCH'
    assert _serial(conn, serial_id)['usage_status'] == 'shipped'
    assert _return_events(conn, serial_id) == []


def test_register_sales_return_rejects_non_shipped_serial():
    conn = _db()
    serial_id = _add_serial(conn, status='in_stores')
    _add_link(conn, ORIGIN_DELIVERY, ORIGIN_LINE, serial_id)
    _seed_return_delivery(conn, serial_id)

    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).register_sales_return(
            RETURN_DELIVERY, {RETURN_LINE: 200})

    assert exc.value.rule == 'SERIAL_NOT_AVAILABLE'
    assert _serial(conn, serial_id)['usage_status'] == 'in_stores'


# ---------------- 状态机：退回后可再发运 ----------------

def test_return_serial_accepts_shipped_and_to_stores():
    conn = _db()
    serial_id = _add_serial(conn)
    service = SerialNumberService(MemDS(conn))

    service.return_serial(serial_id, LOCATION_ID, to_stores=True, reason='退货')

    assert _serial(conn, serial_id)['usage_status'] == 'in_stores'
    events = _return_events(conn, serial_id)
    assert [e['usage_to'] for e in events] == ['returned', 'in_stores']


def test_returned_serial_can_be_issued_and_shipped_again():
    conn = _db()
    serial_id = _add_serial(conn, status='returned')
    service = SerialNumberService(MemDS(conn))

    service.change_status(serial_id, 'in_stores', '退货入库')
    service.change_status(serial_id, 'issued', '再次领用')
    service.change_status(serial_id, 'shipped', '再次发运')

    assert _serial(conn, serial_id)['usage_status'] == 'shipped'