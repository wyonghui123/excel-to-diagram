# -*- coding: utf-8 -*-
"""test_delivery_slot_service.py

T08 配送时段容量守卫（spec §2.7.21.9 D / §9.2.2 T08）

覆盖：
  · 容量内预约成功、余量正确；
  · 超额预约被拒且不写坏 reserved_qty；
  · 黑名单（capacity=0）与已截单（cutoff_at 已过）拒绝；
  · 释放不超过已预留；并发/陈旧快照下不超卖（条件 UPDATE 兜底）。
"""
import os
import sys

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)


from meta.services.delivery_slot_service import DeliverySlotError, DeliverySlotService

DDL = """
    CREATE TABLE IF NOT EXISTS delivery_slots (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        location_id  INTEGER,
        window_start TEXT,
        window_end   TEXT,
        capacity     INTEGER NOT NULL DEFAULT 0,
        reserved_qty INTEGER NOT NULL DEFAULT 0,
        cutoff_at    TEXT,
        created_at   TEXT,
        updated_at   TEXT
    )
"""


@pytest.fixture
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    data_source = _tds.new_compat_conn()
    data_source.execute(DDL)
    yield data_source
    data_source.disconnect()


def _slot(ds, **overrides):
    data = {
        'location_id': 1,
        'window_start': '2026-12-10 09:00:00',
        'window_end': '2026-12-10 12:00:00',
        'capacity': 5,
        'reserved_qty': 0,
        'cutoff_at': '2026-12-09 20:00:00',
        'created_at': '2026-12-09 10:00:00',
        'updated_at': '2026-12-09 10:00:00',
    }
    data.update(overrides)
    return ds.insert('delivery_slots', data)


class TestReserve:
    def test_reserve_within_capacity(self, ds):
        slot_id = _slot(ds)

        result = DeliverySlotService(ds).reserve(
            slot_id, 2, at='2026-12-09 12:00:00')

        assert result['reserved_qty'] == 2
        assert result['remaining'] == 3
        assert result['bookable'] is True
        assert ds.find_by_id('delivery_slots', slot_id)['reserved_qty'] == 2

    def test_overbooking_rejected(self, ds):
        slot_id = _slot(ds, capacity=2, reserved_qty=2)

        with pytest.raises(DeliverySlotError) as ei:
            DeliverySlotService(ds).reserve(slot_id, 1, at='2026-12-09 12:00:00')

        assert ei.value.rule == 'DELIVERY_SLOT_CAPACITY_EXCEEDED'
        assert ds.find_by_id('delivery_slots', slot_id)['reserved_qty'] == 2

    def test_blacklisted_slot_rejected(self, ds):
        slot_id = _slot(ds, capacity=0)

        with pytest.raises(DeliverySlotError) as ei:
            DeliverySlotService(ds).reserve(slot_id, 1, at='2026-12-09 12:00:00')

        assert ei.value.rule == 'DELIVERY_SLOT_BLACKLISTED'

    def test_cutoff_passed_rejected(self, ds):
        slot_id = _slot(ds, cutoff_at='2026-12-09 10:00:00')

        with pytest.raises(DeliverySlotError) as ei:
            DeliverySlotService(ds).reserve(slot_id, 1, at='2026-12-09 12:00:00')

        assert ei.value.rule == 'DELIVERY_SLOT_CUTOFF_PASSED'

    def test_before_cutoff_allowed(self, ds):
        slot_id = _slot(ds, cutoff_at='2026-12-09 20:00:00')

        result = DeliverySlotService(ds).reserve(
            slot_id, 1, at='2026-12-09 19:59:59')

        assert result['reserved_qty'] == 1

    def test_missing_slot_rejected(self, ds):
        with pytest.raises(DeliverySlotError) as ei:
            DeliverySlotService(ds).reserve(999, 1)

        assert ei.value.rule == 'DELIVERY_SLOT_NOT_FOUND'

    def test_invalid_qty_rejected(self, ds):
        slot_id = _slot(ds)

        with pytest.raises(DeliverySlotError) as ei:
            DeliverySlotService(ds).reserve(slot_id, 0)

        assert ei.value.rule == 'DELIVERY_SLOT_QTY_INVALID'

    def test_stale_snapshot_does_not_oversell(self, ds):
        """两个调用方都读到余量 1，但条件 UPDATE 只允许一个成功。"""
        slot_id = _slot(ds, capacity=1)
        service = DeliverySlotService(ds)

        assert service.available(slot_id)['remaining'] == 1
        first = service.reserve(slot_id, 1, at='2026-12-09 12:00:00')
        assert first['reserved_qty'] == 1

        with pytest.raises(DeliverySlotError) as ei:
            service.reserve(slot_id, 1, at='2026-12-09 12:00:00')

        assert ei.value.rule == 'DELIVERY_SLOT_CAPACITY_EXCEEDED'
        assert ds.find_by_id('delivery_slots', slot_id)['reserved_qty'] == 1


class TestRelease:
    def test_release_frees_capacity(self, ds):
        slot_id = _slot(ds, reserved_qty=3)
        service = DeliverySlotService(ds)

        result = service.release(slot_id, 2, at='2026-12-09 12:00:00')

        assert result['reserved_qty'] == 1
        assert result['remaining'] == 4
        assert result['bookable'] is True
        assert ds.find_by_id('delivery_slots', slot_id)['reserved_qty'] == 1

    def test_over_release_rejected(self, ds):
        slot_id = _slot(ds, reserved_qty=1)

        with pytest.raises(DeliverySlotError) as ei:
            DeliverySlotService(ds).release(slot_id, 2, at='2026-12-09 12:00:00')

        assert ei.value.rule == 'DELIVERY_SLOT_RELEASE_EXCEEDED'
        assert ds.find_by_id('delivery_slots', slot_id)['reserved_qty'] == 1

    def test_available_after_cutoff_not_bookable(self, ds):
        slot_id = _slot(ds, cutoff_at='2026-12-09 10:00:00')

        result = DeliverySlotService(ds).available(slot_id, at='2026-12-09 12:00:00')

        assert result['bookable'] is False
        assert result['reason'] == 'cutoff_passed'
        assert result['remaining'] == 5