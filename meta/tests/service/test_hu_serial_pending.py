# -*- coding: utf-8 -*-
"""FR-010 延后录序列（at_ship）。

pending 为派生态：序列管控物料的 material 行且 serial_id 为空、qty>0。
覆盖：at_ship 记待补 → 发运阻断 → 补齐放行；at_pack 默认与开关关闭回归。

ALLOW_RAW_SQL: 测试替身直接置 items.serial_tracked 与查询序列行；仅豁免本文件。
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


@pytest.fixture(autouse=True)
def _reset_flags():
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', True)
    yield
    clear_cache()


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