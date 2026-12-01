# -*- coding: utf-8 -*-
"""HU 冲销回归（Phase 2，spec FR-014~FR-022）。

开关 ENABLE_HU_SSOT_HARDENING 默认关闭，本文件显式打开后验证新行为。

ALLOW_RAW_SQL: 需直接核对 hu_transactions 事件账、handling_unit_items 投影
与调拨单夹具；仅豁免本文件。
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


def test_fr019_reverse_document_removes_qty_pack_row():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-Q', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'item_id': 900, 'qty': 3}],
             doc={'doc_type': 'receipt', 'doc_id': 5, 'line_id': 1})
    pack = ds(conn).query(
        "SELECT id FROM hu_transactions WHERE hu_id = ? AND txn_type = 'pack'",
        [hu['id']])[0]

    result = svc.reverse_document('receipt', 5)

    assert result['reversed'] == 1 and result['exceptions'] == []
    left = ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [hu['id']])
    assert left[0]['n'] == 0
    # 已冲销事件被过滤，重复反冲不再命中
    assert svc.reverse_document('receipt', 5)['reversed'] == 0
    with pytest.raises(HandlingUnitError) as exc:
        svc.reverse_hu_transaction(pack['id'])
    assert exc.value.rule == 'HU_ALREADY_REVERSED'


def test_fr014_reverse_seal_and_unseal_keep_two_distinct_events():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-S', org_id=1, location_id=7)
    carton = svc.create_hu({'hu_no': 'HU-S', 'org_id': 1, 'location_id': 7})
    svc.pack(carton['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(carton['id'])
    svc.unseal(carton['id'])
    seal = ds(conn).query(
        "SELECT id FROM hu_transactions WHERE hu_id = ? AND txn_type = 'seal'",
        [carton['id']])[0]
    unseal = ds(conn).query(
        "SELECT id FROM hu_transactions WHERE hu_id = ? AND txn_type = 'unseal'",
        [carton['id']])[0]

    svc.reverse_hu_transaction(unseal['id'])
    row = ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?', [carton['id']])[0]
    assert row['status'] == 'sealed'

    svc.reverse_hu_transaction(seal['id'])
    row = ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?', [carton['id']])[0]
    assert row['status'] == 'open'

    # seal / unseal 的两个冲销事件七字段完全相同，须靠 key_suffix 保留两条
    events = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE hu_id = ? "
        "AND txn_type = 'reverse'", [carton['id']])
    assert events[0]['n'] == 2


def test_fr015_reverse_in_transit_ship_restores_stores():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-T', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-T', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    svc.ship_hu(hu['id'], doc={'doc_type': 'transfer_order', 'doc_id': 1,
                               'line_id': 1}, in_transit=True)
    ship = ds(conn).query(
        "SELECT id FROM hu_transactions WHERE hu_id = ? AND txn_type = 'ship'",
        [hu['id']])[0]

    svc.reverse_hu_transaction(ship['id'])

    row = ds(conn).query(
        'SELECT status, location_id FROM handling_units WHERE id = ?',
        [hu['id']])[0]
    assert row['status'] == 'sealed' and int(row['location_id']) == 7
    serial_row = ds(conn).query(
        'SELECT usage_status, current_location_id FROM serial_numbers '
        'WHERE id = ?', [serial_id])[0]
    assert serial_row['usage_status'] == 'in_stores'
    assert int(serial_row['current_location_id']) == 7


def test_fr022_reverse_document_scoped_by_org():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    hu_a = svc.create_hu({'hu_no': 'HU-A', 'org_id': 1, 'location_id': 7})
    hu_b = svc.create_hu({'hu_no': 'HU-B', 'org_id': 2, 'location_id': 9})
    doc = {'doc_type': 'receipt', 'doc_id': 6, 'line_id': 1}
    svc.pack(hu_a['id'], [{'content_type': 'material', 'item_id': 900,
                           'qty': 1}], doc=doc)
    svc.pack(hu_b['id'], [{'content_type': 'material', 'item_id': 900,
                           'qty': 1}], doc=doc)

    result = svc.reverse_document('receipt', 6, org_id=1)

    assert result['reversed'] == 1 and result['exceptions'] == []
    assert ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [hu_a['id']])[0]['n'] == 0
    assert ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [hu_b['id']])[0]['n'] == 1


def test_fr022_reverse_document_collects_exception_and_continues():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    ok_hu = svc.create_hu({'hu_no': 'HU-OK', 'org_id': 1, 'location_id': 7})
    sealed = svc.create_hu({'hu_no': 'HU-SD', 'org_id': 1, 'location_id': 7})
    serial_id = add_serial(conn, 'SN-SD', org_id=1, location_id=7)
    doc = {'doc_type': 'receipt', 'doc_id': 7, 'line_id': 1}
    svc.pack(ok_hu['id'], [{'content_type': 'material', 'item_id': 900,
                            'qty': 2}], doc=doc)
    # 密封后冲销装箱应失败（_ensure_open），但不应阻断同单其他事件
    svc.pack(sealed['id'], [{'content_type': 'material',
                             'serial_id': serial_id}], doc=doc)
    svc.seal(sealed['id'])

    result = svc.reverse_document('receipt', 7)

    assert result['reversed'] == 1
    assert len(result['exceptions']) == 1
    assert result['exceptions'][0]['rule'] == 'HU_STATUS_INVALID'
    assert ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [sealed['id']])[0]['n'] == 1
    assert ds(conn).query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [ok_hu['id']])[0]['n'] == 0


def test_fr020_reverse_cross_org_shipped_ship_restores_source():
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
    ship = ds(conn).query(
        "SELECT id FROM hu_transactions WHERE hu_id = ? AND txn_type = 'ship'",
        [hu['id']])[0]

    svc.reverse_hu_transaction(ship['id'])

    row = ds(conn).query(
        'SELECT status, location_id FROM handling_units WHERE id = ?',
        [hu['id']])[0]
    assert row['status'] == 'sealed' and int(row['location_id']) == 7
    serial_row = ds(conn).query(
        'SELECT usage_status, current_location_id FROM serial_numbers '
        'WHERE id = ?', [serial_id])[0]
    assert serial_row['usage_status'] == 'in_stores'
    assert int(serial_row['current_location_id']) == 7


def test_fr017_reverse_create_voids_empty_container_only():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    empty = svc.create_hu({'hu_no': 'HU-E', 'org_id': 1, 'location_id': 7,
                           'source_doc_type': 'receipt', 'source_doc_id': 9})
    filled = svc.create_hu({'hu_no': 'HU-F', 'org_id': 1, 'location_id': 7,
                            'source_doc_type': 'receipt', 'source_doc_id': 10})
    svc.pack(filled['id'], [{'content_type': 'material', 'item_id': 900,
                             'qty': 1}])

    assert svc.reverse_document('receipt', 9)['reversed'] == 1
    assert ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?',
        [empty['id']])[0]['status'] == 'void'

    result = svc.reverse_document('receipt', 10)
    assert result['reversed'] == 0
    assert result['exceptions'][0]['rule'] == 'HU_REVERSE_NOT_SUPPORTED'
    assert ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?',
        [filled['id']])[0]['status'] == 'open'