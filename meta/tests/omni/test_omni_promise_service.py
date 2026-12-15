# ALLOW_RAW_SQL: 承诺重算/短拣/重派单测在内存库建履约行与任务最小表并直查副作用
# -*- coding: utf-8 -*-
"""全渠道 O2-T4 · 承诺重算/短拣替代/超时重派测试。"""
from __future__ import annotations

import json

import pytest
from flask import Flask

from meta.api.omni_api import init_services, omni_bp, omni_compat_bp
from meta.services.auth_middleware import token_blacklist_service
from meta.services.omni_common import parse_date
from meta.services.omni_profile_service import OmniProfileService
from meta.services.omni_promise_service import OmniPromiseService
from meta.services.token_service import TokenService
from meta.tests.omni.omni_fixtures import (
    ITEM_ID, LOCATION_ID, OTHER_LOCATION_ID, OTHER_ORG_ID, add_balance,
    add_rule, build_omni_conn,
)

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'

EXTRA_TABLES = """
CREATE TABLE IF NOT EXISTS fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    fulfillment_line_no VARCHAR(40) NOT NULL DEFAULT 'FL',
    order_line_id INTEGER NOT NULL DEFAULT 1,
    item_id INTEGER,
    uom_id INTEGER DEFAULT 3,
    location_id INTEGER,
    qty_requested REAL NOT NULL DEFAULT 0,
    qty_fulfilled REAL NOT NULL DEFAULT 0,
    qty_cancelled REAL NOT NULL DEFAULT 0,
    status VARCHAR(30) DEFAULT 'pending',
    short_reason VARCHAR(200),
    split_reason VARCHAR(32),
    parent_line_id INTEGER,
    decision_key VARCHAR(120),
    decided_at DATETIME,
    promised_ship_date DATE,
    promised_delivery_date DATE,
    status_reason VARCHAR(200),
    cancelled_at DATETIME,
    picked_up_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), title VARCHAR(200),
    description TEXT, type VARCHAR(200), status VARCHAR(200),
    priority VARCHAR(200), executor_type VARCHAR(200),
    task_kind VARCHAR(40), inputs TEXT, created_by VARCHAR(200),
    created_at DATETIME
);
"""


def _setup(add_other_store: bool = False, other_stock=None):
    conn, ds = build_omni_conn(profile_overrides={
        'is_instant_delivery_enabled': False})
    conn.executescript(EXTRA_TABLES)
    add_balance(ds, 10)
    if add_other_store:
        OmniProfileService(ds).create_profile({
            'org_id': OTHER_ORG_ID, 'location_id': OTHER_LOCATION_ID,
            'ownership_type': 'direct', 'share_policy': 'shared',
            'is_ship_from_store_enabled': True, 'is_bopis_enabled': True,
            'effective_from': '2026-01-01',
        }, actor='tester')
        if other_stock is not None:
            add_balance(ds, other_stock, location_id=OTHER_LOCATION_ID,
                        item_id=ITEM_ID, org_id=OTHER_ORG_ID)
    return conn, ds


def _insert_line(conn, line_id: int, qty: float = 5,
                 location_id: int = LOCATION_ID, item_id: int = ITEM_ID,
                 status: str = 'pending', promised_ship=None,
                 promised_delivery=None, fulfilled: float = 0,
                 cancelled: float = 0, order_id: int = 700):
    conn.execute(
        "INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, "
        "fulfillment_line_no, order_line_id, item_id, uom_id, location_id, "
        "qty_requested, qty_fulfilled, qty_cancelled, status, "
        "promised_ship_date, promised_delivery_date, created_at, tenant_id) "
        "VALUES (?, ?, ?, 1, ?, 3, ?, ?, ?, ?, ?, ?, ?, "
        "'2026-12-15 09:00:00', 1)",
        [line_id, order_id, 'FL-%s' % line_id, item_id, location_id, qty,
         fulfilled, cancelled, status, promised_ship, promised_delivery])


def test_recalculate_promises_updates_unshipped_and_skips_shipped():
    conn, ds = _setup()
    profile = OmniProfileService(ds).get_by_location(LOCATION_ID)
    OmniProfileService(ds).update_profile(
        profile['id'], {'cutoff_time': '18:00'}, actor='tester')
    _insert_line(conn, 10, qty=2, promised_ship='2026-12-10',
                 promised_delivery='2026-12-11')
    _insert_line(conn, 11, qty=2, status='shipped',
                 promised_ship='2026-12-10', promised_delivery='2026-12-11')
    conn.commit()
    result = OmniPromiseService(ds).recalculate_promises(
        fulfillment_order_id=700, reason='atp_changed',
        moment='2026-12-15 19:00:00')
    assert [item['fulfillment_line_id'] for item in result['changed']] == [10]
    entry = result['changed'][0]
    assert entry['original_promised_ship_date'] == '2026-12-10'
    assert parse_date(entry['new_promised_ship_date']) == '2026-12-16'
    assert result['skipped'][0]['fulfillment_line_id'] == 11
    assert result['skipped'][0]['reason'] == 'ALREADY_SHIPPED_OR_CLOSED'
    line10 = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 10')[0]
    line11 = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 11')[0]
    assert parse_date(line10['promised_ship_date']) == '2026-12-16'
    assert parse_date(line11['promised_ship_date']) == '2026-12-10'
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'promise_recalc'")
    assert len(tasks) == 1
    inputs = json.loads(tasks[0]['inputs'])
    assert inputs['fulfillment_line_id'] == 10
    assert inputs['reason'] == 'atp_changed'
    assert inputs['original_promised_ship_date'] == '2026-12-10'


def test_recalculate_promises_blocks_without_atp():
    conn, ds = _setup()
    _insert_line(conn, 12, qty=50, promised_ship='2026-12-10',
                 promised_delivery='2026-12-11')
    conn.commit()
    result = OmniPromiseService(ds).recalculate_promises(
        fulfillment_order_id=700, reason='atp_changed', moment=MOMENT)
    assert result['changed'] == []
    need = result['needs_redispatch'][0]
    assert need['fulfillment_line_id'] == 12
    assert 'ATP_INSUFFICIENT' in need['reasons']
    line = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 12')[0]
    assert parse_date(line['promised_ship_date']) == '2026-12-10'
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'promise_recalc'")
    assert len(tasks) == 1
    assert json.loads(tasks[0]['inputs'])['action'] == 'needs_redispatch'


def test_short_pick_reallocate_splits_to_other_store_with_atp():
    conn, ds = _setup(add_other_store=True, other_stock=10)
    _insert_line(conn, 20, qty=5)
    conn.commit()
    result = OmniPromiseService(ds).report_short_pick(
        20, 2, reason='damaged', strategy='re_allocate', moment=MOMENT)
    assert result['status'] == 'applied'
    assert result['action'] == 're_allocate'
    detail = result['result']
    assert detail['mode'] == 'split'
    child = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE id = ?',
        [detail['new_line_id']])[0]
    assert child['parent_line_id'] == 20
    assert child['qty_requested'] == 2
    assert child['location_id'] == OTHER_LOCATION_ID
    assert child['split_reason'] == 'insufficient_inventory'
    original = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE id = 20')[0]
    assert original['qty_requested'] == 3
    assert original['short_reason'] == 'damaged'
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'store_short_pick' "
        "AND code LIKE 'short_pick:fol:20:%'")
    assert len(tasks) == 1 and tasks[0]['status'] == 'pending'
    logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'redispatch' "
        'AND trace_key = ?', [result['trace_key']])
    assert len(logs) == 1 and logs[0]['outcome'] == 'applied'


def test_short_pick_reallocate_blocks_atp_and_keeps_line_open():
    conn, ds = _setup(add_other_store=True, other_stock=0)
    _insert_line(conn, 21, qty=5)
    conn.commit()
    result = OmniPromiseService(ds).report_short_pick(
        21, 2, reason='damaged', strategy='re_allocate', moment=MOMENT)
    assert result['status'] == 'blocked'
    assert 'ATP_INSUFFICIENT' in result['result']['infeasible_reasons']
    line = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 21')[0]
    assert line['qty_requested'] == 5 and line['status'] == 'pending'
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines '
        'WHERE parent_line_id = 21')[0]['c'] == 0
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'store_short_pick'")
    assert len(tasks) == 2
    assert all(row['status'] == 'pending' for row in tasks)


def test_short_pick_substitute_same_cross_store_atp_consent():
    other_item = ITEM_ID + 5
    other_item2 = ITEM_ID + 6
    other_item3 = ITEM_ID + 7
    conn, ds = _setup(add_other_store=True, other_stock=0)
    add_balance(ds, 5, item_id=other_item)
    add_balance(ds, 10, location_id=OTHER_LOCATION_ID, item_id=other_item2,
                org_id=OTHER_ORG_ID)
    for line_id in (30, 31, 32, 33):
        _insert_line(conn, line_id, qty=5)
    conn.commit()
    service = OmniPromiseService(ds)
    same = service.report_short_pick(
        30, 2, strategy='substitute_item', substitute_item_id=other_item,
        consent=True, moment=MOMENT)
    assert same['status'] == 'applied'
    assert same['result']['proposal']['scope'] == 'same_store'
    same_child = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE id = ?',
        [same['result']['new_line_id']])[0]
    assert same_child['item_id'] == other_item
    assert same_child['parent_line_id'] == 30
    assert same_child['split_reason'] == 'customer_request'
    cross = service.report_short_pick(
        31, 2, strategy='substitute_item', substitute_item_id=other_item2,
        consent=True, moment=MOMENT)
    assert cross['status'] == 'applied'
    assert cross['result']['proposal']['scope'] == 'cross_store'
    cross_child = ds.query(
        'SELECT * FROM fulfillment_order_lines WHERE id = ?',
        [cross['result']['new_line_id']])[0]
    assert cross_child['location_id'] == OTHER_LOCATION_ID
    assert cross_child['item_id'] == other_item2
    none_res = service.report_short_pick(
        32, 2, strategy='substitute_item', substitute_item_id=other_item3,
        consent=True, moment=MOMENT)
    assert none_res['status'] == 'blocked'
    assert none_res['result']['reason'] == 'SUBSTITUTE_UNAVAILABLE'
    assert ds.query(
        'SELECT qty_requested FROM fulfillment_order_lines WHERE id = 32'
    )[0]['qty_requested'] == 5
    pending = service.report_short_pick(
        33, 2, strategy='substitute_item', substitute_item_id=other_item,
        consent=None, moment=MOMENT)
    assert pending['status'] == 'pending_consent'
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines '
        'WHERE parent_line_id = 33')[0]['c'] == 0


def test_short_pick_cancel_and_refund_idempotent():
    conn, ds = _setup()
    _insert_line(conn, 40, qty=4)
    _insert_line(conn, 41, qty=1)
    conn.commit()
    service = OmniPromiseService(ds)
    first = service.report_short_pick(
        40, 2, reason='out_of_stock', strategy='cancel_and_refund',
        moment=MOMENT)
    assert first['status'] == 'applied'
    refund = first['result']['refund_request']
    assert refund['idempotency_key'] == 'order:700:line:40:cancel'
    line = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 40')[0]
    assert line['qty_cancelled'] == 2 and line['status'] == 'pending'
    replay = service.report_short_pick(
        40, 2, reason='out_of_stock', strategy='cancel_and_refund',
        moment=MOMENT)
    assert replay['result']['idempotent'] is True
    assert ds.query(
        'SELECT qty_cancelled FROM fulfillment_order_lines WHERE id = 40'
    )[0]['qty_cancelled'] == 2
    logs = ds.query(
        "SELECT * FROM rule_hit_logs "
        "WHERE trace_key = 'order:700:line:40:cancel'")
    assert len(logs) == 1
    full = service.report_short_pick(
        41, 1, reason='out_of_stock', strategy='cancel_and_refund',
        moment=MOMENT)
    line41 = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 41')[0]
    assert line41['status'] == 'cancelled' and line41['cancelled_at']
    assert full['result']['line_status'] == 'cancelled'


def test_timeout_redispatch_reroutes_via_rule_and_logs():
    conn, ds = _setup(add_other_store=True, other_stock=10)
    add_rule(ds, 'TIMEOUT_REROUTE', 'redispatch',
             {'all': [{'field': 'delay_minutes', 'op': 'gte',
                       'value': 60}]},
             {'type': 'reroute_order', 'params': {}}, priority=10)
    _insert_line(conn, 50, qty=2, status='picking',
                 promised_ship='2026-12-14', promised_delivery='2026-12-15')
    _insert_line(conn, 51, qty=2, status='picking',
                 promised_ship='2026-12-20', promised_delivery='2026-12-21')
    conn.commit()
    result = OmniPromiseService(ds).redispatch_overdue(
        moment='2026-12-15 10:00:00', location_id=LOCATION_ID,
        order={'channel': 'retail'})
    assert result['evaluated'] == 1
    item = result['results'][0]
    assert item['fulfillment_line_id'] == 50
    assert item['status'] == 'applied'
    assert item['rule']['matched'] is True
    assert item['result']['location_id'] == OTHER_LOCATION_ID
    line50 = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 50')[0]
    line51 = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 51')[0]
    assert line50['location_id'] == OTHER_LOCATION_ID
    assert parse_date(line50['promised_ship_date']) != '2026-12-14'
    assert line51['location_id'] == LOCATION_ID
    assert parse_date(line51['promised_ship_date']) == '2026-12-20'
    logs = ds.query(
        "SELECT * FROM rule_hit_logs WHERE trace_key = ?",
        [item['trace_key']])
    assert len(logs) == 1
    assert logs[0]['rule_type'] == 'redispatch'
    assert logs[0]['outcome'] == 'applied'


def test_timeout_redispatch_blocked_creates_task_without_closing_line():
    conn, ds = _setup(add_other_store=True, other_stock=0)
    add_rule(ds, 'TIMEOUT_REROUTE', 'redispatch',
             {'all': [{'field': 'delay_minutes', 'op': 'gte',
                       'value': 60}]},
             {'type': 'reroute_order', 'params': {}}, priority=10)
    _insert_line(conn, 60, qty=2, status='picking',
                 promised_ship='2026-12-14', promised_delivery='2026-12-15')
    conn.commit()
    result = OmniPromiseService(ds).redispatch_overdue(
        moment='2026-12-15 10:00:00', location_id=LOCATION_ID,
        order={'channel': 'retail'})
    assert result['evaluated'] == 1
    assert result['blocked_count'] == 1
    item = result['results'][0]
    assert item['status'] == 'blocked'
    line = ds.query('SELECT * FROM fulfillment_order_lines WHERE id = 60')[0]
    assert line['location_id'] == LOCATION_ID
    assert parse_date(line['promised_ship_date']) == '2026-12-14'
    assert line['status'] == 'picking'
    tasks = ds.query(
        "SELECT * FROM tasks WHERE code = 'redispatch:fol:60:manual'")
    assert len(tasks) == 1 and tasks[0]['status'] == 'pending'


def test_promise_api_smoke(monkeypatch):
    conn, ds = _setup(add_other_store=True, other_stock=10)
    _insert_line(conn, 70, qty=5, promised_ship='2026-12-14',
                 promised_delivery='2026-12-15')
    conn.commit()
    state = {'user': {'user_id': 1, 'username': 'omni_admin',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(TokenService, 'verify_token',
                        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(omni_bp)
    app.register_blueprint(omni_compat_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer omni-test-token'})
    recalc = client.post('/api/omni/fulfillment/promises/recalc', json={
        'fulfillment_line_ids': [70], 'now': MOMENT,
        'reason': 'atp_changed'})
    assert recalc.status_code == 200
    assert recalc.get_json()['data']['changed'][0][
        'fulfillment_line_id'] == 70
    short = client.post('/api/omni/fulfillment/short-picks', json={
        'fulfillment_line_id': 70, 'short_qty': 1, 'reason': 'damaged',
        'strategy': 're_allocate', 'now': MOMENT})
    assert short.status_code == 200
    assert short.get_json()['data']['status'] == 'applied'
    redispatch = client.post('/api/omni/fulfillment/redispatch', json={
        'now': '2026-12-16 10:00:00', 'location_id': LOCATION_ID})
    assert redispatch.status_code == 200
    assert 'evaluated' in redispatch.get_json()['data']
