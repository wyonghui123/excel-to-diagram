# -*- coding: utf-8 -*-
"""HU 投影重建回归（Phase 3，spec FR-024 / NFR-008）。

ALLOW_RAW_SQL: 需直接核对 handling_unit_items 投影与人为制造漂移，仅豁免本文件。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.services.hu_projection_service import HuProjectionService  # noqa: E402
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
    clear_cache()


def _sealed_carton(conn, svc, hu_no):
    add_serial(conn, serial_no=hu_no + '-SN')
    serial_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?',
        [hu_no + '-SN'])[0]['id']
    hu = svc.create_hu({'hu_no': hu_no, 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    svc.seal(hu['id'])
    return hu, serial_id


def _projection(conn):
    return HuProjectionService(ds(conn))


def test_rebuild_dry_run_zero_on_consistent_projection():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    hu, _serial_id = _sealed_carton(conn, svc, 'HU-RB1')

    result = _projection(conn).rebuild_hu_projection(dry_run=True)

    assert result['checked'] == 1
    assert result['different'] == 0, result['diffs']


def test_rebuild_reports_and_repairs_status_drift():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    hu, _serial_id = _sealed_carton(conn, svc, 'HU-RB2')
    conn.execute("UPDATE handling_units SET status = 'void' WHERE id = ?",
                 [hu['id']])

    dry = _projection(conn).rebuild_hu_projection(dry_run=True)
    assert dry['different'] == 1
    assert any(diff['field'] == 'status' and diff['expected'] == 'sealed'
               for diff in dry['diffs'])
    still = ds(conn).query('SELECT status FROM handling_units WHERE id = ?',
                           [hu['id']])[0]['status']
    assert still == 'void'

    fixed = _projection(conn).rebuild_hu_projection()
    assert fixed['updated'] == 1
    status = ds(conn).query('SELECT status FROM handling_units WHERE id = ?',
                            [hu['id']])[0]['status']
    assert status == 'sealed'


def test_rebuild_restores_missing_child_link_from_events():
    conn = build_db()
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-RB-P', 'org_id': 1, 'location_id': 7})
    child = svc.create_hu({'hu_no': 'HU-RB-C', 'org_id': 1, 'location_id': 7,
                           'parent_hu_id': parent['id']})
    conn.execute(
        "DELETE FROM handling_unit_items WHERE hu_id = ? AND child_hu_id = ?",
        [parent['id'], child['id']])

    dry = _projection(conn).rebuild_hu_projection(dry_run=True)
    assert any(diff['field'] == 'item_insert:child' for diff in dry['diffs'])

    _projection(conn).rebuild_hu_projection()
    rows = ds(conn).query(
        "SELECT * FROM handling_unit_items WHERE hu_id = ? AND child_hu_id = ? "
        "AND content_type = 'hu'", [parent['id'], child['id']])
    assert len(rows) == 1


def test_rebuild_handles_reversed_seal_without_drift():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    hu, _serial_id = _sealed_carton(conn, svc, 'HU-RB3')
    seal_txn = ds(conn).query(
        "SELECT id FROM hu_transactions WHERE hu_id = ? AND txn_type = 'seal' "
        'ORDER BY id DESC', [hu['id']])[0]['id']
    svc.reverse_hu_transaction(seal_txn)

    result = _projection(conn).rebuild_hu_projection(dry_run=True)
    assert result['different'] == 0, result['diffs']


def test_rebuild_org_scope_only_touches_target_org():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    _sealed_carton(conn, svc, 'HU-RB-O1')
    svc.create_hu({'hu_no': 'HU-RB-O2', 'org_id': 2, 'location_id': 9})

    result = _projection(conn).rebuild_hu_projection(org_id=2, dry_run=True)
    assert result['checked'] == 1
    assert result['different'] == 0, result['diffs']