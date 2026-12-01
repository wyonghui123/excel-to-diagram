# -*- coding: utf-8 -*-
"""包装质量 / 效期 / 批次终态门槛（PR-3 / FR-004）。

ALLOW_RAW_SQL: 测试替身直接造批次状态与序列质量；仅豁免本文件。

阶段矩阵（spec §4 FR-004）：
  · 批次质量 blocked：pack warn / seal block / ship block；
  · 批次过期：pack warn / seal warn / ship block；
  · 批次终态 closed：pack 放行 / seal warn / ship warn；
  · 序列质量非 unrestricted：pack warn / seal block / ship block。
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
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)
    yield
    clear_cache()


def _enable(on=True):
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', on)


def _prepare_batches(conn):
    for ddl in (
            "ALTER TABLE batches ADD COLUMN quality_status TEXT "
            "DEFAULT 'unrestricted'",
            'ALTER TABLE batches ADD COLUMN expiry_date TEXT',
            "ALTER TABLE batches ADD COLUMN status TEXT DEFAULT 'planned'"):
        ds(conn).execute(ddl)


def _batch(conn, batch_id=1, batch_no='LOT-1', quality=None, expiry=None,
           status=None):
    _prepare_batches(conn)
    ds(conn).execute(
        'INSERT INTO batches (id, batch_no, item_id, org_id, quality_status, '
        'expiry_date, status) VALUES (?, ?, 900, 1, COALESCE(?, '
        "'unrestricted'), ?, COALESCE(?, 'planned'))",
        [batch_id, batch_no, quality, expiry, status])


def _open_hu(conn, content, hu_no='HU-Q'):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': hu_no, 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], content)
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


# ----------------------------------------------------------------------
# 批次质量 blocked
# ----------------------------------------------------------------------
def test_pack_blocked_batch_warns_only():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, quality='blocked')

    _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])

    assert ('BATCH_QUALITY_BLOCKED', 'seal') in _exceptions(conn)


def test_seal_blocked_batch_raises_without_events():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, quality='blocked')
    svc, hu_id = _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])
    events = _event_count(conn)

    with pytest.raises(HandlingUnitError) as exc:
        svc.seal(hu_id)

    assert exc.value.rule == 'HU_BATCH_QUALITY_BLOCKED'
    assert _status(conn, hu_id) == 'open'
    assert _event_count(conn) == events


def test_ship_blocked_batch_raises_and_keeps_sealed():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, quality='blocked')
    svc, hu_id = _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])
    ds(conn).execute(
        "UPDATE batches SET quality_status = 'unrestricted' WHERE id = 1")
    svc.seal(hu_id)
    ds(conn).execute(
        "UPDATE batches SET quality_status = 'blocked' WHERE id = 1")
    events = _event_count(conn)

    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_hu(hu_id)

    assert exc.value.rule == 'HU_BATCH_QUALITY_BLOCKED'
    assert _status(conn, hu_id) == 'sealed'
    assert _event_count(conn) == events


# ----------------------------------------------------------------------
# 批次效期
# ----------------------------------------------------------------------
def test_expired_batch_warns_at_seal_but_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, expiry='2000-01-01')
    svc, hu_id = _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])

    svc.seal(hu_id)
    assert ('BATCH_EXPIRED', 'ship') in _exceptions(conn)

    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_hu(hu_id)

    assert exc.value.rule == 'HU_BATCH_EXPIRED'
    assert _status(conn, hu_id) == 'sealed'


# ----------------------------------------------------------------------
# 批次终态 closed
# ----------------------------------------------------------------------
def test_closed_batch_warns_at_seal_and_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, status='closed')
    svc, hu_id = _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])

    svc.seal(hu_id)
    result = svc.ship_hu(hu_id)

    assert result['status'] == 'shipped'
    assert ('BATCH_TERMINAL', 'seal') in _exceptions(conn)


# ----------------------------------------------------------------------
# 序列质量
# ----------------------------------------------------------------------
def test_pack_blocked_serial_warns_seal_blocks():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    ds(conn).execute(
        "UPDATE serial_numbers SET quality_status = 'blocked' WHERE id = ?",
        [serial_id])
    _enable(True)
    svc, hu_id = _open_hu(conn, [{'serial_id': serial_id}])

    assert ('SERIAL_QUALITY_BLOCKED', 'seal') in _exceptions(conn)
    with pytest.raises(HandlingUnitError) as exc:
        svc.seal(hu_id)

    assert exc.value.rule == 'HU_SERIAL_QUALITY_BLOCKED'
    assert _status(conn, hu_id) == 'open'


def test_ship_blocked_serial_raises():
    conn = build_db()
    add_item(conn)
    _enable(True)
    serial_id = add_serial(conn)
    svc, hu_id = _open_hu(conn, [{'serial_id': serial_id}])
    svc.seal(hu_id)
    ds(conn).execute(
        "UPDATE serial_numbers SET quality_status = 'blocked' WHERE id = ?",
        [serial_id])

    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_hu(hu_id)

    assert exc.value.rule == 'HU_SERIAL_QUALITY_BLOCKED'
    assert _status(conn, hu_id) == 'sealed'


# ----------------------------------------------------------------------
# replay 旁路 & 计数器
# ----------------------------------------------------------------------
def test_seal_replay_bypasses_gate():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, quality='blocked')
    svc, hu_id = _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])
    before = svc.count_exceptions()

    result = svc.seal(hu_id, replay=True)

    assert result['status'] == 'sealed'
    assert svc.count_exceptions() == before


def test_count_exceptions_dedupes_pending_and_ignores_block():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, expiry='2000-01-01')
    svc, hu_id = _open_hu(conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])
    svc.seal(hu_id)

    assert svc.count_exceptions('BATCH_EXPIRED') == 1
    with pytest.raises(HandlingUnitError):
        svc.ship_hu(hu_id)
    assert svc.count_exceptions('BATCH_EXPIRED') == 1