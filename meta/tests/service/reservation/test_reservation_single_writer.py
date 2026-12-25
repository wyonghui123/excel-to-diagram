# -*- coding: utf-8 -*-
"""CAP-04：`inventory_reservations` 数量单写口（`adjust_quantity`）。

覆盖：增量命中 / 并发冲突 / 状态派生 / 已关闭幂等 / 投影等于活跃预留之和。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.optimistic_update import OptimisticUpdateConflict
from meta.services.inventory_guard_service import InventoryError
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.inventory_reservation_service import (
    InventoryReservationService,
)
from meta.tests.inventory_test_doubles import (
    BATCH_ID,
    ITEM_ID,
    LOCATION_ID,
    ORG_ID,
    MemDS,
    build_db,
    seed,
)

UOM_ID = 3
SO_LINE_ID = 501


def _conn(with_balance=10):
    conn = seed(build_db())
    if with_balance:
        posting = InventoryPostingService(MemDS(conn))
        posting.post_entries([{
            'transaction_type': 'RCV_PO',
            'transaction_date': '2026-11-04',
            'org_id': ORG_ID,
            'location_id': LOCATION_ID,
            'item_id': ITEM_ID,
            'uom_id': UOM_ID,
            'qty': with_balance,
            'batch_id': BATCH_ID,
            'stock_status': 'unrestricted',
            'source_line_id': 1,
        }], {
            'source_doc_type': 'test',
            'source_doc_id': 1,
            'source_event_key': 'seed-balance',
        })
    return conn


def _payload(key, qty):
    return {
        'reservation_key': key,
        'org_id': ORG_ID,
        'item_id': ITEM_ID,
        'uom_id': UOM_ID,
        'location_id': LOCATION_ID,
        'batch_id': BATCH_ID,
        'qty_reserved': qty,
        'peg_type': 'soft',
        'demand_object_type': 'sales_order_line',
        'demand_object_id': SO_LINE_ID,
        'demand_line_id': SO_LINE_ID,
        'source_doc_type': 'sales_order',
        'source_doc_id': 1,
        'source_line_id': SO_LINE_ID,
    }


def _service(conn):
    return InventoryReservationService(MemDS(conn))


def _reserved(service):
    return service.available_on_hand(
        {'org_id': ORG_ID, 'item_id': ITEM_ID})['reserved']


def test_adjust_quantity_applies_delta_and_derives_status():
    service = _service(_conn())
    rid = service.create_reservation(_payload('RSV-ADJ-1', 5))['reservation']['id']

    updated = service.adjust_quantity(rid, expected={'qty_fulfilled': 0},
                                      delta=2)
    assert float(updated['qty_fulfilled']) == pytest.approx(2)
    assert updated['status'] == 'partially_fulfilled'
    # 投影随核销下降：5 - 2 = 3
    assert _reserved(service) == pytest.approx(3)


def test_adjust_quantity_full_marks_fulfilled():
    service = _service(_conn())
    rid = service.create_reservation(_payload('RSV-ADJ-2', 5))['reservation']['id']

    updated = service.adjust_quantity(rid, expected={'qty_fulfilled': 0},
                                      delta=5)
    assert updated['status'] == 'fulfilled'
    assert _reserved(service) == pytest.approx(0)


def test_second_adjust_with_stale_expected_conflicts():
    service = _service(_conn())
    rid = service.create_reservation(_payload('RSV-ADJ-3', 5))['reservation']['id']
    stale = {'qty_fulfilled': 0}

    service.adjust_quantity(rid, expected=stale, delta=1)
    with pytest.raises(OptimisticUpdateConflict):
        service.adjust_quantity(rid, expected=stale, delta=1)

    restored = service.available_on_hand(
        {'org_id': ORG_ID, 'item_id': ITEM_ID})
    assert restored['reserved'] == pytest.approx(4)


def test_adjust_quantity_requires_expected():
    service = _service(_conn())
    rid = service.create_reservation(_payload('RSV-ADJ-4', 5))['reservation']['id']
    with pytest.raises(ValueError):
        service.adjust_quantity(rid, expected={}, delta=1)


def test_closed_reservation_allows_qty_fix_but_stays_closed():
    service = _service(_conn())
    rid = service.create_reservation(_payload('RSV-ADJ-5', 5))['reservation']['id']
    service.fulfill_reservation(rid, 2)
    service.close_reservation(rid, reason='测试关闭')

    same = service.adjust_quantity(rid, expected={'qty_fulfilled': 2}, delta=0)
    assert same['status'] == 'closed'
    assert float(same['qty_fulfilled']) == pytest.approx(2)

    # 红冲 / 迟到过账：允许数量修正，状态仍为 closed
    fixed = service.adjust_quantity(rid, expected={'qty_fulfilled': 2},
                                    delta=-1)
    assert float(fixed['qty_fulfilled']) == pytest.approx(1)
    assert fixed['status'] == 'closed'

    with pytest.raises(InventoryError) as exc:
        service.adjust_quantity(rid, expected={'qty_fulfilled': 1}, delta=0,
                                status='open')
    assert exc.value.code == 'INV_RESERVATION_CLOSED'


def test_adjust_rejects_negative_fulfilled():
    service = _service(_conn())
    rid = service.create_reservation(_payload('RSV-ADJ-6', 5))['reservation']['id']
    with pytest.raises(InventoryError) as exc:
        service.adjust_quantity(rid, expected={'qty_fulfilled': 0}, delta=-1)
    assert exc.value.code == 'INV_RESERVATION_QTY_EXCEEDED'

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
