# -*- coding: utf-8 -*-
"""装箱预占一致性（FR-005 / Phase B）。

ALLOW_RAW_SQL: 测试替身直接建 inventory_reservations 表造预留；仅豁免本文件。

开关 ENABLE_BATCH_SERIAL_HU_ALIGNMENT 控制整体；仅出库单据
（shipment / transfer_order）携带行上下文时校验预留。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.services.handling_unit_service import HandlingUnitError  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    build_db,
    ds,
    service,
)

_RESERVATION_DDL = """
CREATE TABLE inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_key TEXT,
    org_id INTEGER,
    item_id INTEGER,
    qty_reserved REAL DEFAULT 0,
    qty_fulfilled REAL DEFAULT 0,
    status TEXT DEFAULT 'open',
    demand_object_type TEXT,
    demand_object_id INTEGER,
    demand_line_id INTEGER,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    source_line_id INTEGER,
    batch_id INTEGER,
    location_id INTEGER,
    valid_from TEXT,
    valid_to TEXT,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
)
"""


@pytest.fixture(autouse=True)
def _reset_flags():
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', True)
    yield
    clear_cache()


def _prepare(conn):
    add_item(conn)
    ds(conn).execute(_RESERVATION_DDL)


def _reservation(conn, qty=10, fulfilled=0, item_id=900, batch_id=None,
                 location_id=7, status='open', line_id=1,
                 doc_type='shipment', doc_id=1):
    ds(conn).execute(
        'INSERT INTO inventory_reservations (org_id, item_id, qty_reserved, '
        'qty_fulfilled, status, source_doc_type, source_doc_id, source_line_id, '
        'batch_id, location_id) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [item_id, qty, fulfilled, status, doc_type, doc_id, line_id,
         batch_id, location_id])


def _open_hu(conn):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-R1', 'org_id': 1, 'location_id': 7})
    return svc, hu['id']


def _doc(doc_type='shipment'):
    return {'doc_type': doc_type, 'doc_id': 1, 'line_id': 1}


def _exceptions(conn):
    return [(row['error_code'], row['stage']) for row in ds(conn).query(
        'SELECT error_code, stage FROM hu_exceptions ORDER BY id')]


def _patch_param(monkeypatch, svc, overrides):
    def fake(code, default, org_id=None):
        return overrides.get(code, default)
    monkeypatch.setattr(svc, '_param', fake)


def test_reservation_sufficient_passes():
    conn = build_db()
    _prepare(conn)
    _reservation(conn, qty=10)
    svc, hu_id = _open_hu(conn)
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    assert _exceptions(conn) == []


def test_missing_reservation_warns_by_default():
    conn = build_db()
    _prepare(conn)
    svc, hu_id = _open_hu(conn)
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    assert ('RESERVATION_MISSING', 'pack') in _exceptions(conn)


def test_insufficient_reservation_warn_continues():
    conn = build_db()
    _prepare(conn)
    _reservation(conn, qty=2)
    svc, hu_id = _open_hu(conn)
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    assert ('RESERVATION_INSUFFICIENT', 'pack') in _exceptions(conn)


def test_insufficient_reservation_block_raises(monkeypatch):
    conn = build_db()
    _prepare(conn)
    _reservation(conn, qty=2)
    svc, hu_id = _open_hu(conn)
    _patch_param(monkeypatch, svc, {'hu.pack.reservation_mode': 'block'})
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    assert exc.value.rule == 'HU_RESERVATION_INSUFFICIENT'


def test_consume_false_keeps_reservation(monkeypatch):
    conn = build_db()
    _prepare(conn)
    _reservation(conn, qty=10)
    svc, hu_id = _open_hu(conn)
    _patch_param(monkeypatch, svc, {'hu.pack.reservation_consume': 'false'})
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    rows = ds(conn).query(
        'SELECT qty_fulfilled FROM inventory_reservations ORDER BY id')
    assert float(rows[0]['qty_fulfilled']) == 0.0


def test_consume_true_fulfills_reservation(monkeypatch):
    conn = build_db()
    _prepare(conn)
    _reservation(conn, qty=10)
    svc, hu_id = _open_hu(conn)
    _patch_param(monkeypatch, svc, {'hu.pack.reservation_consume': 'true'})
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    rows = ds(conn).query(
        'SELECT qty_fulfilled FROM inventory_reservations ORDER BY id')
    assert float(rows[0]['qty_fulfilled']) == pytest.approx(3.0)


def test_receipt_doc_skips_reservation_check():
    conn = build_db()
    _prepare(conn)
    svc, hu_id = _open_hu(conn)
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc('receipt'))
    assert _exceptions(conn) == []


def test_mode_off_skips_check(monkeypatch):
    conn = build_db()
    _prepare(conn)
    svc, hu_id = _open_hu(conn)
    _patch_param(monkeypatch, svc, {'hu.pack.reservation_mode': 'off'})
    svc.pack(hu_id, [{'item_id': 900, 'qty': 3}], _doc())
    assert _exceptions(conn) == []