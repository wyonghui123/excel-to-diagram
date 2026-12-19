# ALLOW_RAW_SQL: O1 策略服务单测用内存库直查预占/命中日志副作用
# -*- coding: utf-8 -*-
"""全渠道 O1 · 策略匹配 / 规则评估 / 缓冲刷新与对账单测（O1-T2 / O1-T5）。"""
from __future__ import annotations

import json

import pytest

from meta.services.omni_common import OmniError, now
from meta.services.omni_policy_service import OmniPolicyService
from meta.services.omni_profile_service import OmniProfileService
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, ORG_ID, add_balance, add_policy, add_rule,
    build_omni_conn,
)

pytestmark = pytest.mark.unit


def _reservations(ds, location_id=LOCATION_ID, item_id=ITEM_ID):
    clause = ' AND tenant_id = 1' if any(
        col == 'tenant_id' for col in ds.get_table_columns(
            'inventory_reservations')) else ''
    return ds.query(
        'SELECT * FROM inventory_reservations WHERE location_id = ? '
        'AND item_id = ?' + clause,
        [location_id, item_id])


def test_resolve_policy_specificity_and_field_fallback():
    _conn, ds = build_omni_conn(shared_profile=False)
    generic = add_policy(ds, policy_name='通用', channel='all',
                         display_lock_qty=2, safety_buffer_qty=5, priority=100)
    specific = add_policy(ds, policy_name='门店+物料', channel='retail',
                          location_id=LOCATION_ID, item_id=ITEM_ID,
                          display_lock_qty=3, priority=200)
    service = OmniPolicyService(ds)
    resolved = service.resolve_policy(
        channel='retail', location_id=LOCATION_ID, item_id=ITEM_ID,
        on_date='2026-12-15')
    assert resolved['resolved'] is True
    params = resolved['params']
    assert params['display_lock_qty'] == 3
    assert params['safety_buffer_qty'] == 5
    assert resolved['top_policy_id'] == specific
    assert [item['id'] for item in resolved['matched_policies']] == [
        specific, generic]
    assert resolved['field_sources']['display_lock_qty'] == {
        'type': 'policy', 'policy_id': specific}
    assert resolved['field_sources']['safety_buffer_qty'] == {
        'type': 'policy', 'policy_id': generic}
    # 只传 item 不传 location：门店+物料策略不兼容，回落通用策略
    resolved_other = service.resolve_policy(
        channel='retail', item_id=ITEM_ID, on_date='2026-12-15')
    assert resolved_other['top_policy_id'] == generic
    assert resolved_other['params']['display_lock_qty'] == 2
    # 生效日期之前不命中；渠道不匹配的门店策略不参与（仅通用策略命中）
    expired = service.resolve_policy(
        channel='ecommerce', location_id=LOCATION_ID, item_id=ITEM_ID,
        on_date='2025-12-31')
    assert expired['resolved'] is False
    assert expired['params']['display_lock_qty'] is None
    other_channel = service.resolve_policy(
        channel='b2b', location_id=LOCATION_ID, item_id=ITEM_ID,
        on_date='2026-12-15')
    assert [item['id'] for item in other_channel['matched_policies']] == [
        generic]


def test_resolve_policy_profile_default_fallback():
    _conn, ds = build_omni_conn(profile_overrides={
        'default_display_lock_qty': 4,
        'default_safety_buffer_qty': 6,
    })
    resolved = OmniPolicyService(ds).resolve_policy(
        channel='retail', location_id=LOCATION_ID, item_id=ITEM_ID,
        on_date='2026-12-15')
    assert resolved['resolved'] is False
    assert resolved['params']['display_lock_qty'] == 4
    assert resolved['params']['safety_buffer_qty'] == 6
    assert resolved['field_sources']['display_lock_qty']['type'] == \
        'profile_default'


def test_refresh_buffers_creates_upserts_and_is_idempotent():
    _conn, ds = build_omni_conn()
    policy_id = add_policy(ds, display_lock_ratio=0.2,
                           safety_buffer_days=2, sync_buffer_qty=0)
    add_balance(ds, 10)
    service = OmniPolicyService(ds)
    first = service.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail', avg_daily_sales=1.5, actor='tester')
    assert first['skipped'] is False
    assert first['on_hand'] == 10
    assert first['display_target'] == 2  # ceil(0.2 * 10)
    assert first['safety_target'] == 3   # ceil(2 * 1.5)
    rows = _reservations(ds)
    assert len(rows) == 2
    by_type = {row['demand_object_type']: row for row in rows}
    assert by_type['stock_display']['qty_reserved'] == 2
    assert by_type['stock_safety']['qty_reserved'] == 3
    assert by_type['stock_display']['reservation_key'] == \
        'display:%s:%s:%s:3' % (policy_id, LOCATION_ID, ITEM_ID)
    assert by_type['stock_display']['location_id'] == LOCATION_ID
    assert by_type['stock_display']['uom_id'] == 3

    # 重复刷新幂等：不新增行、不变更数量
    second = service.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail', avg_daily_sales=1.5, actor='tester')
    assert len(_reservations(ds)) == 2
    actions = {item['key'].split(':')[0]: item['action']
               for item in second['actions']}
    assert actions == {'display': 'unchanged', 'safety': 'unchanged'}

    # 策略修改后刷新：数量变化走预占服务同步，不新增 key
    ds.update('inventory_policies', policy_id, {
        'display_lock_qty': 4, 'updated_at': now()})
    third = service.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail', avg_daily_sales=1.5, actor='tester')
    assert third['display_target'] == 4
    by_type = {row['demand_object_type']: row
               for row in _reservations(ds)}
    assert by_type['stock_display']['qty_reserved'] == 4
    assert len(_reservations(ds)) == 2

    # 目标降为 0 时释放预占
    ds.update('inventory_policies', policy_id, {
        'display_lock_qty': None, 'display_lock_ratio': None,
        'safety_buffer_days': None, 'safety_buffer_qty': 0,
        'updated_at': now()})
    ds.execute(
        'UPDATE location_fulfillment_profiles SET '
        'default_display_lock_qty = 0, default_safety_buffer_qty = 0')
    service.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail', avg_daily_sales=0, actor='tester')
    active = [row for row in _reservations(ds)
              if row['status'] in ('open', 'partially_fulfilled')]
    assert active == []


def test_refresh_skips_non_shared_and_releases_existing():
    _conn, ds = build_omni_conn(profile_overrides={
        'share_policy': 'excluded'})
    add_policy(ds, display_lock_qty=2, safety_buffer_qty=1)
    add_balance(ds, 10)
    result = OmniPolicyService(ds).refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail')
    assert result['skipped'] is True
    assert result['reason'] == 'PROFILE_NOT_SHARED'
    assert result['display_target'] == 0
    assert _reservations(ds) == []

    # 共享门店先生成预占，再改为不共享 → 刷新释放既有缓冲
    _conn2, ds2 = build_omni_conn()
    add_policy(ds2, display_lock_qty=2, safety_buffer_qty=1)
    add_balance(ds2, 10)
    service2 = OmniPolicyService(ds2)
    service2.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail')
    assert len([row for row in _reservations(ds2)
                if row['status'] in ('open', 'partially_fulfilled')]) == 2
    profile_id = OmniProfileService(ds2).get_by_location(LOCATION_ID)['id']
    OmniProfileService(ds2).update_profile(
        profile_id, {'share_policy': 'excluded'}, actor='tester')
    skipped = service2.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail')
    assert skipped['skipped'] is True
    assert len(skipped.get('released', [])) == 2
    assert [row for row in _reservations(ds2)
            if row['status'] in ('open', 'partially_fulfilled')] == []


def test_reconcile_detects_fixes_drift_and_logs_audit():
    _conn, ds = build_omni_conn()
    policy_id = add_policy(ds, display_lock_qty=2, safety_buffer_qty=1)
    add_balance(ds, 10)
    service = OmniPolicyService(ds)
    service.refresh_buffers(
        org_id=ORG_ID, location_id=LOCATION_ID, item_id=ITEM_ID,
        channel='retail')
    # 人工改策略但不刷新 → 产生数量漂移
    ds.update('inventory_policies', policy_id, {
        'display_lock_qty': 4, 'updated_at': now()})
    dry = service.reconcile_reservations(
        location_ids=[LOCATION_ID], item_ids=[ITEM_ID], dry_run=True)
    assert dry['drift_count'] == 1
    assert dry['drifts'][0]['expected']['display'] == 4
    assert dry['drifts'][0]['actual']['display'] == 2
    assert ds.query(
        "SELECT COUNT(*) AS c FROM audit_logs "
        "WHERE action='INVENTORY_POLICY_DRIFT'"
    )[0]['c'] == 1  # 告警已落库（dry_run 也留痕可见）

    fixed = service.reconcile_reservations(
        location_ids=[LOCATION_ID], item_ids=[ITEM_ID], dry_run=False,
        actor='tester')
    assert fixed['drift_count'] == 1
    assert fixed['drifts'][0]['fixed'] is True
    by_type = {row['demand_object_type']: row for row in _reservations(ds)}
    assert by_type['stock_display']['qty_reserved'] == 4
    # 再次对账收敛：无漂移、不新增审计
    again = service.reconcile_reservations(
        location_ids=[LOCATION_ID], item_ids=[ITEM_ID], dry_run=False)
    assert again['drift_count'] == 0
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE action='INVENTORY_POLICY_DRIFT' "
        'ORDER BY id')
    assert len(audits) == 2  # dry_run 可见 + 修正留痕
    assert audits[0]['object_type'] == 'inventory_policy'
    assert audits[0]['object_id'] == LOCATION_ID
    assert audits[-1]['created_by'] == 'tester'


def test_calibration_after_count_refreshes_buffers_and_atp():
    from meta.services.omni_atp_service import OmniAtpService
    _conn, ds = build_omni_conn()
    add_policy(ds, display_lock_ratio=0.1, safety_buffer_qty=1)
    add_balance(ds, 10)
    service = OmniPolicyService(ds)
    first = service.reconcile_after_count(
        ORG_ID, LOCATION_ID, ITEM_ID, channel='retail', actor='tester')
    assert first['display_target'] == 1  # ceil(0.1*10)
    assert first['safety_target'] == 1
    atp_before = OmniAtpService(ds).compute_atp(
        LOCATION_ID, ITEM_ID, channel='retail')
    assert atp_before['atp'] == 8  # 10 - 1 - 1

    # 盘点后库存增加 → 校准重算缓冲与 ATP
    ds.execute('UPDATE inventory_balances SET qty_on_hand = 20')
    calibrated = service.reconcile_after_count(
        ORG_ID, LOCATION_ID, ITEM_ID, channel='retail', actor='tester',
        trigger='calibration')
    assert calibrated['trigger'] == 'calibration'
    assert calibrated['display_target'] == 2  # ceil(0.1*20)
    assert calibrated['safety_target'] == 1  # max(1, ceil(0.1*20)? ratio空)
    atp_after = OmniAtpService(ds).compute_atp(
        LOCATION_ID, ITEM_ID, channel='retail')
    assert atp_after['on_hand'] == 20
    assert atp_after['reserved_active'] == 3
    assert atp_after['atp'] == 17


def test_evaluate_rules_priority_stop_fallback_and_hit_log_idempotent():
    _conn, ds = build_omni_conn(shared_profile=False)
    service = OmniPolicyService(ds)
    rule_a = add_rule(
        ds, 'ROUTE_HIGH', 'route',
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
        {'type': 'select_store', 'params': {'location_id': LOCATION_ID}},
        priority=10, is_stop_on_match=1)
    rule_b = add_rule(
        ds, 'ROUTE_FALLBACK', 'route', {},
        {'type': 'select_warehouse', 'params': {'location_id': 8}},
        priority=20)
    result = service.evaluate_rules(
        'route', {'order_amount': 150, 'channel': 'retail'},
        channel='retail', trace_key='fol:1:route', biz_object_type='sales_order',
        biz_object_id=1)
    assert result['matched'] is True
    assert result['stopped'] is True
    assert result['applied_rule_ids'] == [rule_a]
    assert result['actions'][0]['type'] == 'select_store'
    assert rule_b not in result['applied_rule_ids']
    rows = ds.query("SELECT * FROM rule_hit_logs WHERE trace_key='fol:1:route'")
    assert len(rows) == 1
    assert rows[0]['rule_id'] == rule_a
    assert rows[0]['is_matched'] == 1
    assert rows[0]['outcome'] == 'applied'

    # 幂等重放：不重复写命中日志
    service.evaluate_rules(
        'route', {'order_amount': 150, 'channel': 'retail'},
        channel='retail', trace_key='fol:1:route', biz_object_type='sales_order',
        biz_object_id=1)
    assert len(ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key='fol:1:route'")) == 1

    # 条件不命中第一条 → 第二条空条件兜底命中
    second = service.evaluate_rules(
        'route', {'order_amount': 50, 'channel': 'retail'},
        channel='retail', trace_key='fol:2:route', biz_object_id=2)
    assert second['matched'] is True
    assert second['applied_rule_ids'] == [rule_b]
    assert second['stopped'] is False
    log_rows = ds.query("SELECT * FROM rule_hit_logs WHERE trace_key='fol:2:route' ORDER BY id")
    assert [row['outcome'] for row in log_rows] == ['skipped', 'applied']

    # 无规则命中：fallback 留痕（rule_id=0 参与幂等）
    fallback = service.evaluate_rules(
        'review', {'order_amount': 1}, trace_key='so:9:review',
        biz_object_id=9)
    assert fallback['matched'] is False
    assert fallback['outcome'] == 'fallback'
    fallback_rows = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key='so:9:review'")
    assert len(fallback_rows) == 1
    assert fallback_rows[0]['rule_id'] == 0
    assert fallback_rows[0]['rule_version'] == 0
    assert fallback_rows[0]['outcome'] == 'fallback'
    service.evaluate_rules('review', {'order_amount': 1},
                           trace_key='so:9:review', biz_object_id=9)
    assert len(ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key='so:9:review'")) == 1


def test_rule_dsl_validation_and_invalid_rule_skipped():
    _conn, ds = build_omni_conn(shared_profile=False)
    service = OmniPolicyService(ds)
    with pytest.raises(OmniError) as exc:
        service.validate_rule_payload(
            'route', {'all': [{'field': 'secret_field', 'op': 'eq',
                               'value': 1}]}, {'type': 'select_store'})
    assert exc.value.code == 'RULE_FIELD_NOT_ALLOWED'
    with pytest.raises(OmniError) as exc:
        service.validate_rule_payload(
            'after_sale', {}, {'type': 'select_store'})
    assert exc.value.code == 'RULE_ACTION_NOT_ALLOWED'
    with pytest.raises(OmniError) as exc:
        service.validate_rule_payload(
            'route', {'all': [{'field': 'order_amount', 'op': 'script',
                               'value': 'x'}]}, {'type': 'select_store'})
    assert exc.value.code == 'RULE_OP_NOT_ALLOWED'
    # 非法规则（绕过守卫直接入库）评估时跳过并记 skipped
    bad_rule = add_rule(
        ds, 'BAD_RULE', 'route',
        {'all': [{'field': 'secret_field', 'op': 'eq', 'value': 1}]},
        {'type': 'select_store'}, priority=1)
    result = service.evaluate_rules(
        'route', {'order_amount': 10}, trace_key='so:5:route', biz_object_id=5)
    assert bad_rule in result['skipped_invalid_rule_ids']
    assert result['matched'] is False
    rows = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key='so:5:route' "
        'ORDER BY id')
    outcomes = [row['outcome'] for row in rows]
    assert 'skipped' in outcomes and 'fallback' in outcomes


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
