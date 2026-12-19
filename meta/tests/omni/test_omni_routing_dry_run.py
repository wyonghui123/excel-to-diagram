# ALLOW_RAW_SQL: O-C4-T4 dry-run/preview 零副作用需对事实表做前后快照比对并直查 rule_hit_logs
# -*- coding: utf-8 -*-
"""全渠道 O-C4-T4 · 路由决策归因 / dry-run 零副作用 / force_location_id 硬过滤。"""
from __future__ import annotations

import json

import pytest

from meta.services.omni_common import OmniError
from meta.services.omni_profile_service import OmniProfileService
from meta.services.omni_read_model_service import OmniReadModelService
from meta.services.omni_routing_service import OmniRoutingService
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, ORG_ID, add_balance, add_rule, build_omni_conn,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'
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
        add_balance(ds, 10, location_id=OTHER_LOC, item_id=ITEM_ID,
                    org_id=OTHER_ORG)
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, status, created_at) "
        "VALUES (1, 'open', ?)", [MOMENT])
    conn.commit()
    return conn, ds


def _order(**overrides):
    data = {'order_id': 600, 'channel': 'retail', 'now': MOMENT,
            'delivery_mode': 'ship'}
    data.update(overrides)
    return data


def _line(qty=2, line_id=1, **overrides):
    data = {'fulfillment_line_id': line_id, 'item_id': ITEM_ID,
            'qty': qty}
    data.update(overrides)
    return data


def _add_route_rule(ds, **params):
    action_params = {'weights': {'time': 0.3, 'stock': 0.25, 'cost': 0.2,
                                 'capacity': 0.15, 'strategy': 0.1},
                     'allow_split': True}
    action_params.update(params)
    return add_rule(ds, 'ROUTE_ATTR_RULE', 'route', {},
                    {'type': 'select_store', 'params': action_params},
                    priority=1000)


def _snapshot(conn):
    names = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND (name LIKE 'fulfillment_%' OR name LIKE 'rule_hit_log%' "
        "OR name LIKE 'inventory_%' OR name = 'tasks')").fetchall()]
    snap = {}
    for name in sorted(names):
        snap[name] = [tuple(row) for row in conn.execute(
            'SELECT * FROM %s' % name).fetchall()]
    return snap


def test_preview_and_dry_run_leave_facts_unchanged():
    conn, ds = _setup(extra_profile=True)
    service = OmniRoutingService(ds)
    before = _snapshot(conn)

    preview = service.preview(_order(), [_line(2)])
    assert preview['status'] == 'selected'
    assert preview['dry_run'] is True
    assert preview['hit_log_trace_key'] is None

    dry = service.decide(_order(), [_line(2)], options={'dry_run': True})
    assert dry['status'] == 'selected'
    assert dry['dry_run'] is True
    assert dry['hit_log_trace_key'] is None
    assert dry['task_id'] is None

    noop = service.decide(_order(), [_line(2)], options={'preview': True})
    assert noop['status'] == 'selected'
    assert noop['dry_run'] is True

    after = _snapshot(conn)
    assert after == before


def test_attribution_fields_written_to_action_result_and_projected():
    conn, ds = _setup(extra_profile=True)
    rule_id = _add_route_rule(ds)
    service = OmniRoutingService(ds)
    result = service.decide(
        _order(distance_by_location={LOCATION_ID: 5, OTHER_LOC: 1}),
        [_line(2)])
    assert result['status'] == 'selected'
    assert result['selected_location_id'] == OTHER_LOC
    for candidate in result['candidates']:
        assert 'eligible' in candidate and 'excluded_reasons' in candidate
        assert set(candidate['score_breakdown']) == {
            'time', 'stock', 'cost', 'capacity', 'strategy'}
        assert candidate['rank'] in (1, 2) or candidate['rank'] is None
    assert result['excluded_best']['location_id'] == LOCATION_ID
    gap = result['decision_cost_gap']
    assert set(gap) == {'amount', 'currency', 'basis'}
    assert gap['currency'] == 'CNY'
    assert isinstance(gap['amount'], float)
    assert result['policy_reason']
    assert result['plan'][0]['rule_id'] == rule_id
    assert result['plan'][0]['policy_reason'] == result['policy_reason']

    logs = ds.query("SELECT * FROM rule_hit_logs WHERE rule_type = 'route'")
    assert len(logs) == 1
    detail = _tds.loads_json(logs[0]['action_result'])
    assert detail['excluded_best']['location_id'] == LOCATION_ID
    assert detail['decision_cost_gap'] == gap
    assert detail['policy_reason'] == result['policy_reason']
    assert all('eligible' in item and 'excluded_reasons' in item
               for item in detail['candidates'])

    read_model = OmniReadModelService(ds)
    kpi = read_model.routing_decision_kpi()
    assert kpi['total'] == 1
    assert kpi['with_gap'] == 1
    assert kpi['missing_gap'] == 0
    assert kpi['items'][0]['decision_cost_gap']['amount'] == gap['amount']

    # 历史日志无归因字段：按缺失处理，不回填
    legacy = json.dumps({'selected_location_id': LOCATION_ID,
                         'score_breakdown': {}})
    conn.execute(
        "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
        "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
        "action_result, decided_at) VALUES (0, 0, 'route', "
        "'fulfillment_order_line', 1, 'so:legacy:route', 1, 'applied', ?, ?)",
        [legacy, MOMENT])
    conn.commit()
    kpi2 = read_model.routing_decision_kpi()
    assert kpi2['total'] == 2
    assert kpi2['with_gap'] == 1
    assert kpi2['missing_gap'] == 1
    legacy_item = next(item for item in kpi2['items']
                       if item['trace_key'] == 'so:legacy:route')
    assert legacy_item['decision_cost_gap'] is None
    assert legacy_item['excluded_best'] is None
    assert legacy_item['policy_reason'] is None
    stored = ds.query(
        "SELECT action_result FROM rule_hit_logs WHERE trace_key = ?",
        ['so:legacy:route'])[0]['action_result']
    assert stored == legacy


def test_force_location_id_select_reject_infeasible_and_unauthorized():
    conn, ds = _setup(extra_profile=True)
    rule_id = _add_route_rule(ds)
    service = OmniRoutingService(ds)

    # 可行强制门店：选中并落库且记入 action_result
    forced = service.decide(
        _order(distance_by_location={LOCATION_ID: 5, OTHER_LOC: 1}),
        [_line(2)], options={'force_location_id': LOCATION_ID})
    assert forced['selected_location_id'] == LOCATION_ID
    assert forced['decision_key'] == 'rule:%s:v1:%s' % (rule_id, LOCATION_ID)
    row = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 1')[0]
    assert row['location_id'] == LOCATION_ID
    detail = _tds.loads_json(ds.query(
        "SELECT action_result FROM rule_hit_logs WHERE rule_type = 'route'"
    )[0]['action_result'])
    assert detail['selected_location_id'] == LOCATION_ID

    # 硬过滤失败：报错且不落库（无新日志、行未被改写）
    logs_before = ds.query(
        "SELECT COUNT(*) AS c FROM rule_hit_logs")[0]['c']
    with pytest.raises(OmniError) as exc_info:
        service.decide(_order(), [_line(20)],
                       options={'force_location_id': LOCATION_ID})
    assert exc_info.value.code == 'ROUTE_FORCE_LOCATION_INFEASIBLE'
    assert 'ATP_INSUFFICIENT' in exc_info.value.details[
        'excluded_reasons']
    assert ds.query(
        "SELECT COUNT(*) AS c FROM rule_hit_logs")[0]['c'] == logs_before
    row_after = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE id = 1')[0]
    assert row_after['location_id'] == LOCATION_ID

    # 不在候选范围：同样拒绝且不落库
    with pytest.raises(OmniError) as not_candidate:
        service.decide(_order(), [_line(2)],
                       options={'force_location_id': 999})
    assert not_candidate.value.code == 'ROUTE_FORCE_LOCATION_INFEASIBLE'
    assert not_candidate.value.details['excluded_reasons'] == [
        'LOCATION_NOT_CANDIDATE']

    # 越权强制门店：403 且不落库
    with pytest.raises(OmniError) as denied:
        service.decide(_order(), [_line(2)],
                       options={'force_location_id': OTHER_LOC,
                                'allowed_location_ids': [LOCATION_ID]})
    assert denied.value.code == 'OMNI_DATA_SCOPE_DENIED'
    assert denied.value.http_status == 403
    assert ds.query(
        "SELECT COUNT(*) AS c FROM rule_hit_logs")[0]['c'] == logs_before
    assert ds.query('SELECT location_id FROM fulfillment_order_lines '
                    'WHERE id = 1')[0]['location_id'] == LOCATION_ID
