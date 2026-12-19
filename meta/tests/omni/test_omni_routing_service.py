# ALLOW_RAW_SQL: 路由单测在内存库建 fulfillment_order_lines/tasks 最小表并直查决策副作用
# -*- coding: utf-8 -*-
"""全渠道 O2-T2 · 路由硬过滤/5 维打分/tie-break/拆单与仓回落/决策落库测试。"""
from __future__ import annotations

import json

import pytest

from meta.services.omni_common import now
from meta.services.omni_profile_service import OmniProfileService
from meta.services.omni_routing_service import OmniRoutingService
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, ORG_ID, add_balance, add_policy, add_rule,
    build_omni_conn,
)

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'
OTHER_ITEM = ITEM_ID + 1
OTHER_LOC = 8
OTHER_ORG = 2

EXTRA_TABLES = """
CREATE TABLE IF NOT EXISTS fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER,
    decision_key VARCHAR(128),
    decided_at DATETIME,
    promised_ship_date DATE,
    promised_delivery_date DATE,
    split_reason VARCHAR(64),
    parent_line_id INTEGER,
    status VARCHAR(20) DEFAULT 'open',
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), title VARCHAR(200),
    description TEXT, type VARCHAR(200), status VARCHAR(200),
    priority VARCHAR(200), executor_type VARCHAR(200), inputs TEXT,
    created_at DATETIME
);
"""


def _setup(extra_profile: bool = False):
    conn, ds = build_omni_conn(profile_overrides={
        'is_instant_delivery_enabled': False})
    conn.executescript(EXTRA_TABLES)
    add_balance(ds, 10)
    if extra_profile:
        OmniProfileService(ds).create_profile({
            'org_id': OTHER_ORG, 'location_id': OTHER_LOC,
            'ownership_type': 'direct', 'share_policy': 'shared',
            'is_ship_from_store_enabled': True, 'is_bopis_enabled': True,
            'effective_from': '2026-01-01',
        }, actor='tester')
    return conn, ds


def _order(**overrides):
    data = {'order_id': 500, 'channel': 'retail', 'now': MOMENT,
            'delivery_mode': 'ship'}
    data.update(overrides)
    return data


def _line(qty=2, item_id=ITEM_ID, line_id=1, **overrides):
    data = {'fulfillment_line_id': line_id, 'item_id': item_id, 'qty': qty}
    data.update(overrides)
    return data


def test_hard_filters_capability_share_cutoff_capacity_atp_distance():
    _conn, ds = _setup()
    service = OmniRoutingService(ds)
    profile = OmniProfileService(ds).get_by_location(LOCATION_ID)
    profile_id = int(profile['id'])
    base_order = _order(candidate_locations=[LOCATION_ID])

    # 基线：可行
    ok = service.preview(base_order, [_line(2)])
    assert ok['status'] == 'selected'
    assert ok['selected_location_id'] == LOCATION_ID
    assert ok['selected']['feasible'] is True
    assert set(ok['selected']['score_breakdown']) == {
        'time', 'stock', 'cost', 'capacity', 'strategy'}

    # 暂停档案 → 淘汰
    OmniProfileService(ds).transition(profile_id, 'pause', reason='盘点',
                                      actor='tester')
    paused = service.preview(base_order, [_line(1)])
    assert paused['status'] == 'hold_order'
    assert 'PROFILE_NOT_ACTIVE' in paused['candidates'][0]['infeasible_reasons']
    OmniProfileService(ds).transition(profile_id, 'resume', actor='tester')

    # 能力关闭
    OmniProfileService(ds).update_profile(
        profile_id, {'is_ship_from_store_enabled': False}, actor='tester')
    no_cap = service.preview(base_order, [_line(1)])
    assert 'CAPABILITY_NOT_ENABLED' in \
        no_cap['candidates'][0]['infeasible_reasons']
    OmniProfileService(ds).update_profile(
        profile_id, {'is_ship_from_store_enabled': True}, actor='tester')

    # 非共享
    OmniProfileService(ds).update_profile(
        profile_id, {'share_policy': 'excluded'}, actor='tester')
    not_shared = service.preview(base_order, [_line(1)])
    assert 'PROFILE_NOT_SHARED' in \
        not_shared['candidates'][0]['infeasible_reasons']
    OmniProfileService(ds).update_profile(
        profile_id, {'share_policy': 'shared'}, actor='tester')

    # ATP 不足
    low_atp = service.preview(base_order, [_line(20)])
    assert 'ATP_INSUFFICIENT' in low_atp['candidates'][0]['infeasible_reasons']

    # 截单 + need_by 今日无法满足
    OmniProfileService(ds).update_profile(
        profile_id, {'cutoff_time': '18:00'}, actor='tester')
    cutoff = service.preview(_order(
        candidate_locations=[LOCATION_ID], now='2026-12-15 19:00:00',
        need_by='2026-12-15'), [_line(1)])
    reasons = cutoff['candidates'][0]['infeasible_reasons']
    assert 'CUTOFF_OR_NEED_BY_MISSED' in reasons
    assert 'SLA_NEED_BY_EXCEEDED' in reasons

    # 产能：2 行 > 日产能 1
    OmniProfileService(ds).update_profile(
        profile_id, {'daily_capacity_qty': 1}, actor='tester')
    cap = service.preview(base_order, [_line(1, line_id=1),
                                       _line(1, line_id=2)])
    assert 'CAPACITY_EXCEEDED' in cap['candidates'][0]['infeasible_reasons']
    OmniProfileService(ds).update_profile(
        profile_id, {'daily_capacity_qty': None}, actor='tester')

    # 距离上限
    add_rule(ds, 'ROUTE_MAX_DIST', 'route', {},
             {'type': 'select_store',
              'params': {'max_distance_km': 5, 'weights': {
                  'time': 0.3, 'stock': 0.25, 'cost': 0.2,
                  'capacity': 0.15, 'strategy': 0.1}}},
             priority=10)
    too_far = service.preview(_order(candidate_locations=[
        {'location_id': LOCATION_ID, 'distance_km': 10}]), [_line(1)])
    assert 'DISTANCE_EXCEEDED' in \
        too_far['candidates'][0]['infeasible_reasons']


def test_scoring_tie_break_and_preview_no_side_effects():
    _conn, ds = _setup(extra_profile=True)
    add_balance(ds, 10, location_id=OTHER_LOC, item_id=ITEM_ID,
                org_id=OTHER_ORG)
    service = OmniRoutingService(ds)
    # 同分 → tie-break distance 升序 → location_id 升序
    tie = service.preview(_order(distance_by_location={7: 0, 8: 0}), [_line(2)])
    assert tie['selected_location_id'] in (7, 8)
    chosen = tie['selected_location_id']
    same = [item for item in tie['candidates'] if item['feasible']]
    same.sort(key=lambda item: (-item['score'], item['distance_km'],
                                item['location_id']))
    assert chosen == same[0]['location_id']
    # 距离更近者胜出（time/cost 维度）
    near = service.preview(_order(distance_by_location={7: 10, 8: 2}),
                           [_line(2)])
    assert near['selected_location_id'] == 8
    # preview 不写规则命中日志
    assert ds.query('SELECT COUNT(*) AS c FROM rule_hit_logs')[0]['c'] == 0


def test_decide_writes_line_decision_rule_hit_and_is_idempotent():
    conn, ds = _setup()
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, status, created_at) "
        "VALUES (1, 'open', ?)", [now()])
    conn.commit()
    service = OmniRoutingService(ds)
    rule_id = add_rule(
        ds, 'ROUTE_DEFAULT_TEST', 'route', {},
        {'type': 'select_store', 'params': {
            'weights': {'time': 0.3, 'stock': 0.25, 'cost': 0.2,
                        'capacity': 0.15, 'strategy': 0.1},
            'allow_split': True}},
        priority=1000)
    preview = service.preview(_order(), [_line(2)])
    assert preview['rule']['id'] == rule_id
    assert preview['decision_key'] == 'rule:%s:v1:7' % rule_id
    assert ds.query('SELECT COUNT(*) AS c FROM rule_hit_logs')[0]['c'] == 0

    decided = service.decide(_order(), [_line(2)])
    assert decided['status'] == 'selected'
    assert decided['selected_location_id'] == LOCATION_ID
    row = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 1')[0]
    assert row['location_id'] == LOCATION_ID
    assert row['decision_key'] == 'rule:%s:v1:7' % rule_id
    assert row['decided_at'] == MOMENT
    assert row['promised_ship_date'] == '2026-12-15'
    assert row['promised_delivery_date'] == '2026-12-15'
    logs = ds.query('SELECT * FROM rule_hit_logs')
    assert len(logs) == 1
    assert logs[0]['rule_id'] == rule_id
    assert logs[0]['outcome'] == 'applied'
    detail = _tds.loads_json(logs[0]['action_result'])
    assert detail['selected_location_id'] == LOCATION_ID
    assert detail['score_breakdown']
    # 幂等重放同 trace_key 不重复写命中日志
    service.decide(_order(), [_line(2)])
    assert ds.query('SELECT COUNT(*) AS c FROM rule_hit_logs')[0]['c'] == 1


def test_split_fallback_warehouse_and_hold_task():
    conn, ds = _setup(extra_profile=True)
    service = OmniRoutingService(ds)
    # 拆单：line1 只有 loc7 有货，line2（另一物料）只有 loc8 有货
    add_balance(ds, 4, location_id=OTHER_LOC, item_id=OTHER_ITEM,
                org_id=OTHER_ORG)
    ds.execute("UPDATE inventory_balances SET qty_on_hand = 4 "
               "WHERE location_id = ? AND item_id = ?", [LOCATION_ID, ITEM_ID])
    split = service.preview(_order(), [
        _line(4, item_id=ITEM_ID, line_id=1),
        _line(4, item_id=OTHER_ITEM, line_id=2)])
    assert split['status'] == 'split'
    assert split['split_reason'] == 'split_by_location'
    assert [entry['location_id'] for entry in split['line_decisions']] == [7, 8]

    # 仓回落：唯一候选 ATP 不足，配置 fallback_location_id=8（loc8 有 10 库存）
    add_rule(ds, 'ROUTE_FALLBACK', 'route', {},
             {'type': 'select_store',
              'params': {'candidate_locations': [LOCATION_ID],
                         'fallback_location_id': OTHER_LOC,
                         'weights': {'time': 0.3, 'stock': 0.25, 'cost': 0.2,
                                     'capacity': 0.15, 'strategy': 0.1}}},
             priority=10, is_stop_on_match=0)
    # loc8 给 20 件库存以支持大单回落
    add_balance(ds, 20, location_id=OTHER_LOC, item_id=ITEM_ID,
                org_id=OTHER_ORG)
    fallback = service.preview(_order(), [_line(20)])
    assert fallback['status'] == 'fallback_warehouse'
    assert fallback['selected_location_id'] == OTHER_LOC

    # 无回落且单行不可拆 → hold_order + task（decide 落 task；preview 不落）
    _conn2, ds2 = _setup()
    ds2.execute("UPDATE inventory_balances SET qty_on_hand = 1 WHERE location_id = ?", [LOCATION_ID])
    service2 = OmniRoutingService(ds2)
    preview_hold = service2.preview(_order(order_id=900), [_line(5)])
    assert preview_hold['status'] == 'hold_order'
    assert preview_hold['task_id'] is None
    assert ds2.query('SELECT COUNT(*) AS c FROM tasks')[0]['c'] == 0
    decided_hold = service2.decide(_order(order_id=900), [_line(5)])
    assert decided_hold['status'] == 'hold_order'
    assert decided_hold['task_id']
    assert ds2.query('SELECT COUNT(*) AS c FROM tasks')[0]['c'] == 1
    logs = ds2.query('SELECT * FROM rule_hit_logs')
    assert len(logs) == 1 and logs[0]['outcome'] == 'blocked'
