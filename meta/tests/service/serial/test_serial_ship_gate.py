# -*- coding: utf-8 -*-
"""发运序列门禁验收（spec §7.7 M1 / T-09 ~ T-13）。

覆盖:
  R1 零号发运门禁：block 阻断 / warn 放行
  R2 库位一致性：strict=1 阻断，默认仅告警
  R3 批次一致性：不一致一律阻断
  R4 状态收敛：issued 默认禁发，参数放行后可发
  R5 SN 数量守恒：发运确认 SN 数 ≠ 发运数量阻断（验收 67）
"""

import importlib
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.asset_rule_params import (  # noqa: E402
    PARAM_SERIAL_ALLOW_ISSUED_OUTBOUND,
    PARAM_SERIAL_BLANK_ISSUE_MODE,
    PARAM_SERIAL_STRICT_LOCATION,
    typed_default,
)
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
_OTHER_LOCATION_ID = 8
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
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_no TEXT,
    ship_from_location_id INTEGER, actual_ship_date TEXT, status TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER, item_id INTEGER,
    qty REAL, serial_no TEXT, batch_id INTEGER, status TEXT
);
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_event_key TEXT, source_line_id INTEGER,
    source_doc_type TEXT, source_doc_id INTEGER,
    location_id INTEGER, batch_id INTEGER
);
"""


def _db(require_on_issue=0, qty=1.0, line_batch_id=None):
    conn = _tds.new_compat_conn()
    conn.executescript(_SCHEMA)
    for _table, ddl in _MIGRATION.TABLES:
        conn.executescript(ddl)
    conn.execute('INSERT INTO orgs (id, code) VALUES (1, ?)', ['ORG1'])
    conn.execute(
        'INSERT INTO locations (id, name, org_id) VALUES (?, ?, ?)',
        [_LOCATION_ID, 'LOC7', _ORG_ID])
    conn.execute(
        'INSERT INTO items (id, serial_tracked, require_on_issue) '
        'VALUES (?, 1, ?)', [_ITEM_ID, require_on_issue])
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        'actual_ship_date, status) VALUES (?, ?, ?, ?, ?)',
        [_SHIPMENT_ID, 'DN-0001', _LOCATION_ID, '2026-12-01 10:00:00',
         'staged'])
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, batch_id, '
        'status) VALUES (?, ?, ?, ?, ?, ?)',
        [_LINE_ID, _SHIPMENT_ID, _ITEM_ID, qty, line_batch_id, 'staged'])
    conn.commit()
    return conn


def _add_serial(conn, serial_no, status='in_stores', location_id=_LOCATION_ID,
                batch_id=None):
    conn.execute(
        'INSERT INTO serial_numbers (item_id, org_id, serial_no, usage_status, '
        'quality_status, source_type, current_location_id, batch_id) '
        "VALUES (?, ?, ?, ?, 'unrestricted', 'received', ?, ?)",
        [_ITEM_ID, _ORG_ID, serial_no, status, location_id, batch_id])
    serial_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, '
        'serial_id, direction) VALUES (?, ?, ?, ?, ?)',
        ['shipment', _SHIPMENT_ID, _LINE_ID, serial_id, 'out'])
    conn.commit()
    return serial_id


def _add_inv_txn(conn, txn_id=100, location_id=_LOCATION_ID, batch_id=None):
    conn.execute(
        'INSERT INTO inventory_transactions (id, source_event_key, '
        'source_line_id, source_doc_type, source_doc_id, location_id, batch_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [txn_id, 'shipment:%s:ship' % _SHIPMENT_ID, _LINE_ID, 'shipment',
         _SHIPMENT_ID, location_id, batch_id])
    conn.commit()


def _fake_param(overrides):
    def _param(self, code, org_id):
        if code in overrides:
            return overrides[code]
        return typed_default(code)
    return _param


# ------------------------------------------------------------ R1 零号门禁

def test_blank_issue_blocked_by_default():
    conn = _db(require_on_issue=1, qty=2.0)
    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).precheck_shipment(_SHIPMENT_ID)
    assert exc.value.rule == 'SERIAL_BLANK_ISSUE_BLOCKED'


def test_blank_issue_warn_mode_passes(monkeypatch):
    conn = _db(require_on_issue=1, qty=2.0)
    monkeypatch.setattr(
        SerialNumberService, '_param',
        _fake_param({PARAM_SERIAL_BLANK_ISSUE_MODE: 'warn'}))
    SerialNumberService(MemDS(conn)).precheck_shipment(_SHIPMENT_ID)


# ------------------------------------------------------------ R2 库位

def test_location_mismatch_blocked_in_strict_mode(monkeypatch):
    conn = _db()
    _add_serial(conn, 'SN-L1', location_id=_OTHER_LOCATION_ID)
    _add_inv_txn(conn, location_id=_LOCATION_ID)
    monkeypatch.setattr(
        SerialNumberService, '_param',
        _fake_param({PARAM_SERIAL_STRICT_LOCATION: True}))
    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).register_shipment(
            _SHIPMENT_ID, {_LINE_ID: 100})
    assert exc.value.rule == 'SERIAL_LOCATION_MISMATCH'


def test_location_mismatch_only_warns_by_default():
    conn = _db()
    serial_id = _add_serial(conn, 'SN-L2', location_id=_OTHER_LOCATION_ID)
    _add_inv_txn(conn, location_id=_LOCATION_ID)
    SerialNumberService(MemDS(conn)).register_shipment(
        _SHIPMENT_ID, {_LINE_ID: 100})
    serial = MemDS(conn).query(
        'SELECT usage_status FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial['usage_status'] == 'shipped'


# ------------------------------------------------------------ R3 批次

def test_batch_mismatch_blocked():
    conn = _db()
    _add_serial(conn, 'SN-B1', batch_id=11)
    _add_inv_txn(conn, batch_id=12)
    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).register_shipment(
            _SHIPMENT_ID, {_LINE_ID: 100})
    assert exc.value.rule == 'SERIAL_BATCH_MISMATCH'


# ------------------------------------------------------------ R4 状态收敛

def test_issued_serial_blocked_by_default():
    conn = _db()
    _add_serial(conn, 'SN-S1', status='issued')
    _add_inv_txn(conn)
    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).register_shipment(
            _SHIPMENT_ID, {_LINE_ID: 100})
    assert exc.value.rule == 'SERIAL_NOT_AVAILABLE'


def test_issued_serial_allowed_when_parameter_on(monkeypatch):
    conn = _db()
    serial_id = _add_serial(conn, 'SN-S2', status='issued')
    _add_inv_txn(conn)
    monkeypatch.setattr(
        SerialNumberService, '_param',
        _fake_param({PARAM_SERIAL_ALLOW_ISSUED_OUTBOUND: True}))
    SerialNumberService(MemDS(conn)).register_shipment(
        _SHIPMENT_ID, {_LINE_ID: 100})
    serial = MemDS(conn).query(
        'SELECT usage_status FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial['usage_status'] == 'shipped'


# ------------------------------------------------------------ R5 SN 数量守恒

def test_serial_count_mismatch_blocked():
    """验收 67：发运数量 2 但只录 1 个 SN → 拒绝发运（不允许缺号过账）。"""
    conn = _db(require_on_issue=1, qty=2.0)
    _add_serial(conn, 'SN-C1')
    with pytest.raises(SerialNumberError) as exc:
        SerialNumberService(MemDS(conn)).register_shipment(
            _SHIPMENT_ID, {_LINE_ID: 100})
    assert exc.value.rule == 'SERIAL_ISSUE_COUNT_MISMATCH'


def test_serial_count_equal_passes():
    """验收 67：SN 数 = 发运数量时正常过账，全部号置 shipped。"""
    conn = _db(require_on_issue=1, qty=2.0)
    first = _add_serial(conn, 'SN-C2')
    second = _add_serial(conn, 'SN-C3')
    _add_inv_txn(conn)
    registered = SerialNumberService(MemDS(conn)).register_shipment(
        _SHIPMENT_ID, {_LINE_ID: 100})
    assert registered['registered'] == 2
    rows = MemDS(conn).query(
        'SELECT usage_status FROM serial_numbers WHERE id IN (?, ?)',
        [first, second])
    assert [row['usage_status'] for row in rows] == ['shipped', 'shipped']