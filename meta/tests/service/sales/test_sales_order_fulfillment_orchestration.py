# -*- coding: utf-8 -*-
"""T15 异步建行 / 拆行编排：幂等、行锁防超分、组合品确认时点判定。

依据 docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
§2.7.9.5 C4（N6 幂等键 / P2 额度校验）与 §2.7.14.1（U4 组合品）。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3
from contextlib import contextmanager

import pytest

from meta.services.sales_order_fulfillment_service import (
    BUNDLE_BACKORDER,
    BUNDLE_EXPLODE,
    BUNDLE_PRE_PACKED,
    BUNDLE_SINGLE,
    FulfillmentOrchestrationError,
    SalesOrderFulfillmentService,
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
    status TEXT DEFAULT 'released',
    workflow_run_id VARCHAR(200),
    planned_date TEXT,
    notes TEXT,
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
CREATE TABLE item_structures (
    id INTEGER PRIMARY KEY,
    item_id INTEGER,
    usage TEXT,
    status TEXT,
    bundle_fulfillment_policy TEXT,
    bundle_ship_mode TEXT,
    base_qty REAL DEFAULT 1
);
CREATE TABLE item_structure_lines (
    id INTEGER PRIMARY KEY,
    structure_id INTEGER,
    line_no INTEGER,
    component_item_id INTEGER,
    qty_per REAL,
    fixed_qty REAL
);
"""


class DataSource:
    """最小 DataSource：只实现服务用到的 query / execute / transaction。"""

    def __init__(self):
        from meta.tests import test_db_support as _tds
        self.conn = _tds.new_compat_conn('sales_order_fulfillment_orchestration.db')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        # 建行后同事务启动编排 run：需要 workflows / task_templates / workflow_runs / tasks
        # 且 publish_workflow 会校验节点 action_id 已注册（E14）
        from meta.services.fulfillment_action_registrations import register_fulfillment_actions
        from meta.core.task_schema import ensure_task_tables
        from meta.core.task_event_schema import ensure_task_event_tables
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
        cursor = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
            list(record.values()))
        return cursor.lastrowid

    @contextmanager
    def transaction(self):
        self.conn.execute('BEGIN')
        try:
            yield self
        except Exception:
            self.conn.rollback()
            raise
        self.conn.commit()


def _seed(ds):
    ds.execute('INSERT INTO sales_orders (id, customer_account_id) VALUES (1, 7)')
    ds.execute(
        'INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, qty) '
        'VALUES (11, 1, 100, 1, 10)')
    ds.execute(
        "INSERT INTO sales_order_schedules (id, order_id, line_id, schedule_kind, "
        "promised_qty, delivered_qty) VALUES (21, 1, 11, 'delivery', 5, 0)")
    ds.execute(
        "INSERT INTO fulfillment_orders (id, fulfillment_no, order_id, "
        "customer_account_id, status) VALUES (31, 'FO-1', 1, 7, 'released')")


def _bundle_line(ds, line_id, item_id, qty=5):
    ds.execute(
        'INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, qty) '
        'VALUES (?, 1, ?, 1, ?)', [line_id, item_id, qty])


def _structure(ds, item_id, policy='pre_packed_or_explode'):
    ds.execute(
        "INSERT INTO item_structures (id, item_id, usage, status, "
        "bundle_fulfillment_policy) VALUES (?, ?, 'sales', 'active', ?)",
        [item_id, item_id, policy])
    ds.execute(
        'INSERT INTO item_structure_lines (id, structure_id, line_no, '
        'component_item_id, qty_per) VALUES (?, ?, 1, ?, 1)',
        [item_id * 10 + 1, item_id, item_id + 1])


# ---------------------------------------------------------------- 幂等建行

def test_orchestration_failure_rolls_back_lines(monkeypatch):
    """D2：编排启动失败 → 行创建同事务回滚，不留半成品。"""
    ds = DataSource()
    _seed(ds)
    monkeypatch.setattr(
        'meta.services.fulfillment_orchestration_service.planning_config',
        lambda *args, **kwargs: {'merge_policy': 'first_wins',
                                 'severity': {}, 'channel_defaults': {}})
    svc = SalesOrderFulfillmentService(ds)

    with pytest.raises(FulfillmentOrchestrationError) as exc_info:
        svc.create_fulfillment_lines(
            21, 'routing-1', [{'qty_requested': 2, 'location_id': 1}])

    assert exc_info.value.rule == 'ORCHESTRATION_TEMPLATE_INVALID'
    assert ds.scalar('SELECT COUNT(*) FROM fulfillment_order_lines') == 0
    assert ds.scalar('SELECT COUNT(*) FROM workflow_runs') == 0
    assert ds.scalar(
        'SELECT workflow_run_id FROM fulfillment_orders WHERE id = 31') is None


def test_replay_same_decision_does_not_duplicate_lines():
    ds = DataSource()
    _seed(ds)
    svc = SalesOrderFulfillmentService(ds)

    first = svc.create_fulfillment_lines(
        21, 'routing-1', [{'qty_requested': 2, 'location_id': 1}])
    assert first['replayed'] is False
    assert len(first['lines']) == 1

    second = svc.create_fulfillment_lines(
        21, 'routing-1', [{'qty_requested': 2, 'location_id': 1}])
    assert second['replayed'] is True
    assert [x['id'] for x in second['lines']] == [x['id'] for x in first['lines']]
    assert ds.scalar(
        'SELECT COUNT(*) FROM fulfillment_order_lines WHERE schedule_line_id = 21') == 1
    assert ds.scalar(
        'SELECT orchestration_started_at FROM sales_order_schedules '
        'WHERE id = 21') is not None


def test_multi_line_decision_uses_derived_keys_and_replays():
    ds = DataSource()
    _seed(ds)
    svc = SalesOrderFulfillmentService(ds)

    lines = [{'qty_requested': 1, 'location_id': 1},
             {'qty_requested': 2, 'location_id': 2}]
    first = svc.create_fulfillment_lines(21, 'split-9', lines)
    assert [x['decision_key'] for x in first['lines']] == ['split-9#1', 'split-9#2']

    second = svc.create_fulfillment_lines(21, 'split-9', lines)
    assert second['replayed'] is True
    assert ds.scalar('SELECT COUNT(*) FROM fulfillment_order_lines') == 2


# ---------------------------------------------------------------- 防超分

def test_over_allocation_is_rejected():
    ds = DataSource()
    _seed(ds)
    svc = SalesOrderFulfillmentService(ds)
    svc.create_fulfillment_lines(21, 'first', [{'qty_requested': 4}])

    with pytest.raises(FulfillmentOrchestrationError) as err:
        svc.create_fulfillment_lines(21, 'second', [{'qty_requested': 2}])
    assert err.value.rule == 'FOL_SCHEDULE_OVER_ALLOCATED'
    assert err.value.details['used_qty'] == 4
    assert ds.scalar('SELECT COUNT(*) FROM fulfillment_order_lines') == 1


def test_two_workers_serialized_by_schedule_row_lock():
    """两个 worker 抢同一计划行额度：后者被额度校验拒绝，总量不超过承诺量。"""
    ds = DataSource()
    _seed(ds)
    svc = SalesOrderFulfillmentService(ds)
    svc.create_fulfillment_lines(21, 'worker-a', [{'qty_requested': 3}])

    with pytest.raises(FulfillmentOrchestrationError):
        svc.create_fulfillment_lines(21, 'worker-b', [{'qty_requested': 3}])
    total = ds.scalar(
        'SELECT COALESCE(SUM(qty_requested), 0) FROM fulfillment_order_lines '
        'WHERE schedule_line_id = 21 AND status NOT IN (\'cancelled\', \'rejected\')')
    assert total == 3


def test_non_delivery_schedule_cannot_build_lines():
    ds = DataSource()
    _seed(ds)
    ds.execute("UPDATE sales_order_schedules SET schedule_kind = 'billing' WHERE id = 21")
    svc = SalesOrderFulfillmentService(ds)
    with pytest.raises(FulfillmentOrchestrationError) as err:
        svc.create_fulfillment_lines(21, 'k', [{'qty_requested': 1}])
    assert err.value.rule == 'FOL_SCHEDULE_KIND_INVALID'


# ---------------------------------------------------------------- 组合品

def test_bundle_pre_packed_when_finished_goods_cover_qty():
    ds = DataSource()
    _seed(ds)
    _bundle_line(ds, 12, 900, qty=5)
    _structure(ds, 900, 'pre_packed_or_explode')
    svc = SalesOrderFulfillmentService(ds)

    decision = svc.resolve_bundle_decision(12, available_qty=5, phase='confirm')
    assert decision['decision'] == BUNDLE_PRE_PACKED
    assert decision['components']


def test_bundle_explodes_at_confirmation_when_finished_goods_short():
    ds = DataSource()
    _seed(ds)
    _bundle_line(ds, 12, 900, qty=5)
    _structure(ds, 900, 'pre_packed_or_explode')
    svc = SalesOrderFulfillmentService(ds)

    decision = svc.resolve_bundle_decision(12, available_qty=2, phase='confirm')
    assert decision['decision'] == BUNDLE_EXPLODE


def test_bundle_does_not_re_explode_during_fulfillment():
    ds = DataSource()
    _seed(ds)
    _bundle_line(ds, 12, 900, qty=5)
    _structure(ds, 900, 'pre_packed_or_explode')
    svc = SalesOrderFulfillmentService(ds)

    # 确认时成品够 → 成品履约（无子行）
    assert svc.resolve_bundle_decision(12, available_qty=5, phase='confirm')['decision'] \
        == BUNDLE_PRE_PACKED
    # 履约中成品变少也不二次展开
    later = svc.resolve_bundle_decision(12, available_qty=0, phase='fulfillment')
    assert later['decision'] == BUNDLE_PRE_PACKED
    assert later['reused'] is True


def test_bundle_explode_policy_always_explodes_and_reuses_children():
    ds = DataSource()
    _seed(ds)
    _bundle_line(ds, 12, 900, qty=5)
    _structure(ds, 900, 'explode_only')
    svc = SalesOrderFulfillmentService(ds)

    assert svc.resolve_bundle_decision(12, available_qty=99, phase='confirm')['decision'] \
        == BUNDLE_EXPLODE
    # 已有子行 → 履约中沿用展开，不重复判定
    ds.execute(
        'INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, qty, '
        'parent_line_id) VALUES (99, 1, 901, 1, 5, 12)')
    later = svc.resolve_bundle_decision(12, available_qty=0, phase='fulfillment')
    assert later['decision'] == BUNDLE_EXPLODE
    assert later['reason'] == 'children_already_expanded'


def test_bundle_backorder_policy_keeps_line_when_short():
    ds = DataSource()
    _seed(ds)
    _bundle_line(ds, 12, 900, qty=5)
    _structure(ds, 900, 'pre_packed_or_backorder')
    svc = SalesOrderFulfillmentService(ds)

    decision = svc.resolve_bundle_decision(12, available_qty=1, phase='confirm')
    assert decision['decision'] == BUNDLE_BACKORDER


def test_plain_item_is_single_line_decision():
    ds = DataSource()
    _seed(ds)
    _bundle_line(ds, 12, 555, qty=5)
    svc = SalesOrderFulfillmentService(ds)

    decision = svc.resolve_bundle_decision(12, available_qty=0)
    assert decision['decision'] == BUNDLE_SINGLE


# --- P2 PG 兼容（批 54）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
