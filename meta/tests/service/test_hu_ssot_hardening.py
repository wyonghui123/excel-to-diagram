# -*- coding: utf-8 -*-
"""HU 单一事实源加固回归（Phase 2，spec FR-001~FR-012）。

开关 ENABLE_HU_SSOT_HARDENING 默认关闭，本文件显式打开后验证新行为。

ALLOW_RAW_SQL: 需直接核对 hu_transactions 事件账与 handling_unit_items 投影，
以及调拨单夹具；仅豁免本文件。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import set_flag  # noqa: E402
from meta.services.handling_unit_service import HandlingUnitError  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)


@pytest.fixture(autouse=True)
def _enable_hardening():
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    yield
    set_flag('ENABLE_HU_SSOT_HARDENING', False)


def _sealed_carton(conn, svc, hu_no):
    add_serial(conn, serial_no=hu_no + '-SN')
    serial_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?',
        [hu_no + '-SN'])[0]['id']
    hu = svc.create_hu({'hu_no': hu_no, 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    svc.seal(hu['id'])
    return hu


def test_fr001_create_with_parent_writes_nesting_and_pack_event():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    child = svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7,
                           'parent_hu_id': parent['id']})

    rows = ds(conn).query(
        "SELECT * FROM handling_unit_items WHERE hu_id = ? AND content_type = 'hu' "
        'AND child_hu_id = ?', [parent['id'], child['id']])
    assert len(rows) == 1
    assert float(rows[0]['qty'] or 0) == 0.0
    assert child['id'] in [row['child_hu_id']
                           for row in svc._children(parent['id'])]
    assert svc._descendant_ids(parent['id']) == [parent['id'], child['id']]

    events = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE hu_id = ? "
        "AND txn_type = 'pack' AND child_hu_id = ?",
        [parent['id'], child['id']])
    assert events[0]['n'] == 1


def test_fr001_create_with_parent_is_idempotent_on_repeat():
    conn = build_db()
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    child = svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7,
                           'parent_hu_id': parent['id']})
    # 再次 create 同号会被 HU_NO_DUPLICATE 拦截，不会重复写入嵌套行
    with pytest.raises(HandlingUnitError) as exc:
        svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7,
                       'parent_hu_id': parent['id']})
    assert exc.value.rule == 'HU_NO_DUPLICATE'
    rows = ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ? '
        'AND child_hu_id = ?', [parent['id'], child['id']])
    assert rows[0]['n'] == 1


def test_fr002_second_parent_rejected():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, svc, 'HU-C')
    pallet_a = svc.create_hu({'hu_no': 'HU-PA', 'org_id': 1, 'location_id': 7})
    pallet_b = svc.create_hu({'hu_no': 'HU-PB', 'org_id': 1, 'location_id': 7})
    svc.pack(pallet_a['id'], [{'child_hu_id': carton['id']}])
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(pallet_b['id'], [{'child_hu_id': carton['id']}])
    assert exc.value.rule == 'HU_CHILD_HAS_PARENT'


def test_fr003_parent_with_open_child_reports_child_status():
    conn = build_db()
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7,
                   'parent_hu_id': parent['id']})
    # 父箱已能看到子箱，不再误报 HU_CONTENT_EMPTY；应报子箱未密封
    with pytest.raises(HandlingUnitError) as exc:
        svc.seal(parent['id'])
    assert exc.value.rule == 'HU_CHILD_STATUS_INVALID'


def test_fr003_shell_box_still_empty():
    conn = build_db()
    svc = service(conn)
    shell = svc.create_hu({'hu_no': 'HU-S', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as exc:
        svc.seal(shell['id'])
    assert exc.value.rule == 'HU_CONTENT_EMPTY'


def test_fr004_void_child_writes_unpack_event():
    conn = build_db()
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    child = svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7,
                           'parent_hu_id': parent['id']})
    result = svc.void_hu(child['id'])
    assert result['status'] == 'void'
    events = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE hu_id = ? "
        "AND txn_type = 'unpack' AND child_hu_id = ?",
        [parent['id'], child['id']])
    assert events[0]['n'] == 1
    left = ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE child_hu_id = ?',
        [child['id']])
    assert left[0]['n'] == 0
    row = ds(conn).query(
        'SELECT parent_hu_id FROM handling_units WHERE id = ?', [child['id']])
    assert row[0]['parent_hu_id'] is None


def test_fr008_move_rejects_sealed_and_syncs_serial_location():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, svc, 'HU-C')
    with pytest.raises(HandlingUnitError) as exc:
        svc.move(carton['id'], 8)
    assert exc.value.rule == 'HU_STATUS_INVALID'

    add_serial(conn, serial_no='SN-OPEN')
    serial_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?', ['SN-OPEN'])[0]['id']
    box = svc.create_hu({'hu_no': 'HU-O', 'org_id': 1, 'location_id': 7})
    svc.pack(box['id'], [{'serial_id': serial_id}])
    svc.move(box['id'], 8)
    row = ds(conn).query(
        'SELECT current_location_id FROM serial_numbers WHERE id = ?',
        [serial_id])
    assert int(row[0]['current_location_id']) == 8


def test_fr007_cross_org_transfer_marks_source_shipped_not_in_transit():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-X', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-X', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 2, 7, 9, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-X', 'open')")

    assert svc.ship_transfer(1)['shipped'] == 1

    row = ds(conn).query(
        'SELECT status, location_id, shipped_at FROM handling_units '
        'WHERE id = ?', [hu['id']])[0]
    assert row['status'] == 'shipped'
    assert row['location_id'] is None
    assert row['shipped_at'] is not None


def test_fr010_ship_accepts_in_transit_serial():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, svc, 'HU-T')
    serial_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?', ['HU-T-SN'])[0]['id']
    conn.execute("UPDATE serial_numbers SET usage_status = 'in_transit' "
                 'WHERE id = ?', [serial_id])

    result = svc.ship_hu(carton['id'], None)

    assert result['status'] == 'shipped'
    row = ds(conn).query(
        'SELECT usage_status FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert row['usage_status'] == 'shipped'


def test_fr011_ship_precheck_leaves_no_partial_write():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    add_serial(conn, serial_no='SN-OK')
    add_serial(conn, serial_no='SN-BAD')
    ok_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?', ['SN-OK'])[0]['id']
    bad_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?', ['SN-BAD'])[0]['id']
    carton = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(carton['id'], [{'serial_id': ok_id}, {'serial_id': bad_id}])
    svc.seal(carton['id'])
    conn.execute("UPDATE serial_numbers SET usage_status = 'shipped' "
                 'WHERE id = ?', [bad_id])

    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_hu(carton['id'], None)
    assert exc.value.rule == 'HU_SERIAL_NOT_IN_STORES'

    hu_row = ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?', [carton['id']])[0]
    assert hu_row['status'] == 'sealed'
    ok_row = ds(conn).query(
        'SELECT usage_status FROM serial_numbers WHERE id = ?', [ok_id])[0]
    assert ok_row['usage_status'] == 'in_stores'
    events = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE hu_id = ? "
        "AND txn_type = 'ship'", [carton['id']])
    assert events[0]['n'] == 0


def test_fr009_consolidate_and_split_reject_sealed_source():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, svc, 'HU-C')
    target = svc.create_hu({'hu_no': 'HU-T', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as exc:
        svc.consolidate(source_hu_ids=[carton['id']],
                        target_hu_id=target['id'])
    assert exc.value.rule == 'HU_STATUS_INVALID'
    with pytest.raises(HandlingUnitError) as exc:
        svc.split(carton['id'], [], target['id'])
    assert exc.value.rule == 'HU_STATUS_INVALID'