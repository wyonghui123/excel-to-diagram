# -*- coding: utf-8 -*-
"""HU 单一事实源加固回归（Phase 2，spec FR-001/002/003）。

开关 ENABLE_HU_SSOT_HARDENING 默认关闭，本文件显式打开后验证新行为。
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