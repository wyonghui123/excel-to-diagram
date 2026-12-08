# -*- coding: utf-8 -*-
"""HU 容器一致性：余额巡检 + 装箱预占 + 延后录序列（FR-005/006/010）。

合并自 test_hu_balance_patrol / test_hu_pack_reservation / test_hu_serial_pending。
三者均为 unit 标记、autouse 需开启 HARDENING + BATCH_SERIAL_HU_ALIGNMENT。

ALLOW_RAW_SQL: 测试替身直接建 inventory_balances / inventory_reservations，
并置 items.serial_tracked、查询序列行；仅豁免本文件。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.services.handling_unit_service import HandlingUnitError  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)

_BALANCE_DDL = """
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER,
    location_id INTEGER,
    item_id INTEGER,
    batch_id INTEGER DEFAULT 0,
    stock_status TEXT DEFAULT 'unrestricted',
    qty_on_hand REAL DEFAULT 0
)
"""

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


# ---------------------------------------------------------------------------
# 余额巡检（原 test_hu_balance_patrol.py）
# ---------------------------------------------------------------------------

def _sealed_hu(conn, qty=10, location_id=7, hu_no='HU-B1'):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': hu_no, 'org_id': 1,
                        'location_id': location_id})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': qty}])
    svc.seal(hu['id'])
    return svc, hu['id']


def _balance(conn, qty=10, location_id=7, item_id=900, batch_id=0):
    ds(conn).execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand) VALUES (1, ?, ?, ?, ?)',
        [location_id, item_id, batch_id, qty])


def _drift_exceptions(conn):
    return ds(conn).query(
        "SELECT id FROM hu_exceptions WHERE error_code = 'BALANCE_HU_DRIFT' "
        "AND stage = 'patrol'")


def test_consistent_returns_no_drift():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    _balance(conn, qty=10)
    svc, _hu_id = _sealed_hu(conn)
    result = svc.check_hu_balance_consistency(1)
    assert result['checked'] == 1
    assert result['drifts'] == []
    assert _drift_exceptions(conn) == []


def test_balance_moved_elsewhere_reports_drift():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    _balance(conn, qty=10, location_id=8)
    svc, _hu_id = _sealed_hu(conn)
    result = svc.check_hu_balance_consistency(1)
    assert len(result['drifts']) == 1
    drift = result['drifts'][0]
    assert drift['location_id'] == 7
    assert drift['hu_qty'] == pytest.approx(10.0)
    assert drift['balance_qty'] == pytest.approx(0.0)
    assert len(_drift_exceptions(conn)) == 1


def test_repeated_run_is_idempotent():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    _balance(conn, qty=10, location_id=8)
    svc, _hu_id = _sealed_hu(conn)
    svc.check_hu_balance_consistency(1)
    svc.check_hu_balance_consistency(1)
    assert len(_drift_exceptions(conn)) == 1


def test_open_hu_not_counted():
    conn = build_db()
    add_item(conn)
    ds(conn).execute(_BALANCE_DDL)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-OPEN', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 10}])
    result = svc.check_hu_balance_consistency(1)
    assert result['checked'] == 0
    assert result['drifts'] == []


# ---------------------------------------------------------------------------
# 装箱预占（原 test_hu_pack_reservation.py）
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# 延后录序列（原 test_hu_serial_pending.py）
# ---------------------------------------------------------------------------

def _serial_item(conn):
    add_item(conn)
    ds(conn).execute('UPDATE items SET serial_tracked = 1 WHERE id = 900')


def _patch_mode(svc, monkeypatch, mode):
    original = svc._param

    def fake(code, default, org_id=None):
        if code == 'hu.serial.capture_mode':
            return mode
        return original(code, default, org_id=org_id)

    monkeypatch.setattr(svc, '_param', fake)


def _open_hu_with_pending(conn, qty=3):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': qty}])
    return svc, hu['id']


def _status(conn, hu_id):
    return ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?', [hu_id])[0]['status']


def _event_count(conn):
    return ds(conn).query(
        'SELECT COUNT(*) AS n FROM hu_transactions')[0]['n']


def test_at_ship_pack_marks_pending(monkeypatch):
    conn = build_db()
    _serial_item(conn)
    svc = service(conn)
    _patch_mode(svc, monkeypatch, 'at_ship')
    hu = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 3}])

    rows = svc._pending_serial_rows(svc._get_hu(hu['id']))
    assert len(rows) == 1
    assert float(rows[0]['qty']) == 3.0
    assert rows[0].get('serial_id') in (None, '')
    assert svc.seal_check(hu['id'])['serial_pending'] == 3.0


def test_at_ship_ship_blocks_when_pending(monkeypatch):
    conn = build_db()
    _serial_item(conn)
    svc = service(conn)
    _patch_mode(svc, monkeypatch, 'at_ship')
    hu = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 2}])
    svc.seal(hu['id'])
    events = _event_count(conn)

    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_hu(hu['id'])

    assert exc.value.rule == 'HU_SERIAL_PENDING'
    assert _status(conn, hu['id']) == 'sealed'
    assert _event_count(conn) == events


def test_assign_serials_then_ship_passes(monkeypatch):
    conn = build_db()
    _serial_item(conn)
    svc = service(conn)
    _patch_mode(svc, monkeypatch, 'at_ship')
    hu = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 3}])
    serial_ids = [
        add_serial(conn, 'SN-A', item_id=900),
        add_serial(conn, 'SN-B', item_id=900),
        add_serial(conn, 'SN-C', item_id=900),
    ]

    result = svc.assign_serials(
        hu['id'], [{'item_id': 900, 'serial_id': sid} for sid in serial_ids])

    assert result['assigned'] == 3
    assert result['pending'] == 0
    svc.seal(hu['id'])
    shipped = svc.ship_hu(hu['id'])
    assert shipped['shipped_serials'] == 3


def test_at_pack_default_does_not_block(monkeypatch):
    conn = build_db()
    _serial_item(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-D', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 2}])

    assert svc.seal_check(hu['id'])['serial_pending'] == 0
    svc.seal(hu['id'])
    assert svc.ship_hu(hu['id'])['shipped_serials'] == 0


def test_flag_off_does_not_block(monkeypatch):
    conn = build_db()
    _serial_item(conn)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)
    svc = service(conn)
    _patch_mode(svc, monkeypatch, 'at_ship')
    hu = svc.create_hu({'hu_no': 'HU-OFF', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'qty': 2}])

    assert svc.seal_check(hu['id'])['serial_pending'] == 0
    svc.seal(hu['id'])
    assert svc.ship_hu(hu['id'])['shipped_serials'] == 0