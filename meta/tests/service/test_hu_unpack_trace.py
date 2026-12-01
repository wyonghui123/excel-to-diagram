# -*- coding: utf-8 -*-
"""拆箱归属留痕（FR-007）。

拆箱的唯一账本是 hu_transactions：每条 unpack 事件携带 serial_id，
不双写 serial_transactions，也不改序列的使用状态与库位。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)


def _count(conn, table, where='1 = 1', params=None):
    return ds(conn).query(
        'SELECT COUNT(*) AS total FROM %s WHERE %s' % (table, where),
        params or [])[0]['total']


def test_unpack_writes_serial_id_without_serial_events():
    conn = build_db()
    add_item(conn)
    first = add_serial(conn, serial_no='SN-1')
    second = add_serial(conn, serial_no='SN-2')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-U', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': first}, {'serial_id': second}])

    result = svc.unpack(hu['id'])

    assert result['unpacked'] == 2
    rows = ds(conn).query(
        "SELECT serial_id FROM hu_transactions WHERE txn_type = 'unpack' "
        'ORDER BY id')
    assert len(rows) == 2
    assert sorted(row['serial_id'] for row in rows) == [first, second]
    assert _count(conn, 'serial_transactions') == 0
    for serial_id in (first, second):
        serial = ds(conn).query(
            'SELECT usage_status, current_location_id FROM serial_numbers '
            'WHERE id = ?', [serial_id])[0]
        assert serial['usage_status'] == 'in_stores'
        assert serial['current_location_id'] == 7


def test_unpack_keeps_serial_state_and_clears_contents():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn, serial_no='SN-1')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-U', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    line_id = ds(conn).query(
        'SELECT id FROM handling_unit_items WHERE hu_id = ?', [hu['id']])[0]['id']

    svc.unpack(hu['id'], lines=[line_id])

    assert _count(conn, 'handling_unit_items', 'hu_id = ?', [hu['id']]) == 0
    events = ds(conn).query(
        'SELECT serial_id, from_hu_id FROM hu_transactions '
        "WHERE txn_type = 'unpack'")
    assert events == [{'serial_id': serial_id, 'from_hu_id': hu['id']}]