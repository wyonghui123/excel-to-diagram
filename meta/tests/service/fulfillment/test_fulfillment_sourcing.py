# -*- coding: utf-8 -*-
"""T16 履约寻源决策：规则优先级、单点/拆单可解释、决策留痕与落执行。

依据 docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
§6.5（寻源决策规则优先级）与 §9.2 T16（规则求值 + 决策依据留痕）。
"""
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3
from contextlib import contextmanager

import pytest

from meta.core.fulfillment_source_profile import FulfillmentProfileError
from meta.services.fulfillment_order_service import (
    FulfillmentOrderError,
    FulfillmentOrderService,
)
from meta.services.fulfillment_sourcing_service import (
    DECISION_SINGLE,
    DECISION_SPLIT,
    DECISION_UNFULFILLABLE,
    FulfillmentSourcingService,
    SourcingDecisionError,
)

SCHEMA = """
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    customer_account_id INTEGER,
    status TEXT DEFAULT 'confirmed'
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    parent_line_id INTEGER,
    status TEXT DEFAULT 'open'
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER DEFAULT 1,
    order_id INTEGER,
    line_id INTEGER,
    plant_location_id INTEGER,
    schedule_kind TEXT,
    status TEXT DEFAULT 'planned',
    promised_qty REAL,
    delivered_qty REAL DEFAULT 0,
    orchestration_started_at TEXT,
    updated_at TEXT
);
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY,
    fulfillment_no TEXT,
    order_id INTEGER,
    customer_account_id INTEGER,
    site_id INTEGER,
    fulfillment_type TEXT DEFAULT 'delivery',
    source_object_type TEXT,
    source_object_id INTEGER,
    execution_channel TEXT,
    direction TEXT,
    source_profile_key TEXT,
    status TEXT DEFAULT 'released',
    workflow_run_id VARCHAR(200),
    planned_date TEXT,
    notes TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE UNIQUE INDEX uidx_fulfillment_order_source
    ON fulfillment_orders(source_object_type, source_object_id, execution_channel)
    WHERE source_object_type IS NOT NULL;
CREATE TABLE fulfillment_source_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_key TEXT NOT NULL,
    source_object_type TEXT,
    source_line_object_type TEXT,
    allowed_channels TEXT,
    enabled INTEGER DEFAULT 1,
    default_direction TEXT,
    completion_basis TEXT,
    acceptance_source TEXT,
    service_settlement_mode TEXT,
    open_qty_action TEXT,
    validate_action TEXT,
    writeback_action TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY,
    fulfillment_order_id INTEGER,
    fulfillment_line_no TEXT,
    order_line_id INTEGER,
    parent_line_id INTEGER,
    split_seq INTEGER DEFAULT 1,
    change_version INTEGER DEFAULT 1,
    superseded_by_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    location_id INTEGER,
    lot_id INTEGER,
    qty_requested REAL,
    qty_allocated REAL DEFAULT 0,
    qty_shipped REAL DEFAULT 0,
    qty_fulfilled REAL DEFAULT 0,
    qty_cancelled REAL DEFAULT 0,
    qty_backordered REAL DEFAULT 0,
    status TEXT DEFAULT 'pending',
    promised_ship_date TEXT,
    promised_delivery_date TEXT,
    split_reason TEXT,
    status_reason TEXT,
    schedule_line_id INTEGER,
    allocated_available_qty REAL,
    decision_key TEXT,
    decided_at TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE UNIQUE INDEX uidx_fulfillment_order_line_decision
    ON fulfillment_order_lines(tenant_id, schedule_line_id, decision_key)
    WHERE schedule_line_id IS NOT NULL AND decision_key IS NOT NULL;
"""


class DataSource:
    def __init__(self):
        self.conn = _p2_mem_conn()
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        # 落行后同事务启动编排 run（M1 接线）：需要工作流表 + 已注册动作
        from meta.core.task_event_schema import ensure_task_event_tables
        from meta.core.task_schema import ensure_task_tables
        from meta.services.fulfillment_action_registrations import register_fulfillment_actions
        register_fulfillment_actions()
        ensure_task_tables(self)
        ensure_task_event_tables(self)

    def query(self, sql, params=()):
        return [dict(row) for row in self.conn.execute(sql, list(params))]

    def execute(self, sql, params=()):
        return self.conn.execute(sql, list(params))

    def scalar(self, sql, params=()):
        row = self.conn.execute(sql, list(params)).fetchone()
        return row[0] if row else None

    def table_exists(self, table_name):
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,)).fetchone() is not None

    def get_table_columns(self, table_name):
        columns = {}
        for row in self.conn.execute('PRAGMA table_info(%s)' % table_name):
            columns[row[1]] = {'type': row[2], 'required': row[3] == 1,
                               'default': row[4], 'primary_key': row[5] == 1}
        return columns

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def insert(self, table, record):
        columns = ', '.join(record.keys())
        placeholders = ', '.join('?' for _ in record)
        return self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
            list(record.values())).lastrowid

    @contextmanager
    def transaction(self):
        try:
            yield self
        except Exception:
            self.conn.rollback()
            raise
        self.conn.commit()


class AvailabilityStub:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def eligible_locations(self, org_id, item_id, **kwargs):
        self.calls.append({'org_id': org_id, 'item_id': item_id, **kwargs})
        return list(self.rows)


class ReservationRecorder:
    def __init__(self):
        self.payloads = []

    def create_reservation(self, payload):
        self.payloads.append(dict(payload))
        return {'reservation': {'id': len(self.payloads)}, 'created': True}


def _candidate(location_id, available, lead=None, distance=None, cost=0.0,
               priority=None):
    return {
        'location_id': location_id,
        'available_qty': available,
        'lead_time_hours': lead,
        'distance_km': distance,
        'shipping_cost': cost,
        'priority': priority,
    }


def _demand(qty, **extra):
    data = {'qty': qty, 'org_id': 1, 'item_id': 100, 'uom_id': 1,
            'schedule_line_id': 21, 'sales_order_line_id': 11, 'order_id': 1}
    data.update(extra)
    return data


# ---------------------------------------------------------------- 单点优先

def test_single_point_preferred_even_if_costlier():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(10), [
        _candidate(1, 10, lead=10, distance=100, cost=100),
        _candidate(2, 5, lead=1, distance=1, cost=0),
    ])
    assert decision['decision'] == DECISION_SINGLE
    assert decision['single_point'] is True
    assert decision['allocations'][0]['location_id'] == 1
    assert decision['shortfall_qty'] == 0
    assert [t['rule'] for t in decision['rule_trace']] == [1, 2, 3, 4, 5]
    assert decision['rule_trace'][0]['passed'] is True
    assert decision['rule_trace'][4]['applicable'] is False
    assert '单点满足整单' in decision['explanation']


def test_single_point_ranking_lead_time_then_cost():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(10), [
        _candidate(1, 10, lead=2, distance=5, cost=30),
        _candidate(2, 10, lead=2, distance=5, cost=10),
        _candidate(3, 10, lead=5, distance=1, cost=1),
    ])
    assert decision['allocations'][0]['location_id'] == 2


# ---------------------------------------------------------------- 拆单

def test_split_when_no_single_point_covers():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(10), [
        _candidate(1, 6, lead=2, cost=10),
        _candidate(2, 6, lead=1, cost=10),
    ])
    assert decision['decision'] == DECISION_SPLIT
    assert decision['split_reason'] == 'multi_location'
    assert decision['allocated_qty'] == 10
    assert [a['location_id'] for a in decision['allocations']] == [2, 1]
    assert [a['qty'] for a in decision['allocations']] == [6, 4]
    assert decision['rule_trace'][0]['passed'] is False
    assert decision['rule_trace'][4]['applicable'] is True
    assert decision['rule_trace'][4]['passed'] is True
    assert '拆' in decision['explanation']


def test_split_prefers_availability_to_reduce_legs():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(10), [
        _candidate(1, 4, lead=1, cost=0),
        _candidate(2, 8, lead=20, cost=0),
    ])
    assert decision['decision'] == DECISION_SPLIT
    assert [a['location_id'] for a in decision['allocations']] == [2, 1]
    assert [a['qty'] for a in decision['allocations']] == [8, 2]


def test_split_blocked_when_benefit_below_extra_cost():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(
        _demand(10),
        [_candidate(1, 4, cost=0), _candidate(2, 4, cost=100),
         _candidate(3, 4, cost=100)],
        split_config={'shortfall_penalty_per_unit': 1})
    assert decision['decision'] == DECISION_SINGLE
    assert len(decision['allocations']) == 1
    assert decision['allocations'][0]['location_id'] == 1
    assert decision['shortfall_qty'] == 6
    assert decision['rule_trace'][4]['passed'] is False


def test_split_allowed_when_benefit_exceeds_extra_cost():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(
        _demand(10),
        [_candidate(1, 4, cost=0), _candidate(2, 4, cost=100),
         _candidate(3, 4, cost=100)],
        split_config={'shortfall_penalty_per_unit': 100})
    assert decision['decision'] == DECISION_SPLIT
    assert decision['allocated_qty'] == 10
    assert decision['rule_trace'][4]['passed'] is True


def test_unfulfillable_when_all_candidates_empty():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(5), [_candidate(1, 0), _candidate(2, 0)])
    assert decision['decision'] == DECISION_UNFULFILLABLE
    assert decision['allocations'] == []
    assert decision['shortfall_qty'] == 5
    assert '无法寻源' in decision['explanation']


# ---------------------------------------------------------------- 候选来源

def test_candidates_loaded_from_availability_with_profiles():
    availability = AvailabilityStub([
        {'location_id': 1, 'available': 3},
        {'location_id': 2, 'available': 8},
    ])
    svc = FulfillmentSourcingService(None, availability_service=availability)
    decision = svc.decide(
        _demand(6),
        location_profiles={
            1: {'lead_time_hours': 1, 'shipping_cost': 10},
            2: {'lead_time_hours': 5, 'shipping_cost': 0},
        })
    assert availability.calls[0]['item_id'] == 100
    assert decision['decision'] == DECISION_SINGLE
    assert decision['allocations'][0]['location_id'] == 2


def test_digest_is_deterministic_for_same_inputs():
    svc = FulfillmentSourcingService(None)
    candidates = [_candidate(1, 10, lead=1)]
    first = svc.decide(_demand(5), candidates)
    second = svc.decide(_demand(5), candidates)
    third = svc.decide(_demand(6), candidates)
    assert first['inputs_digest'] == second['inputs_digest']
    assert first['inputs_digest'] != third['inputs_digest']


# ---------------------------------------------------------------- 决策留痕

def test_decision_audit_payload_contains_rule_trace(monkeypatch):
    captured = {}

    def fake_audit(data_source, object_type, object_id, action, **kwargs):
        captured.update({'object_type': object_type, 'object_id': object_id,
                         'action': action, 'extra': kwargs.get('extra')})
        return True

    monkeypatch.setattr(
        'meta.core.audit_service.write_business_audit', fake_audit)
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(
        _demand(10), [_candidate(1, 6, lead=1), _candidate(2, 6, lead=2)],
        audit=True)
    assert decision['audit_written'] is True
    assert captured['object_type'] == 'fulfillment_order_line'
    assert captured['object_id'] == 21
    assert captured['action'] == 'SOURCING_DECISION'
    assert captured['extra']['decision'] == DECISION_SPLIT
    assert captured['extra']['rule_trace']
    assert captured['extra']['allocations']


def test_decision_audit_failure_does_not_raise(monkeypatch):
    def broken_audit(*args, **kwargs):
        raise RuntimeError('audit down')

    monkeypatch.setattr(
        'meta.core.audit_service.write_business_audit', broken_audit)
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(5), [_candidate(1, 5)], audit=True)
    assert decision['audit_written'] is False
    assert decision['decision'] == DECISION_SINGLE


# ---------------------------------------------------------------- 落执行

def _seed_execution(ds):
    ds.execute('INSERT INTO sales_orders (id, customer_account_id) VALUES (1, 7)')
    ds.execute(
        'INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, qty) '
        'VALUES (11, 1, 100, 1, 20)')
    ds.execute(
        "INSERT INTO sales_order_schedules (id, order_id, line_id, schedule_kind, "
        "promised_qty, delivered_qty) VALUES (21, 1, 11, 'delivery', 20, 0)")
    ds.execute(
        "INSERT INTO fulfillment_orders (id, fulfillment_no, order_id, "
        "customer_account_id, status) VALUES (31, 'FO-1', 1, 7, 'released')")


def test_apply_decision_creates_lines_and_reservations():
    ds = DataSource()
    _seed_execution(ds)
    reservations = ReservationRecorder()
    svc = FulfillmentSourcingService(
        ds, reservation_service=reservations)
    decision = svc.decide(_demand(10), [
        _candidate(1, 6, lead=1), _candidate(2, 6, lead=2)])

    result = svc.apply_decision(21, decision, audit=False)

    assert result['replayed'] is False
    assert len(result['lines']) == 2
    assert all(line['split_reason'] == 'multi_location'
               for line in result['lines'])
    assert [line['allocated_available_qty'] for line in result['lines']] == [6, 6]
    assert ds.scalar(
        'SELECT COUNT(*) FROM fulfillment_order_lines WHERE schedule_line_id = 21') == 2

    assert len(reservations.payloads) == 2
    first = reservations.payloads[0]
    assert first['demand_object_type'] == 'fulfillment_line'
    assert first['demand_object_id'] == result['lines'][0]['id']
    assert first['qty_reserved'] == result['lines'][0]['qty_requested']
    assert first['location_id'] == result['lines'][0]['location_id']
    assert first['peg_type'] == 'hard'
    assert first['reservation_key'].startswith('sourcing:')
    assert result['decision_key'] in first['reservation_key']


def test_apply_decision_replay_keeps_lines_and_reservation_keys():
    ds = DataSource()
    _seed_execution(ds)
    reservations = ReservationRecorder()
    svc = FulfillmentSourcingService(ds, reservation_service=reservations)
    decision = svc.decide(_demand(10), [
        _candidate(1, 6, lead=1), _candidate(2, 6, lead=2)])

    first = svc.apply_decision(21, decision, audit=False)
    second = svc.apply_decision(21, decision, audit=False)

    assert second['replayed'] is True
    assert [line['id'] for line in second['lines']] == [
        line['id'] for line in first['lines']]
    assert ds.scalar('SELECT COUNT(*) FROM fulfillment_order_lines') == 2
    keys = [payload['reservation_key'] for payload in reservations.payloads]
    assert keys[:2] == keys[2:]


def test_apply_unfulfillable_decision_raises():
    svc = FulfillmentSourcingService(None)
    decision = svc.decide(_demand(5), [_candidate(1, 0)])
    with pytest.raises(SourcingDecisionError) as err:
        svc.apply_decision(21, decision)
    assert err.value.rule == 'SRC_NO_ALLOCATION'


def test_qty_validation_and_availability_requirement():
    svc = FulfillmentSourcingService(None)
    with pytest.raises(SourcingDecisionError) as err:
        svc.decide({'qty': 0})
    assert err.value.rule == 'SRC_QTY_INVALID'
    with pytest.raises(SourcingDecisionError) as err:
        svc.decide({'qty': 5})
    assert err.value.rule == 'SRC_CANDIDATES_REQUIRED'


# ---------------------------------------------------------------- 履约单来源（v495）


def _order_ds():
    """仅含销售订单与来源配置表的内存库。"""
    ds = DataSource()
    ds.execute('INSERT INTO sales_orders (id, customer_account_id) VALUES (1, 7)')
    return ds


def _seed_profile(ds, profile_key='transfer_ship', source_object_type='transfer_order',
                  channels='["ship"]', direction='outbound'):
    ds.execute(
        "INSERT INTO fulfillment_source_profiles "
        "(profile_key, source_object_type, source_line_object_type, allowed_channels, "
        " enabled, default_direction, completion_basis, acceptance_source) "
        "VALUES (?, ?, 'transfer_order_line', ?, 1, ?, 'fulfilled_qty', 'none')",
        [profile_key, source_object_type, channels, direction])


def test_create_order_legacy_double_writes_sales_source_and_channel_mapping():
    """只传 order_id + fulfillment_type 时双写销售订单来源，通道按类型映射。"""
    ds = _order_ds()
    svc = FulfillmentOrderService(ds)
    cases = (('delivery', 'ship'), ('pickup', 'pickup'),
             ('onsite', 'onsite'), ('remote', 'remote'))

    for fulfillment_type, channel in cases:
        result = svc.create_fulfillment_order(
            {'order_id': 1, 'fulfillment_type': fulfillment_type})
        assert result['source_object_type'] == 'sales_order'
        assert result['source_object_id'] == 1
        assert result['direction'] == 'outbound'
        assert result['source_profile_key'] is None
        assert result['execution_channel'] == channel

        row = ds.query(
            'SELECT * FROM fulfillment_orders WHERE id = ?', [result['id']])[0]
        assert row['source_object_type'] == 'sales_order'
        assert row['source_object_id'] == 1
        assert row['direction'] == 'outbound'
        assert row['source_profile_key'] is None
        assert row['execution_channel'] == channel


def test_create_order_explicit_source_uses_profile():
    """显式来源走 profile：profile_key 与 direction 取自配置行。"""
    ds = _order_ds()
    _seed_profile(ds, direction='outbound')
    svc = FulfillmentOrderService(ds)

    result = svc.create_fulfillment_order({
        'order_id': 1, 'fulfillment_type': 'delivery',
        'source_object_type': 'transfer_order', 'source_object_id': 9001,
    })

    assert result['source_object_type'] == 'transfer_order'
    assert result['source_object_id'] == 9001
    assert result['execution_channel'] == 'ship'
    assert result['direction'] == 'outbound'
    assert result['source_profile_key'] == 'transfer_ship'


def test_create_order_unknown_source_fails_closed():
    """显式来源但 profile 缺失：原样抛 FulfillmentProfileError（不包成 FO 错误）。"""
    ds = _order_ds()
    svc = FulfillmentOrderService(ds)

    with pytest.raises(FulfillmentProfileError) as err:
        svc.create_fulfillment_order({
            'order_id': 1, 'fulfillment_type': 'delivery',
            'source_object_type': 'transfer_order', 'source_object_id': 9001,
        })
    assert err.value.code == 'SOURCE_PROFILE_MISSING'


def test_create_order_source_pair_must_be_both_or_neither():
    ds = _order_ds()
    svc = FulfillmentOrderService(ds)

    with pytest.raises(FulfillmentOrderError) as err:
        svc.create_fulfillment_order({
            'order_id': 1, 'fulfillment_type': 'delivery',
            'source_object_type': 'transfer_order',
        })
    assert err.value.rule == 'FO_SOURCE_PAIR_REQUIRED'


def test_create_order_rejects_inbound_with_ship_or_pickup():
    ds = _order_ds()
    _seed_profile(ds)
    svc = FulfillmentOrderService(ds)

    with pytest.raises(FulfillmentOrderError) as err:
        svc.create_fulfillment_order({
            'order_id': 1, 'fulfillment_type': 'delivery',
            'source_object_type': 'transfer_order', 'source_object_id': 9001,
            'execution_channel': 'ship', 'direction': 'inbound',
        })
    assert err.value.rule == 'FO_SOURCE_CHANNEL_INVALID'


def test_create_order_same_source_and_channel_is_duplicate():
    ds = _order_ds()
    svc = FulfillmentOrderService(ds)
    svc.create_fulfillment_order({'order_id': 1, 'fulfillment_type': 'delivery'})

    with pytest.raises(FulfillmentOrderError) as err:
        svc.create_fulfillment_order(
            {'order_id': 1, 'fulfillment_type': 'delivery'})
    assert err.value.rule == 'FO_SOURCE_DUPLICATE'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
