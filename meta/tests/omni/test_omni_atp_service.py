# ALLOW_RAW_SQL: ATP/锁单测用内存库直查预占与锁副作用
# -*- coding: utf-8 -*-
"""全渠道 O1 · 四层库存 ATP / 软硬锁 / 到期 / 离线仲裁单测（O1-T3 / O1-T6）。"""
from __future__ import annotations

import pytest

from meta.services.omni_atp_service import OmniAtpService
from meta.services.omni_common import OmniError, now
from meta.services.omni_policy_service import OmniPolicyService
from meta.services.omni_profile_service import OmniProfileService
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, ORG_ID, add_balance, add_policy, build_omni_conn,
)

pytestmark = pytest.mark.unit


def test_atp_layered_formula_and_buffers():
    _conn, ds = build_omni_conn()
    add_balance(ds, 10)
    service = OmniAtpService(ds)
    base = service.compute_atp(LOCATION_ID, ITEM_ID, channel='retail')
    assert base['on_hand'] == 10
    assert base['reserved_active'] == 0
    assert base['locked_active'] == 0
    assert base['atp_base'] == 10
    assert base['sellable_ratio'] == 1.0
    assert base['atp_sellable'] == 10
    assert base['quota_remaining'] is None
    assert base['atp_channel'] == 10
    assert base['atp_report_channel'] == 10
    assert base['platform_report_qty'] == 10
    assert base['atp'] == 10
    assert base['reason'] is None
    assert base['reserved_breakdown'] == {
        'stock_display': 0.0, 'stock_safety': 0.0,
        'soft': 0.0, 'hard': 0.0, 'other': 0.0}
    assert base['as_of']
    assert base['atp_version'].startswith('ip|')

    add_policy(ds, display_lock_qty=2, safety_buffer_qty=1)
    OmniPolicyService(ds).refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail')
    after = service.compute_atp(LOCATION_ID, ITEM_ID, channel='retail')
    assert after['reserved_active'] == 3
    assert after['display_lock'] == 2
    assert after['safety_buffer'] == 1
    assert after['atp_base'] == 7
    assert after['atp'] == 7
    assert after['reason'] is None


def test_atp_ratio_quota_sync_buffer_and_listing_override():
    _conn, ds = build_omni_conn()
    add_balance(ds, 10)
    rule_id = ds.insert('inventory_allocation_rules', {
        'channel': 'ecommerce', 'scope_level': 'channel', 'cap_qty': 6,
        'used_qty': 1, 'priority': 100, 'valid_from': '2020-01-01',
        'tenant_id': 1})
    add_policy(ds, channel='ecommerce', sellable_ratio=0.5,
               sync_buffer_qty=1, off_shelf_threshold_qty=4,
               allocation_rule_id=rule_id)
    ds.insert('inventory_locks', {
        'org_id': ORG_ID, 'location_id': LOCATION_ID, 'item_id': ITEM_ID,
        'qty': 2, 'status': 'active', 'tenant_id': 1})
    service = OmniAtpService(ds)
    result = service.compute_atp(
        LOCATION_ID, ITEM_ID, channel='ecommerce',
        listing_override={'safety_stock_buffer': 1,
                          'off_shelf_threshold': 3})
    assert result['on_hand'] == 10
    assert result['locked_active'] == 2
    assert result['atp_base'] == 8
    assert result['sellable_ratio'] == 0.5
    assert result['atp_sellable'] == 4
    assert result['quota_remaining'] == 5
    assert result['atp_channel'] == 4
    assert result['sync_buffer_qty'] == 1
    assert result['atp_report_channel'] == 3
    assert result['platform_report_qty'] == 2  # 3 - safety 1
    assert result['off_shelf_threshold'] == 3
    assert result['off_shelf'] is True
    assert result['atp'] == 4

    # 配额耗尽（cap-used=0）→ atp_channel=0 且 reason 可解释
    ds.update('inventory_allocation_rules', rule_id, {'used_qty': 6})
    exhausted = service.compute_atp(
        LOCATION_ID, ITEM_ID, channel='ecommerce')
    assert exhausted['quota_remaining'] == 0
    assert exhausted['atp_channel'] == 0
    assert exhausted['reason'] == 'QUOTA_EXHAUSTED'


def test_atp_lock_scope_whole_quantity_and_non_shared_profile():
    _conn, ds = build_omni_conn()
    add_balance(ds, 10)
    service = OmniAtpService(ds)
    # 范围锁（qty IS NULL）按全部在架量计
    lock_id = ds.insert('inventory_locks', {
        'org_id': ORG_ID, 'location_id': LOCATION_ID, 'item_id': ITEM_ID,
        'qty': None, 'status': 'active', 'tenant_id': 1})
    locked = service.compute_atp(LOCATION_ID, ITEM_ID, channel='retail')
    assert locked['locked_active'] == 10
    assert locked['atp_base'] == 0
    assert locked['atp'] == 0
    assert locked['reason'] == 'ALL_RESERVED_OR_LOCKED'
    ds.execute("UPDATE inventory_locks SET status='released' WHERE id=?",
               [lock_id])

    # 门店非共享（display_only）不参与全渠道 ATP
    profile = OmniProfileService(ds).get_by_location(LOCATION_ID)
    OmniProfileService(ds).update_profile(
        profile['id'], {'share_policy': 'display_only'}, actor='tester')
    blocked = service.compute_atp(LOCATION_ID, ITEM_ID, channel='retail')
    assert blocked['atp'] == 0
    assert blocked['atp_report_channel'] == 0
    assert blocked['reason'] == 'PROFILE_NOT_SHARED'

    # 暂停档案 → PROFILE_PAUSED
    OmniProfileService(ds).transition(
        profile['id'], 'pause', reason='盘点暂停', actor='tester')
    paused = service.compute_atp(LOCATION_ID, ITEM_ID, channel='retail')
    assert paused['atp'] == 0
    assert paused['reason'] == 'PROFILE_PAUSED'


def test_listing_fixed_virtual_requires_presale_and_approval():
    _conn, ds = build_omni_conn()
    add_balance(ds, 10)
    service = OmniAtpService(ds)
    with pytest.raises(OmniError) as exc:
        service.compute_atp(
            LOCATION_ID, ITEM_ID, channel='ecommerce',
            listing_override={'stock_sync_mode': 'fixed_virtual',
                              'virtual_stock_qty': 3})
    assert exc.value.code == 'VIRTUAL_STOCK_NOT_ALLOWED'
    with pytest.raises(OmniError) as exc:
        service.compute_atp(
            LOCATION_ID, ITEM_ID, channel='ecommerce',
            listing_override={'stock_sync_mode': 'fixed_virtual',
                              'virtual_stock_qty': 3, 'is_pre_sale': False,
                              'fixed_virtual_approval_approved': True})
    assert exc.value.code == 'VIRTUAL_STOCK_NOT_ALLOWED'
    ok = service.compute_atp(
        LOCATION_ID, ITEM_ID, channel='ecommerce',
        listing_override={'stock_sync_mode': 'fixed_virtual',
                          'virtual_stock_qty': 3, 'is_pre_sale': True,
                          'fixed_virtual_approval_approved': True})
    assert ok['virtual_applied'] is True
    assert ok['platform_report_qty'] == 3
    assert ok['atp_report_channel'] == 10


def test_soft_lock_ttl_idempotent_and_insufficient_rejects():
    _conn, ds = build_omni_conn()
    add_balance(ds, 5)
    add_policy(ds, soft_lock_ttl_minutes=15)
    service = OmniAtpService(ds)
    locked = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 3, order_id=100, line_id=1, actor='tester')
    assert locked['created'] is True
    row = locked['reservation']
    assert row['reservation_key'] == 'order:100:line:1'
    assert row['peg_type'] == 'soft'
    assert row['status'] == 'open'
    assert row['demand_object_type'] == 'sales_order_line'
    assert row['valid_to']
    assert locked['ttl_minutes'] == 15
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 2

    # 同 key 幂等重放：不重复占用
    replay = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 3, order_id=100, line_id=1, actor='tester')
    assert replay['idempotent'] is True
    assert replay['created'] is False
    assert ds.query('SELECT COUNT(*) AS c FROM inventory_reservations'
                    )[0]['c'] == 1

    # 不足即拒绝（不静默超卖）
    with pytest.raises(OmniError) as exc:
        service.create_soft_lock(
            LOCATION_ID, ITEM_ID, 3, order_id=101, line_id=1)
    assert exc.value.code == 'ATP_INSUFFICIENT'
    assert exc.value.http_status == 409
    assert exc.value.details['atp'] == 2
    assert ds.query(
        "SELECT COUNT(*) AS c FROM inventory_reservations "
        "WHERE reservation_key='order:101:line:1'")[0]['c'] == 0

    # 同 key 增量也受 ATP 约束（3→6 增量 3 > 可用 2）
    with pytest.raises(OmniError) as exc:
        service.create_soft_lock(LOCATION_ID, ITEM_ID, 6,
                                 order_id=100, line_id=1)
    assert exc.value.code == 'ATP_INSUFFICIENT'


def test_soft_to_hard_conversion_idempotent_and_cancel():
    _conn, ds = build_omni_conn()
    add_balance(ds, 5)
    service = OmniAtpService(ds)
    soft = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 3, order_id=200, line_id=1,
        actor='tester')['reservation']
    converted = service.convert_soft_to_hard(
        soft['id'], fulfillment_line_id=55, actor='tester')
    assert converted['converted'] is True
    assert converted['soft']['status'] == 'cancelled'
    hard = converted['hard']
    assert hard['peg_type'] == 'hard'
    assert hard['reservation_key'] == 'fol:55'
    assert hard['demand_object_type'] == 'fulfillment_line'
    assert hard['qty_reserved'] == 3
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 2

    replay = service.convert_soft_to_hard(soft['id'],
                                          fulfillment_line_id=55)
    assert replay['idempotent'] is True
    assert replay['hard']['id'] == hard['id']
    active = ds.query(
        "SELECT COUNT(*) AS c FROM inventory_reservations WHERE status IN "
        "('open','partially_fulfilled') AND peg_type='hard'")[0]['c']
    assert active == 1

    cancelled = service.cancel_lock(hard['id'], reason='用户取消')
    assert cancelled['reservation']['status'] == 'cancelled'
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 5


def test_expire_soft_locks_keeps_hard_and_releases_expired_soft():
    _conn, ds = build_omni_conn()
    add_balance(ds, 5)
    service = OmniAtpService(ds)
    soft1 = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 1, order_id=300, line_id=1)['reservation']
    hard = service.convert_soft_to_hard(
        soft1['id'], fulfillment_line_id=77)['hard']
    soft2 = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 1, order_id=301, line_id=1)['reservation']
    ds.execute(
        "UPDATE inventory_reservations SET valid_to='2020-01-01 00:00:00' "
        'WHERE id = ?', [soft2['id']])
    result = service.expire_soft_locks('2026-12-15 12:00:00')
    assert result['expired'] >= 1
    statuses = {row['id']: row['status'] for row in ds.query(
        'SELECT id, status FROM inventory_reservations')}
    assert statuses[soft2['id']] == 'expired'
    assert statuses[hard['id']] == 'open'


def test_offline_arbitration_soft_vs_hard():
    _conn, ds = build_omni_conn()
    add_balance(ds, 2)
    service = OmniAtpService(ds)
    soft = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 2, order_id=400, line_id=1)['reservation']
    result = service.arbitrate_offline_conflict(
        LOCATION_ID, ITEM_ID, 2, occurred_at='2026-12-15 10:00:00',
        order_id=400)
    assert result['conflict'] is None
    assert result['offline_priority'] is True
    assert soft['id'] in result['released_soft_ids']
    rows = ds.query('SELECT * FROM inventory_reservations WHERE id = ?',
                    [soft['id']])
    assert rows[0]['status'] == 'cancelled'
    logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type='redispatch' "
        "AND trace_key LIKE 'offline:%'")
    assert len(logs) == 1
    assert logs[0]['outcome'] == 'applied'

    # 硬锁冲突：不自动覆盖，进 task
    soft2 = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 2, order_id=401, line_id=1)['reservation']
    service.convert_soft_to_hard(soft2['id'], fulfillment_line_id=88)
    conflict = service.arbitrate_offline_conflict(
        LOCATION_ID, ITEM_ID, 2, occurred_at='2026-12-15 11:00:00')
    assert conflict['conflict'] == 'HARD_LOCK'
    assert conflict['requires_task'] is True
    assert conflict['hard_reservation_ids']
    assert conflict['released_soft_ids'] == []


def test_check_availability_and_batch_limit():
    _conn, ds = build_omni_conn()
    add_balance(ds, 2)
    service = OmniAtpService(ds)
    ok = service.check_availability(LOCATION_ID, ITEM_ID, 2)
    assert ok['requested'] == 2
    with pytest.raises(OmniError) as exc:
        service.check_availability(LOCATION_ID, ITEM_ID, 3)
    assert exc.value.code == 'ATP_INSUFFICIENT'
    with pytest.raises(OmniError) as exc:
        service.query([(LOCATION_ID, ITEM_ID)] * 201)
    assert exc.value.code == 'ATP_BATCH_LIMIT_EXCEEDED'
    batch = service.query([(LOCATION_ID, ITEM_ID)])
    assert len(batch) == 1 and batch[0]['atp'] == 2


def test_concurrent_soft_locks_do_not_oversell():
    _conn, ds = build_omni_conn()
    add_balance(ds, 1)
    service = OmniAtpService(ds)
    first = service.create_soft_lock(
        LOCATION_ID, ITEM_ID, 1, order_id=500, line_id=1)
    assert first['created'] is True
    with pytest.raises(OmniError) as exc:
        service.create_soft_lock(
            LOCATION_ID, ITEM_ID, 1, order_id=501, line_id=1)
    assert exc.value.code == 'ATP_INSUFFICIENT'
    active = ds.query(
        "SELECT COUNT(*) AS c FROM inventory_reservations WHERE status IN "
        "('open','partially_fulfilled')")[0]['c']
    assert active == 1
    assert service.compute_atp(LOCATION_ID, ITEM_ID)['atp'] == 0


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
