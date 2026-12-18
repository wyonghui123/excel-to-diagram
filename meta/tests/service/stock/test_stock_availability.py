# -*- coding: utf-8 -*-
"""P3-1 库存可用量统一服务测试（spec §8.1 P3-1 / §8.6 SA-1–SA-5）。

覆盖:
  · 聚合可用量 = 余额 on_hand − 预留活跃未核销（与预留服务逐值一致）。
  · 质量状态集合来自 stock_status_policy；默认只认 unrestricted。
  · 每批可用量 0 的批次被排除；非 owned 段不进入默认候选集。
"""

import os
from datetime import datetime

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core import stock_status_policy
from meta.services.inventory_reservation_service import (
    InventoryReservationService,
)
from meta.services.stock_availability_service import StockAvailabilityService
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

pytestmark = pytest.mark.unit


def _service(conn):
    return StockAvailabilityService(MemDS(conn))


def _balance(ds, qty, batch_id=BATCH_ID, status='unrestricted', **extra):
    payload = {
        'org_id': ORG_ID,
        'location_id': LOCATION_ID,
        'item_id': ITEM_ID,
        'batch_id': batch_id,
        'stock_status': status,
        'qty_on_hand': qty,
    }
    payload.update(extra)
    return ds.insert('inventory_balances', payload)


def _reserve(conn, qty=4):
    InventoryReservationService(MemDS(conn)).create_reservation({
        'reservation_key': 'RSV-P3',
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
    })


def test_available_qty_aggregates_on_hand_minus_reserved():
    conn = seed(build_db())
    _balance(MemDS(conn), 10)
    _reserve(conn, 4)
    result = _service(conn).available_qty(ORG_ID, ITEM_ID)
    assert result['on_hand'] == pytest.approx(10)
    assert result['reserved'] == pytest.approx(4)
    assert result['available'] == pytest.approx(6)


def test_quality_status_policy_sets():
    assert stock_status_policy.is_pickable('unrestricted')
    assert not stock_status_policy.is_pickable('blocked')
    assert stock_status_policy.is_pickable('blocked', allow_blocked=True)
    assert stock_status_policy.pickable_statuses(True) == (
        'blocked', 'inspection', 'unrestricted')
    assert stock_status_policy.in_clause(['unrestricted']) == (
        '?', ['unrestricted'])


def test_blocked_stock_not_counted_by_default():
    conn = seed(build_db())
    _balance(MemDS(conn), 7, status='blocked')
    service = _service(conn)
    assert service.available_qty(ORG_ID, ITEM_ID)['available'] == 0
    explicit = service.available_qty(
        ORG_ID, ITEM_ID, stock_status=stock_status_policy.ALL_STATUSES)
    assert explicit['available'] == pytest.approx(7)


def test_eligible_batches_excludes_zero_available():
    conn = seed(build_db())
    ds = MemDS(conn)
    ds.insert('batches', {
        'id': 12, 'batch_no': 'B012', 'item_id': ITEM_ID,
        'org_id': ORG_ID, 'quality_status': 'unrestricted'})
    _balance(ds, 5)
    rows = _service(conn).eligible_batches(ORG_ID, ITEM_ID)
    assert [row['batch_id'] for row in rows] == [BATCH_ID]
    assert rows[0]['available'] == pytest.approx(5)


def test_eligible_batches_respects_segment():
    conn = seed(build_db())
    ds = MemDS(conn)
    ds.insert('batches', {
        'id': 12, 'batch_no': 'B012', 'item_id': ITEM_ID,
        'org_id': ORG_ID, 'quality_status': 'unrestricted'})
    _balance(ds, 5)
    _balance(ds, 9, batch_id=12,
             stock_segment_type='sales_order_line',
             sales_order_line_id=SO_LINE_ID)
    rows = _service(conn).eligible_batches(ORG_ID, ITEM_ID)
    assert [row['batch_id'] for row in rows] == [BATCH_ID]
    assert rows[0]['available'] == pytest.approx(5)


def _reserve_frozen(conn, key, demand_type, qty):
    InventoryReservationService(MemDS(conn)).create_reservation({
        'reservation_key': key,
        'org_id': ORG_ID,
        'item_id': ITEM_ID,
        'uom_id': UOM_ID,
        'location_id': LOCATION_ID,
        'batch_id': BATCH_ID,
        'qty_reserved': qty,
        'peg_type': 'soft',
        'demand_object_type': demand_type,
        'demand_object_id': 700,
        'demand_line_id': 700,
        'source_doc_type': 'store_stock',
        'source_doc_id': 1,
        'source_line_id': 700,
    })


def test_store_frozen_demand_types_deduct_from_ats():
    """T25：陈列/安全库存/质检冻结与销售预留共用同一 ATS 扣减。"""
    conn = seed(build_db())
    _balance(MemDS(conn), 20)
    _reserve(conn, 4)
    _reserve_frozen(conn, 'RSV-DISPLAY', 'stock_display', 2)
    _reserve_frozen(conn, 'RSV-SAFETY', 'stock_safety', 3)
    _reserve_frozen(conn, 'RSV-HOLD', 'quality_hold', 1)

    result = _service(conn).available_qty(ORG_ID, ITEM_ID)

    assert result['reserved'] == pytest.approx(10)
    assert result['available'] == pytest.approx(10)


def test_stale_snapshot_forces_zero_available():
    """T25：快照超时（余额 updated_at 过旧）可售量归零。"""
    conn = seed(build_db())
    _balance(MemDS(conn), 10, updated_at='2026-01-01 00:00:00')

    result = _service(conn).available_qty(
        ORG_ID, ITEM_ID, max_staleness_minutes=30)

    assert result['snapshot_stale'] is True
    assert result['available'] == 0


def test_fresh_snapshot_keeps_available():
    conn = seed(build_db())
    now_text = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    _balance(MemDS(conn), 10, updated_at=now_text)
    _reserve(conn, 4)

    result = _service(conn).available_qty(
        ORG_ID, ITEM_ID, max_staleness_minutes=30)

    assert result['snapshot_stale'] is False
    assert result['available'] == pytest.approx(6)


def test_staleness_passthrough_from_reservation_query():
    conn = seed(build_db())
    _balance(MemDS(conn), 10, updated_at='2026-01-01 00:00:00')

    result = InventoryReservationService(MemDS(conn)).available_on_hand({
        'org_id': ORG_ID,
        'item_id': ITEM_ID,
        'max_staleness_minutes': 30,
    })

    assert result['snapshot_stale'] is True
    assert result['available_on_hand'] == 0


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
