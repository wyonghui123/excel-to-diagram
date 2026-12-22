# -*- coding: utf-8 -*-
"""P1-C 承运商回执：动作登记 + 编排回执时限（spec §6 / D24）。

覆盖：
  1. 回执只追加 `change_events`，不改交货单列（视图只读 + tracking_no 锁 readonly）
  2. 非发运态（staged）拒绝登记
  3. 回执未携带任何业务字段 → 拒绝
  4. 同 `advice_no` 幂等：重复登记返回同一 `event_id`，事件行数不变
  5. 无 `advice_no`（仅 tracking_no）→ 每次都是新事实
  6. 声明 → 快照：只有 ship 步带 `meta.followup`
  7. `advice_expected_at` = ship 完成时间 + `expect_advice_within_hours`
  8. 未声明 followup 的步骤不输出任何 advice 字段
  9. 收到回执 → `advice_received_at` 有值、`advice_overdue=False`
 10. 超时未回执 → `advice_overdue=True`，但 `jeopardy` 不受影响（§12-3 口径不变）
"""

import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from meta.core.datasource import get_data_source
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_schema import ensure_task_tables
from meta.services import shipment_advice_actions
from meta.services.fulfillment_action_registrations import register_fulfillment_actions
from meta.services.fulfillment_orchestration_service import (
    FulfillmentOrchestrationService,
)
from meta.services.fulfillment_templates import registry
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.shared.schema_subset import create_tables

ORDERS = 'fulfillment_orders'
LINES = 'fulfillment_order_lines'
RULES = 'fulfillment_routing_rules'

STUB_DDL = (
    'CREATE TABLE items (id INTEGER PRIMARY KEY, item_type VARCHAR(20))',
    'CREATE TABLE sales_orders (id INTEGER PRIMARY KEY)',
    'CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY)',
    'CREATE TABLE customer_accounts (id INTEGER PRIMARY KEY)',
    'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY)',
    'CREATE TABLE uoms (id INTEGER PRIMARY KEY)',
)

#: `shipments` 视图的最小等价（状态映射与 shipment.yaml 同口径，只保留本用例用到的列）
SHIPMENTS_VIEW = """
CREATE VIEW shipments AS
SELECT d.id, d.delivery_no, d.order_id, d.carrier_name, d.tracking_no, d.waybill_no,
       d.shipped_at AS actual_ship_date, d.arrived_at AS actual_arrival_date,
       CASE d.status
            WHEN 'released' THEN
                 CASE WHEN d.staged_at IS NOT NULL THEN 'staged' ELSE 'released' END
            WHEN 'arrived' THEN 'delivered'
            ELSE d.status END AS status,
       d.tenant_id
FROM deliveries d
WHERE d.doc_type = 'sales_delivery'
"""

ADVICE_EVENT = 'shipment.carrier_advice_received'


@pytest.fixture()
def ds(tmp_path):
    register_fulfillment_actions()
    db_path = tmp_path / 'p1_advice.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, [ORDERS, LINES, RULES, 'deliveries', 'change_events'])
        for ddl in STUB_DDL:
            conn.execute(ddl)
        conn.execute(SHIPMENTS_VIEW)
        for table in ('sales_orders', 'customer_accounts', 'type_definitions', 'uoms'):
            insert(conn, table, id=1)
        insert(conn, 'sales_order_lines', rows=[{'id': 1}, {'id': 2}, {'id': 3}])
        insert(conn, 'items', rows=[{'id': 100, 'item_type': 'goods'}])
        conn.commit()
    finally:
        conn.close()
    source = get_data_source('sqlite', database=str(db_path))
    source.execute('PRAGMA foreign_keys = OFF')
    with source.transaction():
        ensure_task_tables(source)
        ensure_task_event_tables(source)
    yield source


# ─────────────────────────────────────────────────────────────────────────────
# 造数 / 断言工具
# ─────────────────────────────────────────────────────────────────────────────

def _start_stock_order(ds):
    order_id = insert(ds, ORDERS, fulfillment_no='FO-ADVICE', order_id=1, site_id=1,
                      fulfillment_type='delivery').lastrowid
    insert(ds, LINES, fulfillment_order_id=order_id, fulfillment_line_no='1',
           order_line_id=1, item_id=100, uom_id=1, qty_requested=1)
    svc = FulfillmentOrchestrationService(ds)
    result = svc.start_for_order(order_id, created_by='tester')
    return svc, order_id, result['workflow_run_id']


def _delivery(ds, status='shipped', order_id=1, staged=False):
    values = {'delivery_no': 'DLV-ADVICE', 'doc_type': 'sales_delivery',
              'direction': 'outbound', 'status': status, 'order_id': order_id}
    if staged:
        values['staged_at'] = '2026-12-10T08:00:00'
    return insert(ds, 'deliveries', **values).lastrowid


def _advice_count(ds):
    return ds.execute(
        'SELECT COUNT(*) FROM change_events WHERE event_type = ?',
        (ADVICE_EVENT,)).fetchone()[0]


def _advice_row(ds, event_id):
    row = ds.execute('SELECT new_values FROM change_events WHERE id = ?',
                     (event_id,)).fetchone()
    return json.loads(row[0])


def _step(view, key):
    return next(step for step in view['steps'] if step['key'] == key)


def _register(ds, monkeypatch, payload, actor='carrier'):
    monkeypatch.setattr(shipment_advice_actions, '_get_ds', lambda: ds)
    return shipment_advice_actions.record_carrier_advice_handler(
        payload, {'actor': actor})


# ─────────────────────────────────────────────────────────────────────────────
# 1-5：动作登记（事实只落 change_events）
# ─────────────────────────────────────────────────────────────────────────────

def test_advice_writes_event_only(ds, monkeypatch):
    delivery_id = _delivery(ds)

    result = _register(ds, monkeypatch, {
        'shipment_id': delivery_id, 'advice_no': 'ADV-1', 'tracking_no': 'SF123',
        'carrier_name': '顺丰', 'eta': '2026-12-15T10:00:00'})

    assert result['success'] is True, result
    assert result['data']['idempotent'] is False
    assert _advice_count(ds) == 1
    values = _advice_row(ds, result['data']['event_id'])
    assert values['advice_no'] == 'ADV-1'
    assert values['tracking_no'] == 'SF123'
    assert values['registered_by'] == 'carrier'
    # 单据列不变（回执不改写发货事实）
    assert ds.execute('SELECT tracking_no FROM deliveries WHERE id = ?',
                      (delivery_id,)).fetchone()[0] is None


def test_advice_rejected_before_ship(ds, monkeypatch):
    delivery_id = _delivery(ds, status='released', staged=True)

    result = _register(ds, monkeypatch, {'shipment_id': delivery_id,
                                         'advice_no': 'ADV-2'})

    assert result['success'] is False
    assert 'staged' in result['message']
    assert _advice_count(ds) == 0


def test_advice_requires_at_least_one_field(ds, monkeypatch):
    delivery_id = _delivery(ds)

    result = _register(ds, monkeypatch, {'shipment_id': delivery_id})

    assert result['success'] is False
    assert 'advice_no' in result['message']
    assert _advice_count(ds) == 0


def test_advice_idempotent_by_advice_no(ds, monkeypatch):
    delivery_id = _delivery(ds)
    payload = {'shipment_id': delivery_id, 'advice_no': 'ADV-3',
               'tracking_no': 'SF123'}

    first = _register(ds, monkeypatch, payload)
    second = _register(ds, monkeypatch, payload)

    assert first['success'] and second['success']
    assert second['data']['idempotent'] is True
    assert second['data']['event_id'] == first['data']['event_id']
    assert _advice_count(ds) == 1


def test_advice_without_advice_no_is_new_fact(ds, monkeypatch):
    delivery_id = _delivery(ds)

    first, second = (_register(ds, monkeypatch,
                                {'shipment_id': delivery_id, 'tracking_no': 'SF123'})
                     for _ in range(2))

    assert first['data']['event_id'] != second['data']['event_id']
    assert _advice_count(ds) == 2


# ─────────────────────────────────────────────────────────────────────────────
# 6-10：声明 → 快照 → 编排进度
# ─────────────────────────────────────────────────────────────────────────────

def test_followup_declared_on_ship_step_only():
    for workflow_key in ('wf-fulfill-stock', 'wf-fulfill-mto', 'wf-fulfill-mixed'):
        nodes = registry()[workflow_key]['nodes']
        declaring = [node['node_id'] for node in nodes
                     if 'followup' in (node.get('meta') or {})]
        assert declaring == ['ship'], (workflow_key, declaring)
        ship = next(node for node in nodes if node['node_id'] == 'ship')
        assert ship['meta']['followup'] == {'expect_advice_within_hours': 48}


def test_advice_expected_at_uses_declared_hours(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    # 用当前时间起算，避免固定日期随系统时钟推移被判超期（48h 窗口）
    finished = datetime.now().isoformat(timespec='seconds')
    update(ds, 'tasks', {'workflow_node_id': 'ship', 'workflow_run_id': run_id},
           status='done', finished_at=finished)

    view = svc.orchestration_progress(order_id)
    ship = _step(view, 'ship')

    expected = (datetime.fromisoformat(finished)
                + timedelta(hours=48)).isoformat(timespec='seconds')
    assert ship['advice_expected_at'] == expected
    assert ship['advice_received_at'] is None
    assert ship['advice_overdue'] is False


def test_steps_without_declaration_have_no_advice_fields(ds):
    svc, order_id, _ = _start_stock_order(ds)

    view = svc.orchestration_progress(order_id)

    for key in ('pick', 'deliver'):
        step = _step(view, key)
        assert 'advice_expected_at' not in step
        assert 'advice_received_at' not in step
        assert 'advice_overdue' not in step
    # 未完成 ship（无完成时间）→ 有时限声明但无从起算
    assert _step(view, 'ship')['advice_expected_at'] is None


def test_advice_received_closes_overdue(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    delivery_id = _delivery(ds, order_id=order_id)
    update(ds, 'tasks', {'workflow_node_id': 'ship', 'workflow_run_id': run_id},
           status='done', finished_at='2026-12-12T09:00:00')
    _register(ds, monkeypatch, {'shipment_id': delivery_id, 'advice_no': 'ADV-4',
                                'tracking_no': 'SF777'})

    ship = _step(svc.orchestration_progress(order_id), 'ship')

    assert ship['advice_received_at'] is not None
    assert ship['advice_overdue'] is False


def test_advice_overdue_does_not_feed_jeopardy(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    delivery_id = _delivery(ds, order_id=order_id)
    overdue_finish = (datetime.now() - timedelta(days=5)).isoformat(timespec='seconds')
    update(ds, 'tasks', {'workflow_node_id': 'ship', 'workflow_run_id': run_id},
           status='done', finished_at=overdue_finish)

    before = svc.orchestration_progress(order_id)
    assert _step(before, 'ship')['advice_overdue'] is True

    # 回执只影响展示字段：登记回执后 `jeopardy` 档位不变（仍按 已耗时/Σ前置时长）
    _register(ds, monkeypatch, {'shipment_id': delivery_id, 'advice_no': 'ADV-5'})
    after = svc.orchestration_progress(order_id)
    assert _step(after, 'ship')['advice_overdue'] is False
    assert after['jeopardy'] == before['jeopardy']

# --- P2 PG 兼容（批 64）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
