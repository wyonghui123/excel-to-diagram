# -*- coding: utf-8 -*-
"""发运内容匹配（PR-3 / FR-003）。

ALLOW_RAW_SQL: 测试替身直接造假交货单与批次行；仅豁免本文件。

开关 ENABLE_BATCH_SERIAL_HU_ALIGNMENT 默认关闭；关闭态不校验内容，
开启态按 item / batch / qty / 行外物料逐项校验，失败按
hu.ship.content_match_mode（默认 block）抛错或入队 SHIP_CONTENT_MISMATCH。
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


@pytest.fixture(autouse=True)
def _reset_flags():
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)
    yield
    clear_cache()


def _enable(on=True):
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', on)


def _force_param(monkeypatch, svc, code, value):
    original = svc._param

    def fake(param_code, default, org_id=None):
        if param_code == code:
            return value
        return original(param_code, default, org_id=org_id)

    monkeypatch.setattr(svc, '_param', fake)


def _batch(conn, batch_id=1, batch_no='LOT-1', item_id=900, org_id=1):
    ds(conn).execute(
        'INSERT INTO batches (id, batch_no, item_id, org_id) '
        'VALUES (?, ?, ?, ?)', [batch_id, batch_no, item_id, org_id])


def _sealed_hu(conn, content):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-S', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], content)
    svc.seal(hu['id'])
    return svc, hu['id']


def _exceptions(conn):
    return [(row['error_code'], row['stage']) for row in ds(conn).query(
        'SELECT error_code, stage FROM hu_exceptions ORDER BY id')]


def _status(conn, hu_id):
    return ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?', [hu_id])[0]['status']


def _event_count(conn):
    return ds(conn).query(
        'SELECT COUNT(*) AS total FROM hu_transactions')[0]['total']


def _ship(svc, hu_id, contexts=None):
    return svc.ship_hu(hu_id, None, None, line_contexts=contexts)


# ----------------------------------------------------------------------
# 关闭态：不做内容校验（零侵入）
# ----------------------------------------------------------------------
def test_flag_off_skips_content_validation():
    conn = build_db()
    add_item(conn)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 901, 'qty': 9}])

    assert result['status'] == 'shipped'
    assert _exceptions(conn) == []


# ----------------------------------------------------------------------
# 开启态：block 抛错，且状态 / 事件不变
# ----------------------------------------------------------------------
def test_item_mismatch_blocks_and_keeps_state():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])
    events = _event_count(conn)

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 901, 'qty': 2}])

    assert exc.value.rule == 'HU_SHIP_CONTENT_MISMATCH'
    assert _status(conn, hu_id) == 'sealed'
    assert _event_count(conn) == events


def test_batch_mismatch_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, batch_id=1, batch_no='LOT-1')
    _batch(conn, batch_id=2, batch_no='LOT-2')
    svc, hu_id = _sealed_hu(
        conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'batch_id': 2,
                            'qty': 2}])

    assert exc.value.rule == 'HU_SHIP_BATCH_MISMATCH'
    assert _status(conn, hu_id) == 'sealed'


def test_qty_mismatch_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 5}])

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 4}])

    assert exc.value.rule == 'HU_SHIP_QTY_MISMATCH'
    assert _status(conn, hu_id) == 'sealed'


def test_material_outside_lines_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(
        conn, [{'item_id': 900, 'qty': 5}, {'item_id': 901, 'qty': 1}])

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 5}])

    assert exc.value.rule == 'HU_SHIP_CONTENT_MISMATCH'


# ----------------------------------------------------------------------
# 开启态：warn 入队；容差；多行拆批次；无批次基准
# ----------------------------------------------------------------------
def test_qty_mismatch_warn_enqueues_and_ships(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 5}])
    _force_param(monkeypatch, svc, 'hu.ship.content_match_mode', 'warn')

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 4}])

    assert result['status'] == 'shipped'
    assert ('SHIP_CONTENT_MISMATCH', 'ship') in _exceptions(conn)


def test_tolerance_pct_allows_small_diff(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 10}])
    _force_param(monkeypatch, svc, 'hu.ship.qty_tolerance_pct', 20)

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 9}])

    assert result['status'] == 'shipped'


def test_two_lines_cover_two_batches():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, batch_id=1, batch_no='LOT-1')
    _batch(conn, batch_id=2, batch_no='LOT-2')
    svc, hu_id = _sealed_hu(conn, [
        {'item_id': 900, 'batch_id': 1, 'qty': 5},
        {'item_id': 900, 'batch_id': 2, 'qty': 5}])

    result = _ship(svc, hu_id, [
        {'line_id': 1, 'item_id': 900, 'batch_id': 1, 'qty': 5},
        {'line_id': 2, 'item_id': 900, 'batch_id': 2, 'qty': 5}])

    assert result['status'] == 'shipped'


def test_line_without_batch_compares_item_total_and_warns():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 2}])

    assert result['status'] == 'shipped'
    assert ('SHIP_CONTENT_MISMATCH', 'ship') in _exceptions(conn)


# ----------------------------------------------------------------------
# 单据接线：交货行 → 发运内容
# ----------------------------------------------------------------------
def test_ship_shipment_builds_context_from_lines():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, _hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])
    ds(conn).execute(
        "INSERT INTO shipments (id, delivery_no, ship_from_location_id, status) "
        "VALUES (1, 'DN-1', 7, 'confirmed')")
    ds(conn).execute(
        "INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, "
        "status) VALUES (1, 1, 900, 2, 'HU-S', 'confirmed')")

    result = svc.ship_shipment(1)

    assert result['shipped'] == 1