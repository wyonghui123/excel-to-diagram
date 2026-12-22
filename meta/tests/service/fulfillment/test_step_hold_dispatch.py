# -*- coding: utf-8 -*-
"""P1-A 步骤级 hold：声明快照 / 三态分派 / 引擎拦截 / 释放重推（spec §4 / §9）。

覆盖：
  1. loader 把 `holds:` 盖章到节点 `meta.hold_codes`（`step: '*'` 只给系统保留码）
  2. `holds:` 声明校验（未知 step / stop_in_progress 非 bool / `*` 非系统码 / 保留码）
  3. `pending` + hold → 不提升（advance_run 回执 `HOLD_ACTIVE:<code>`）；释放后重推
  4. `ready` + hold → 拒绝认领（`HOLD_ACTIVE`，409 语义）
  5. `in_progress` + stop hold → 置 `blocked`；释放 → 回 `in_progress` 并重推
  6. 终态 + hold → 只记事件（不改状态）
  7. `meta.compensating=true` 的任务拒绝挂 hold（回执 skipped，不落事件）
  8. 未声明的 hold 码 → `HOLD_NAME_UNKNOWN`；generic hold 默认 `record` 不阻断
  9. `orchestration_progress()['holds']` 明细（声明 + 活跃态 + 影响任务）
"""

import copy
import json
import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.core.task_assignment import AssignmentError, claim_task
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_hold import (
    HOLD_MODE_RECORD,
    active_hold_modes,
    hold_task,
    stop_hold_codes,
)
from meta.core.task_schema import ensure_task_tables
from meta.core.workflow_engine import advance_run, list_run_tasks
from meta.services.fulfillment_action_registrations import register_fulfillment_actions
from meta.services.fulfillment_orchestration_service import (
    HOLD_NAME_UNKNOWN,
    FulfillmentOrchestrationService,
    OrchestrationStartError,
)
from meta.services.fulfillment_templates import (
    OrchestrationTemplateError,
    SCHEMA_FILE,
    _validate_declaration,
    load_orchestration,
    registry,
)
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


@pytest.fixture()
def ds(tmp_path):
    register_fulfillment_actions()
    db_path = tmp_path / 'p1_hold.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, [ORDERS, LINES, RULES])
        for ddl in STUB_DDL:
            conn.execute(ddl)
        for table in ('sales_orders', 'customer_accounts', 'type_definitions', 'uoms'):
            insert(conn, table, id=1)
        insert(conn, 'sales_order_lines', rows=[{'id': 1}, {'id': 2}, {'id': 3}])
        insert(conn, 'items', rows=[{'id': 100, 'item_type': 'goods'},
                                    {'id': 200, 'item_type': 'service'}])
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
# 造数
# ─────────────────────────────────────────────────────────────────────────────

def _start_stock_order(ds):
    """建单（无规则 → channel_defaults 降级 stock）+ 启动编排。"""
    order_id = insert(ds, ORDERS, fulfillment_no='FO-HOLD', order_id=1, site_id=1,
                      fulfillment_type='delivery').lastrowid
    insert(ds, LINES, fulfillment_order_id=order_id, fulfillment_line_no='1',
           order_line_id=1, item_id=100, uom_id=1, qty_requested=1)
    svc = FulfillmentOrchestrationService(ds)
    result = svc.start_for_order(order_id, created_by='tester')
    return svc, order_id, result['workflow_run_id']


def _by_node(tasks, node_id):
    return next(task for task in tasks if task['workflow_node_id'] == node_id)


def _status(ds, task_id):
    return ds.execute('SELECT status FROM tasks WHERE id = ?', (task_id,)).fetchone()[0]


def _empty_effects():
    return {'deferred': [], 'suspended': [], 'record_only': [], 'skipped': []}


# ─────────────────────────────────────────────────────────────────────────────
# 1/2：声明快照与校验
# ─────────────────────────────────────────────────────────────────────────────

def test_loader_stamps_hold_codes_into_node_meta():
    stock = registry()['wf-fulfill-stock']
    nodes = {node['node_id']: node for node in stock['nodes']}

    assert nodes['ship']['meta']['hold_codes'] == ['change_in_progress', 'ship_hold']
    assert nodes['pick']['meta']['hold_codes'] == ['change_in_progress',
                                                  'inventory_short']
    # `step: '*'` 的系统保留码落在每个步骤（变更窗口作用于当前处理步）
    assert nodes['deliver']['meta']['hold_codes'] == ['change_in_progress']
    service_nodes = {n['node_id']: n
                     for n in registry()['wf-fulfill-service']['nodes']}
    assert service_nodes['onsite']['meta']['hold_codes'] == ['change_in_progress']


def _assert_holds_invalid(mutator):
    data = copy.deepcopy(load_orchestration())
    mutator(data['holds'])
    with pytest.raises(OrchestrationTemplateError):
        _validate_declaration(data, SCHEMA_FILE.parent)


def test_holds_declaration_validation():
    def _unknown_step(holds):
        holds['bad_step_hold'] = {'step': 'not_a_step'}

    def _non_bool(holds):
        holds['ship_hold']['stop_in_progress'] = 'yes'

    def _star_without_system(holds):
        holds['ship_hold']['step'] = '*'

    def _reserved_without_system(holds):
        holds['change_in_progress']['system'] = False

    for mutator in (_unknown_step, _non_bool, _star_without_system,
                    _reserved_without_system):
        _assert_holds_invalid(mutator)


# ─────────────────────────────────────────────────────────────────────────────
# 3：pending 不提升 → 释放后重推
# ─────────────────────────────────────────────────────────────────────────────

def test_pending_task_not_promoted_until_release(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = list_run_tasks(ds, run_id)
    pick, ship = _by_node(tasks, 'pick'), _by_node(tasks, 'ship')
    update(ds, 'tasks', {'id': pick['id']}, status='done')

    applied = svc.apply_hold(order_id, 'ship_hold', reason='库存待确认', actor='tester')
    assert applied['hold_code'] == 'ship_hold'
    assert applied['stop_in_progress'] is True
    assert [e['task_id'] for e in applied['effects']['deferred']] == [ship['id']]

    advanced = advance_run(ds, run_id)
    assert ship['id'] not in advanced['promoted']
    assert advanced['blocked_reasons'][ship['id']] == 'HOLD_ACTIVE:ship_hold'
    assert _status(ds, ship['id']) == 'pending'

    # 幂等：同 (task, hold_code) 已有活跃 hold 即跳过，不重复落事件
    again = svc.apply_hold(order_id, 'ship_hold')
    assert again['effects'] == _empty_effects()

    released = svc.release_hold(order_id, 'ship_hold', actor='tester')
    assert released['released'] == 1
    assert released['reactivated'] == 0
    assert released['promoted'] == [ship['id']]
    assert _status(ds, ship['id']) == 'ready'


# ─────────────────────────────────────────────────────────────────────────────
# 4：ready 拒绝认领
# ─────────────────────────────────────────────────────────────────────────────

def test_ready_task_rejects_claim(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    advanced = advance_run(ds, run_id)
    pick = _by_node(list_run_tasks(ds, run_id), 'pick')
    assert pick['id'] in advanced['promoted']

    svc.apply_hold(order_id, 'inventory_short', reason='库存未锁定')
    with pytest.raises(AssignmentError, match='HOLD_ACTIVE.*inventory_short'):
        claim_task(ds, pick['id'], 'tester')

    # generic 端点（mode=record）不阻断执行
    hold_task(ds, pick['id'], hold_code='manual_note')
    assert stop_hold_codes(ds, pick['id']) == ['inventory_short']
    assert active_hold_modes(ds, pick['id'])['manual_note'] == HOLD_MODE_RECORD


# ─────────────────────────────────────────────────────────────────────────────
# 5：执行中置 blocked → 释放回 in_progress
# ─────────────────────────────────────────────────────────────────────────────

def test_in_progress_task_suspended_and_released_back(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    ship = _by_node(list_run_tasks(ds, run_id), 'ship')
    update(ds, 'tasks', {'id': ship['id']}, status='in_progress')

    applied = svc.apply_hold(order_id, 'ship_hold', reason='承运商待确认', actor='tester')
    assert [e['task_id'] for e in applied['effects']['suspended']] == [ship['id']]
    assert _status(ds, ship['id']) == 'blocked'

    released = svc.release_hold(order_id, 'ship_hold', actor='tester')
    assert released['released'] == 1
    assert released['reactivated'] == 1
    assert _status(ds, ship['id']) == 'in_progress'


# ─────────────────────────────────────────────────────────────────────────────
# 6/7：终态只记录 / compensating 拒绝
# ─────────────────────────────────────────────────────────────────────────────

def test_terminal_task_only_records_event(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    ship = _by_node(list_run_tasks(ds, run_id), 'ship')
    update(ds, 'tasks', {'id': ship['id']}, status='done')

    applied = svc.apply_hold(order_id, 'ship_hold', reason='关单后补发确认')
    assert [e['task_id'] for e in applied['effects']['record_only']] == [ship['id']]
    assert applied['effects']['suspended'] == []
    assert _status(ds, ship['id']) == 'done'
    # 终态 hold 落 record（不阻断），但仍可在 detail 中查到
    assert active_hold_modes(ds, ship['id']) == {'ship_hold': HOLD_MODE_RECORD}


def test_compensating_task_rejects_hold(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    ship = _by_node(list_run_tasks(ds, run_id), 'ship')
    update(ds, 'tasks', {'id': ship['id']},
           meta=json.dumps({'hold_codes': ['ship_hold'], 'compensating': True}))

    applied = svc.apply_hold(order_id, 'ship_hold')
    assert [e['task_id'] for e in applied['effects']['skipped']] == [ship['id']]
    assert applied['effects']['skipped'][0]['reason'] == 'compensating'
    assert active_hold_modes(ds, ship['id']) == {}


# ─────────────────────────────────────────────────────────────────────────────
# 8/9：未声明码 / 进度明细
# ─────────────────────────────────────────────────────────────────────────────

def test_unknown_hold_code_rejected(ds):
    svc, order_id, _run_id = _start_stock_order(ds)

    with pytest.raises(OrchestrationStartError) as exc:
        svc.apply_hold(order_id, 'nope_hold')
    assert exc.value.rule == HOLD_NAME_UNKNOWN
    assert 'nope_hold' in str(exc.value)

    with pytest.raises(OrchestrationStartError) as exc2:
        svc.release_hold(order_id, 'nope_hold')
    assert exc2.value.rule == HOLD_NAME_UNKNOWN


def test_progress_exposes_holds_detail(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    ship = _by_node(list_run_tasks(ds, run_id), 'ship')
    svc.apply_hold(order_id, 'ship_hold', reason='承运商未确认', actor='tester')

    view = svc.orchestration_progress(order_id)
    entry = next(h for h in view['holds'] if h['hold_code'] == 'ship_hold')
    assert entry['active'] is True
    assert entry['label'] == '发运挂起'
    assert entry['step'] == 'ship'
    assert entry['stop_in_progress'] is True
    assert entry['actor'] == 'tester'
    assert entry['reason'] == '承运商未确认'
    assert entry['task_states'] == {ship['id']: 'pending'}

    # 未激活的声明码也在明细中（active=False），便于前端渲染可用挂起项
    idle = next(h for h in view['holds'] if h['hold_code'] == 'inventory_short')
    assert idle['active'] is False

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
