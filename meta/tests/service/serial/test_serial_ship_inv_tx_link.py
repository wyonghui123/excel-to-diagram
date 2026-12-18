# -*- coding: utf-8 -*-
"""发运序列事件 ↔ 库存事务锚点验收（spec §7.7 M0 / T-01 ~ T-06）。

覆盖:
  1. 正常发运：ship 事件写入真实 inventory_transaction_id
  2. 直调兜底：未传 txns 时按 event_key 补锚
  3. 在途发运：`shipment:<id>:transit:ship` 兜底补锚
  4. 幂等重入：重复登记不重复写 ship 事件
  5. 缺锚点冲销：抛 SERIAL_REVERSE_TXN_MISSING
  6. 批量冲销：单条缺锚点不被吞，失败前已回退的事务仍生效
"""

import importlib
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.reversal_primitives import serial_reverse_by_txn  # noqa: E402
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

_ORG_ID = 1
_LOCATION_ID = 7
_ITEM_ID = 900
_SHIPMENT_ID = 1
_LINE_ID = 1

_SCHEMA = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    serial_tracked INTEGER DEFAULT 1,
    require_on_receipt INTEGER DEFAULT 0,
    require_on_issue INTEGER DEFAULT 0
);
CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT, org_id INTEGER);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY, batch_no TEXT, item_id INTEGER, org_id INTEGER
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_no TEXT,
    ship_from_location_id INTEGER, actual_ship_date TEXT, status TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER, item_id INTEGER,
    qty REAL, serial_no TEXT, status TEXT
);
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_event_key TEXT,
    source_line_id INTEGER,
    source_doc_type TEXT,
    source_doc_id INTEGER
);
"""


def _db():
    conn = _tds.new_compat_conn()
    conn.executescript(_SCHEMA)
    for _table, ddl in _MIGRATION.TABLES:
        conn.executescript(ddl)
    conn.execute('INSERT INTO orgs (id, code) VALUES (1, ?)', ['ORG1'])
    conn.execute(
        'INSERT INTO locations (id, name, org_id) VALUES (?, ?, ?)',
        [_LOCATION_ID, 'LOC7', _ORG_ID])
    conn.execute(
        'INSERT INTO items (id, serial_tracked) VALUES (?, 1)', [_ITEM_ID])
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        'actual_ship_date, status) VALUES (?, ?, ?, ?, ?)',
        [_SHIPMENT_ID, 'DN-0001', _LOCATION_ID, '2026-12-01 10:00:00',
         'staged'])
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, status) '
        'VALUES (?, ?, ?, 1, ?)',
        [_LINE_ID, _SHIPMENT_ID, _ITEM_ID, 'staged'])
    conn.commit()
    return conn


def _add_serial(conn, serial_no, status='in_stores'):
    conn.execute(
        'INSERT INTO serial_numbers (item_id, org_id, serial_no, usage_status, '
        'quality_status, source_type, current_location_id) '
        "VALUES (?, ?, ?, ?, 'unrestricted', 'received', ?)",
        [_ITEM_ID, _ORG_ID, serial_no, status, _LOCATION_ID])
    serial_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        'serial_id, direction) VALUES (?, ?, ?, ?, ?)',
        ['shipment', _SHIPMENT_ID, _LINE_ID, serial_id, 'out'])
    conn.commit()
    return serial_id


def _add_inv_txn(conn, txn_id, event_key, line_id=_LINE_ID):
    conn.execute(
        'INSERT INTO inventory_transactions (id, source_event_key, '
        'source_line_id, source_doc_type, source_doc_id) '
        'VALUES (?, ?, ?, ?, ?)',
        [txn_id, event_key, line_id, 'shipment', _SHIPMENT_ID])
    conn.commit()


def _ship_events(conn, serial_id):
    return MemDS(conn).query(
        'SELECT * FROM serial_transactions WHERE serial_id = ? '
        'AND txn_type = ? ORDER BY id', [serial_id, 'ship'])


# ------------------------------------------------------------ 1. 正常绑定

def test_register_shipment_binds_inventory_transaction_id():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-001')
    _add_inv_txn(conn, 100, 'shipment:%s:ship' % _SHIPMENT_ID)

    SerialNumberService(MemDS(conn)).register_shipment(
        _SHIPMENT_ID, {_LINE_ID: 100})

    events = _ship_events(conn, serial_id)
    assert len(events) == 1
    assert events[0]['inventory_transaction_id'] == 100
    serial = MemDS(conn).query(
        'SELECT * FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial['usage_status'] == 'shipped'
    assert serial['current_location_id'] is None


# ------------------------------------------------------------ 2. 直调兜底

def test_register_shipment_falls_back_to_event_key():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-002')
    _add_inv_txn(conn, 101, 'shipment:%s:ship' % _SHIPMENT_ID)

    SerialNumberService(MemDS(conn)).register_shipment(_SHIPMENT_ID)

    events = _ship_events(conn, serial_id)
    assert len(events) == 1
    assert events[0]['inventory_transaction_id'] == 101


# ------------------------------------------------------------ 3. 在途绑定

def test_register_shipment_falls_back_to_transit_event_key():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-003')
    _add_inv_txn(conn, 102, 'shipment:%s:transit:ship' % _SHIPMENT_ID)

    SerialNumberService(MemDS(conn)).register_shipment(_SHIPMENT_ID)

    events = _ship_events(conn, serial_id)
    assert len(events) == 1
    assert events[0]['inventory_transaction_id'] == 102


# ------------------------------------------------------------ 4. 幂等重入

def test_register_shipment_is_idempotent_on_reentry():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-004')
    _add_inv_txn(conn, 103, 'shipment:%s:ship' % _SHIPMENT_ID)
    service = SerialNumberService(MemDS(conn))

    service.register_shipment(_SHIPMENT_ID, {_LINE_ID: 103})
    service.register_shipment(_SHIPMENT_ID, {_LINE_ID: 103})

    events = _ship_events(conn, serial_id)
    assert len(events) == 1
    assert events[0]['inventory_transaction_id'] == 103


# ------------------------------------------------------------ 5. 缺锚点报错

def test_reverse_serial_event_raises_when_anchor_missing():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-005', status='shipped')
    _add_inv_txn(conn, 104, 'shipment:%s:ship' % _SHIPMENT_ID)
    MemDS(conn).execute(
        'INSERT INTO serial_transactions (serial_id, inventory_transaction_id, '
        'txn_type, txn_date, location_from_id, usage_from, usage_to, doc_type, '
        'doc_id, line_id) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)',
        [serial_id, 'ship', '2026-12-01 10:00:00', _LOCATION_ID, 'in_stores',
         'shipped', 'shipment', _SHIPMENT_ID, _LINE_ID])

    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).reverse_serial_event(104)
    assert exc.value.rule == 'SERIAL_REVERSE_TXN_MISSING'


# ------------------------------------------------------------ 6. 批量不吞

def test_batch_reverse_not_silently_swallowed():
    conn = _db()
    good_id = _add_serial(conn, 'SN-006', status='shipped')
    bad_id = _add_serial(conn, 'SN-007', status='shipped')
    _add_inv_txn(conn, 105, 'shipment:%s:ship' % _SHIPMENT_ID)
    _add_inv_txn(conn, 106, 'shipment:%s:ship' % _SHIPMENT_ID)
    MemDS(conn).execute(
        'INSERT INTO serial_transactions (serial_id, inventory_transaction_id, '
        'txn_type, txn_date, location_from_id, usage_from, usage_to, doc_type, '
        'doc_id, line_id) VALUES (?, 105, ?, ?, ?, ?, ?, ?, ?, ?)',
        [good_id, 'ship', '2026-12-01 10:00:00', _LOCATION_ID, 'in_stores',
         'shipped', 'shipment', _SHIPMENT_ID, _LINE_ID])
    MemDS(conn).execute(
        'INSERT INTO serial_transactions (serial_id, inventory_transaction_id, '
        'txn_type, txn_date, location_from_id, usage_from, usage_to, doc_type, '
        'doc_id, line_id) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)',
        [bad_id, 'ship', '2026-12-01 10:00:00', _LOCATION_ID, 'in_stores',
         'shipped', 'shipment', _SHIPMENT_ID, _LINE_ID])

    with pytest.raises(SerialNumberError) as exc:
        serial_reverse_by_txn(
            MemDS(conn), {'txn_ids': [105, 106]}, None)
    assert exc.value.rule == 'SERIAL_REVERSE_TXN_MISSING'

    good = MemDS(conn).query(
        'SELECT * FROM serial_numbers WHERE id = ?', [good_id])[0]
    assert good['usage_status'] == 'in_stores'
    assert good['current_location_id'] == _LOCATION_ID