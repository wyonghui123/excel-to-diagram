# -*- coding: utf-8 -*-
"""批次-序列-容器一致性加固（PR-1，spec FR-001）。

开关 ENABLE_BATCH_SERIAL_HU_ALIGNMENT 默认关闭；本文件对每个用例显式设置，
关闭态用例用于锁定「零侵入」——旧行为与原实现完全一致。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.services.handling_unit_service import HandlingUnitError  # noqa: E402
from meta.tests.factories._raw_sql_bridge import insert  # noqa: E402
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
    yield
    clear_cache()


def _enable(on=True):
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', on)


def _add_batch(conn, batch_no, item_id=900, org_id=1):
    cursor = insert(ds(conn), 'batches', batch_no=batch_no,
                    item_id=item_id, org_id=org_id)
    return cursor.lastrowid


def _force_param(monkeypatch, svc, code, value):
    original = svc._param

    def fake(param_code, default, org_id=None):
        if param_code == code:
            return value
        return original(param_code, default, org_id=org_id)

    monkeypatch.setattr(svc, '_param', fake)


def _contents(conn, hu_id):
    return ds(conn).query(
        'SELECT * FROM handling_unit_items WHERE hu_id = ? ORDER BY id',
        [hu_id])


def _exceptions(conn):
    return [(row['error_code'], row['stage']) for row in ds(conn).query(
        'SELECT error_code, stage FROM hu_exceptions ORDER BY id')]


# ----------------------------------------------------------------------
# 关闭态：零侵入
# ----------------------------------------------------------------------
def test_flag_off_accepts_unknown_batch_as_before():
    conn = build_db()
    add_item(conn)
    _enable(False)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-OFF', 'org_id': 1, 'location_id': 7})

    svc.pack(hu['id'], [{'item_id': 900, 'batch_id': 123456}])

    rows = _contents(conn, hu['id'])
    assert len(rows) == 1
    assert rows[0]['batch_id'] == 123456
    assert _exceptions(conn) == []


# ----------------------------------------------------------------------
# 开启态：批次归属校验（INV-1）
# ----------------------------------------------------------------------
def test_batch_org_mismatch_raises_and_writes_nothing():
    conn = build_db()
    add_item(conn)
    _enable(True)
    batch_id = _add_batch(conn, 'B-ORG2', org_id=2)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-A', 'org_id': 1, 'location_id': 7})

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_id}])

    assert exc.value.rule == 'HU_BATCH_ORG_MISMATCH'
    assert _contents(conn, hu['id']) == []


def test_batch_item_mismatch_raises_and_writes_nothing():
    conn = build_db()
    add_item(conn)
    add_item(conn, item_id=901, name='物料901')
    _enable(True)
    batch_id = _add_batch(conn, 'B-OTHER-ITEM', item_id=901)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-B', 'org_id': 1, 'location_id': 7})

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_id}])

    assert exc.value.rule == 'HU_BATCH_ITEM_MISMATCH'
    assert _contents(conn, hu['id']) == []


def test_batch_not_found_raises():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7})

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'item_id': 900, 'batch_id': 999999}])

    assert exc.value.rule == 'HU_BATCH_NOT_FOUND'
    assert _contents(conn, hu['id']) == []


# ----------------------------------------------------------------------
# 开启态：序列批次归属（INV-2）
# ----------------------------------------------------------------------
def test_serial_batch_conflict_raises():
    conn = build_db()
    add_item(conn)
    _enable(True)
    serial_batch = _add_batch(conn, 'B-SN')
    line_batch = _add_batch(conn, 'B-LINE')
    serial_id = add_serial(conn, serial_no='SN-CONFLICT', batch_id=serial_batch)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-D', 'org_id': 1, 'location_id': 7})

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'serial_id': serial_id, 'batch_id': line_batch}])

    assert exc.value.rule == 'HU_SERIAL_BATCH_MISMATCH'
    assert _contents(conn, hu['id']) == []


def test_serial_batch_backfills_content_row_when_line_batch_blank():
    conn = build_db()
    add_item(conn)
    _enable(True)
    serial_batch = _add_batch(conn, 'B-BACKFILL')
    serial_id = add_serial(conn, serial_no='SN-BACKFILL', batch_id=serial_batch)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-E', 'org_id': 1, 'location_id': 7})

    svc.pack(hu['id'], [{'serial_id': serial_id}])

    rows = _contents(conn, hu['id'])
    assert len(rows) == 1
    assert rows[0]['batch_id'] == serial_batch
    assert _exceptions(conn) == []


def test_serial_batch_unresolved_enqueued_without_writeback():
    conn = build_db()
    add_item(conn)
    _enable(True)
    line_batch = _add_batch(conn, 'B-LINE-ONLY')
    serial_id = add_serial(conn, serial_no='SN-NO-BATCH')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-F', 'org_id': 1, 'location_id': 7})

    svc.pack(hu['id'], [{'serial_id': serial_id, 'batch_id': line_batch}])

    rows = _contents(conn, hu['id'])
    assert len(rows) == 1
    assert rows[0]['batch_id'] == line_batch
    serial = ds(conn).query(
        'SELECT batch_id FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial['batch_id'] is None
    assert ('SERIAL_BATCH_UNRESOLVED', 'pack') in _exceptions(conn)


# ----------------------------------------------------------------------
# 开启态：混批策略
# ----------------------------------------------------------------------
def test_mixed_batch_allowed_by_default():
    conn = build_db()
    add_item(conn)
    _enable(True)
    batch_a = _add_batch(conn, 'B-MIX-A')
    batch_b = _add_batch(conn, 'B-MIX-B')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-G', 'org_id': 1, 'location_id': 7})

    svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_a},
                        {'item_id': 900, 'batch_id': batch_b}])

    assert len(_contents(conn, hu['id'])) == 2
    assert _exceptions(conn) == []


def test_mixed_batch_block_rejects_before_write(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    batch_a = _add_batch(conn, 'B-BLOCK-A')
    batch_b = _add_batch(conn, 'B-BLOCK-B')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-H', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_a}])
    _force_param(monkeypatch, svc, 'hu.pack.mixed_batch_mode', 'block')

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_b}])

    assert exc.value.rule == 'HU_MIXED_BATCH_FORBIDDEN'
    assert len(_contents(conn, hu['id'])) == 1


def test_mixed_batch_warn_enqueues_and_writes(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    batch_a = _add_batch(conn, 'B-WARN-A')
    batch_b = _add_batch(conn, 'B-WARN-B')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-I', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_a}])
    _force_param(monkeypatch, svc, 'hu.pack.mixed_batch_mode', 'warn')

    svc.pack(hu['id'], [{'item_id': 900, 'batch_id': batch_b}])

    assert len(_contents(conn, hu['id'])) == 2
    assert ('MIXED_BATCH', 'pack') in _exceptions(conn)


# ----------------------------------------------------------------------
# 开启态：_resolve_batch 不再静默（B3）
# ----------------------------------------------------------------------
def test_resolve_batch_block_raises_when_missing(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc = service(conn)
    _force_param(monkeypatch, svc, 'hu.pack.batch_missing_mode', 'block')

    with pytest.raises(HandlingUnitError) as exc:
        svc._resolve_batch(1, 900, 'NO-SUCH-LOT')

    assert exc.value.rule == 'HU_BATCH_NOT_FOUND'
    assert _exceptions(conn) == []


def test_resolve_batch_warn_enqueues_and_returns_none(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc = service(conn)
    _force_param(monkeypatch, svc, 'hu.pack.batch_missing_mode', 'warn')

    assert svc._resolve_batch(1, 900, 'NO-SUCH-LOT') is None
    assert ('BATCH_UNRESOLVED', 'pack') in _exceptions(conn)


def test_resolve_batch_silent_when_flag_off():
    conn = build_db()
    add_item(conn)
    _enable(False)
    svc = service(conn)

    assert svc._resolve_batch(1, 900, 'NO-SUCH-LOT') is None
    assert _exceptions(conn) == []