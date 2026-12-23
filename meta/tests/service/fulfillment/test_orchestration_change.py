# -*- coding: utf-8 -*-
"""P1-4 变更三分支：声明交集 / 变更窗口 hold / FIFO-LIFO 补偿 / 重规划（spec §7.1/§7.2）。

覆盖：
  ① 单头 closed/cancelled → 整单拒绝（`CHANGE_NOT_ALLOWED`）
  ② delta 键 ∩ `change.delta_keys` → `affected_steps`；无匹配为幂等空操作
  ③ 受影响步当前任务挂 `change_in_progress`（`meta.compensating=true` 拒绝）
  ④ 更新 FIFO / 取消 LIFO 走 `bo_action_registry.call`（不直写对象）
  ⑤ 对端拒绝 → `CHANGE_REJECTED_BY_FULFILLMENT` 且 hold 保持
  ⑥ 承载不了 → 旧 run `meta.superseded_by` + 任务 cancelled(CHANGE_REPLAN) + 新 run
  ⑦ D21：`tasks.meta.change` 被写入也不影响判定（只读 definition_snapshot）
  ⑧ D22：旧 run 的 `orchestration_progress` 报 `replaced` 且不计 done/failed
  ⑨ 二次校验：挂 hold 后单头被关闭 → 撤销本次 hold 并整单拒绝；释放后任务回 in_progress
  ⑩ 留痕：成功 / 拒绝各写一条 `change_events`（`orchestration_change_applied/_rejected`）
"""

import json
import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_hold import is_hold_active
from meta.core.task_schema import ensure_task_tables
from meta.core.workflow_engine import get_run, list_run_tasks
from meta.services.fulfillment_action_registrations import register_fulfillment_actions
from meta.services.fulfillment_orchestration_service import (
    CHANGE_IN_PROGRESS_HOLD,
    CHANGE_NO_STEP_MATCHED,
    CHANGE_NOT_ALLOWED,
    CHANGE_REJECTED_BY_FULFILLMENT,
    RUN_STATUS_REPLACED,
    FulfillmentOrchestrationService,
    OrchestrationStartError,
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
    db_path = tmp_path / 'p1_change.db'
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
# 造数 / 桩
# ─────────────────────────────────────────────────────────────────────────────

def _start_stock_order(ds):
    """无路由规则 → channel_defaults 降级 stock；返回 (service, order_id, run_id)。"""
    order_id = insert(ds, ORDERS, fulfillment_no='FO-CHANGE', order_id=1, site_id=1,
                      fulfillment_type='delivery').lastrowid
    insert(ds, LINES, fulfillment_order_id=order_id, fulfillment_line_no='1',
           order_line_id=1, item_id=100, uom_id=1, qty_requested=1)
    svc = FulfillmentOrchestrationService(ds)
    result = svc.start_for_order(order_id, created_by='tester')
    return svc, order_id, result['workflow_run_id']


def _tasks(ds, run_id):
    return {task['workflow_node_id']: task
            for task in list_run_tasks(ds, str(run_id))}


def _done(ds, *tasks):
    for task in tasks:
        update(ds, 'tasks', {'id': task['id']}, status='done')


def _status(ds, task_id):
    return ds.execute('SELECT status FROM tasks WHERE id = ?', (task_id,)).fetchone()[0]


def _patch_registry(monkeypatch, reject=None):
    """替换 BO action 通道，记录调用顺序（不触发真实业务写）。"""
    from meta.core.bo_action_registry import bo_action_registry

    calls = []

    def fake_call(action_id, params, context):
        calls.append({'action_id': action_id, 'params': dict(params or {}),
                      'context': context})
        if reject and action_id == reject:
            return {'success': False, 'data': None,
                    'message': '已发运，不可回退', 'error_code': 'state_conflict'}
        return {'success': True, 'data': None, 'message': 'ok'}

    monkeypatch.setattr(bo_action_registry, 'call', fake_call)
    return calls


# ─────────────────────────────────────────────────────────────────────────────
# ① 整单拒绝
# ─────────────────────────────────────────────────────────────────────────────

def test_change_rejected_when_order_closed_or_cancelled(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    update(ds, ORDERS, {'id': order_id}, status='cancelled')

    with pytest.raises(OrchestrationStartError) as exc:
        svc.apply_change(order_id, {'qty': 2}, reason='客户改量')

    assert exc.value.rule == CHANGE_NOT_ALLOWED
    assert exc.value.details['status'] == 'cancelled'
    # 拒绝必须在挂 hold 之前 ⇒ 任务仍保持原状
    assert all(task['status'] != 'blocked'
               for task in _tasks(ds, run_id).values())


# ─────────────────────────────────────────────────────────────────────────────
# ②③④ 更新分支：声明交集 + hold + FIFO
# ─────────────────────────────────────────────────────────────────────────────

def test_update_change_holds_then_compensates_fifo(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    _done(ds, tasks['pick'], tasks['ship'])
    calls = _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    assert result['mode'] == 'update'
    assert result['applied'] is True
    assert result['affected_steps'] == ['pick', 'ship']
    # FIFO：按快照声明顺序（pick 在 ship 之前）
    assert [entry['step'] for entry in result['compensation']] == ['pick', 'ship']
    assert [call['action_id'] for call in calls] == ['shipment.pick', 'shipment.ship']
    assert calls[0]['params']['qty'] == 5
    assert calls[0]['params']['change'] == {'qty': 5}
    # 补偿完成后 hold 必须释放（否则下游永远推不动）
    for task in (tasks['pick'], tasks['ship']):
        assert is_hold_active(ds, task['id'], CHANGE_IN_PROGRESS_HOLD) is False


def test_change_without_declared_step_is_idempotent_noop(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    calls = _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'qty_forecast': 9}, reason='无效字段')

    assert result['applied'] is False
    assert result['rule'] == CHANGE_NO_STEP_MATCHED
    assert result['affected_steps'] == []
    assert result['compensation'] == []
    assert calls == []


def test_change_declaration_reads_snapshot_not_task_meta(ds, monkeypatch):
    """D21：往 `tasks.meta.change` 塞声明不得影响判定。"""
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    update(ds, 'tasks', {'id': tasks['pick']['id']},
           meta=json.dumps({'change': {'on_update_action': 'shipment.pick',
                                       'delta_keys': ['probe_field']}}))
    calls = _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'probe_field': 1}, reason='伪造声明')

    assert result['affected_steps'] == []
    assert result['applied'] is False
    assert calls == []


def test_compensating_task_refuses_change_hold(ds, monkeypatch):
    """P1-1 护栏：`meta.compensating=true` 的任务拒绝挂变更 hold。"""
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    update(ds, 'tasks', {'id': tasks['pick']['id']},
           meta=json.dumps({'compensating': True}))
    _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    entry = next(item for item in result['held'] if item['step'] == 'pick')
    assert entry['skipped'] == 'compensating'
    assert is_hold_active(ds, tasks['pick']['id'], CHANGE_IN_PROGRESS_HOLD) is False


# ─────────────────────────────────────────────────────────────────────────────
# ④ 取消分支：LIFO + 剩余任务收尾
# ─────────────────────────────────────────────────────────────────────────────

def test_cancel_change_compensates_lifo_and_cancels_open_tasks(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    _done(ds, tasks['pick'], tasks['ship'])
    calls = _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'cancel': True}, reason='客户取消')

    assert result['mode'] == 'cancel'
    assert result['affected_steps'] == ['pick', 'ship', 'deliver']
    # LIFO：deliver → ship → pick；未完成步只登记「无可补偿」
    assert [entry['step'] for entry in result['compensation']] == \
        ['deliver', 'ship', 'pick']
    assert result['compensation'][0]['result'] == 'nothing_to_compensate'
    assert [call['params']['task_id'] for call in calls] == \
        [tasks['ship']['id'], tasks['pick']['id']]
    assert all(call['action_id'] == 'shipment.reverse' for call in calls)
    # 未终态任务全部 cancelled（deliver + exception），已完成任务保持 done
    assert result['cancelled_tasks'] == 2
    assert _status(ds, tasks['deliver']['id']) == 'cancelled'
    assert _status(ds, tasks['exception']['id']) == 'cancelled'
    assert _status(ds, tasks['ship']['id']) == 'done'


# ─────────────────────────────────────────────────────────────────────────────
# ⑤ 失败出口：对端拒绝保持 hold
# ─────────────────────────────────────────────────────────────────────────────

def test_rejected_compensation_keeps_change_hold(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    _done(ds, tasks['pick'], tasks['ship'])
    _patch_registry(monkeypatch, reject='shipment.ship')

    with pytest.raises(OrchestrationStartError) as exc:
        svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    assert exc.value.rule == CHANGE_REJECTED_BY_FULFILLMENT
    assert [entry['step'] for entry in exc.value.details['compensation']] == \
        ['pick', 'ship']
    # hold 先落库再判定 ⇒ 拒绝后变更窗口保持打开
    assert is_hold_active(ds, tasks['pick']['id'], CHANGE_IN_PROGRESS_HOLD) is True
    assert is_hold_active(ds, tasks['ship']['id'], CHANGE_IN_PROGRESS_HOLD) is True
    assert _status(ds, tasks['ship']['id']) == 'done'


# ─────────────────────────────────────────────────────────────────────────────
# ⑥⑦⑧ 重规划：superseded_by / 新幂等键 / replaced 视图
# ─────────────────────────────────────────────────────────────────────────────

def test_replan_supersedes_old_run_and_progress_reports_replaced(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    _done(ds, tasks['pick'])
    _patch_registry(monkeypatch)
    # DoD 5：换 key 前后旧 run 的 definition_snapshot 必须逐字不变
    snapshot_before = json.loads(json.dumps(get_run(ds, str(run_id))['definition_snapshot']))

    result = svc.apply_change(order_id, {'replan': True,
                                         'workflow_key': 'wf-fulfill-mto'},
                              reason='改走按单生产')

    assert result['replanned'] is True
    assert result['new_run_id'] and str(result['new_run_id']) != str(run_id)
    assert result['cancelled_tasks'] >= 1

    # 旧 run 只写 meta.superseded_by，状态列不动（不伪造 cancelled）
    old = get_run(ds, str(run_id))
    assert old['meta']['superseded_by'] == result['new_run_id']
    assert old['definition_snapshot'] == snapshot_before
    assert _status(ds, tasks['ship']['id']) == 'cancelled'

    # 单写锚点（`fulfillment_orders.workflow_run_id`）指向新 run
    anchor = ds.execute('SELECT workflow_run_id FROM fulfillment_orders WHERE id = ?',
                        (order_id,)).fetchone()[0]
    assert str(anchor) == str(result['new_run_id'])
    # 新幂等键 `:r2`（不覆盖原键）
    new_row = ds.execute(
        'SELECT idempotency_key FROM workflow_runs WHERE id = ?',
        (str(result['new_run_id']),)).fetchone()
    assert new_row[0].endswith(':r2')

    # D22：旧 run 报 replaced，且不把 cancelled 计入完成
    replaced = svc.orchestration_progress(order_id, run_id=run_id)
    assert replaced['run_status'] == RUN_STATUS_REPLACED
    assert replaced['is_complete'] is False
    assert replaced['superseded_by'] == result['new_run_id']
    # 默认视图跟随锚点（新 run），不是 replaced
    current = svc.orchestration_progress(order_id)
    assert str(current['workflow_run_id']) == str(result['new_run_id'])
    assert current['run_status'] != RUN_STATUS_REPLACED


# ─────────────────────────────────────────────────────────────────────────────
# ⑨ 二次校验：挂 hold 后单头被关闭 → 撤销本次 hold 并整单拒绝（TOCTOU）
# ─────────────────────────────────────────────────────────────────────────────

def test_change_rechecks_order_status_after_hold(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    update(ds, 'tasks', {'id': tasks['pick']['id']}, status='in_progress')
    calls = _patch_registry(monkeypatch)

    real_load = svc._load_order
    reads = {'n': 0}

    def racing_load(oid):
        reads['n'] += 1
        order = real_load(oid)
        if reads['n'] == 1:  # 入口校验通过后，对端立即取消
            update(ds, ORDERS, {'id': oid}, status='cancelled')
        return order

    monkeypatch.setattr(svc, '_load_order', racing_load)

    with pytest.raises(OrchestrationStartError) as exc:
        svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    assert exc.value.rule == CHANGE_NOT_ALLOWED
    assert exc.value.details['stage'] == 'after_hold'
    assert exc.value.details['status'] == 'cancelled'
    assert calls == []  # 不对已关单下发任何补偿动作
    # 本次刚挂的 hold 必须撤销，且 blocked 任务回到 in_progress（不能永久冻住）
    assert is_hold_active(ds, tasks['pick']['id'], CHANGE_IN_PROGRESS_HOLD) is False
    assert _status(ds, tasks['pick']['id']) == 'in_progress'


def test_released_hold_reactivates_suspended_task(ds, monkeypatch):
    """⑤ 释放后任务必须回 in_progress（状态从库读，不能用挂 hold 前的快照）。"""
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    update(ds, 'tasks', {'id': tasks['pick']['id']}, status='in_progress')
    _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    assert result['held'][0]['suspended'] is True
    assert result['reactivated'] == 1
    assert _status(ds, tasks['pick']['id']) == 'in_progress'
    assert is_hold_active(ds, tasks['pick']['id'], CHANGE_IN_PROGRESS_HOLD) is False


# ─────────────────────────────────────────────────────────────────────────────
# ⑩ 留痕：成功 / 拒绝各写一条 change_events（fail-open）
# ─────────────────────────────────────────────────────────────────────────────

def _record_change_events(monkeypatch):
    from meta.core.change_event_emitter import ChangeEventEmitter

    emitted = []

    def fake_emit(self, object_id, event_type, changes):
        emitted.append({'object_type': self.object_type, 'object_id': object_id,
                        'event_type': event_type, 'changes': changes})
        return True

    monkeypatch.setattr(ChangeEventEmitter, 'emit', fake_emit)
    return emitted


def test_applied_change_emits_audit_event(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    _done(ds, tasks['pick'], tasks['ship'])
    _patch_registry(monkeypatch)
    emitted = _record_change_events(monkeypatch)

    result = svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    entry = next(item for item in emitted
                 if item['event_type'] == 'orchestration_change_applied')
    assert entry['object_type'] == 'fulfillment_order'
    assert entry['object_id'] == order_id
    assert entry['changes']['delta'] == (None, {'qty': 5})
    assert entry['changes']['affected_steps'] == (None, ['pick', 'ship'])
    assert entry['changes']['replanned'] == (None, False)
    assert entry['changes']['workflow_run_id'] == (None, str(run_id))
    assert result['applied'] is True


def test_rejected_change_emits_rejected_event(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    _done(ds, tasks['pick'], tasks['ship'])
    _patch_registry(monkeypatch, reject='shipment.ship')
    emitted = _record_change_events(monkeypatch)

    with pytest.raises(OrchestrationStartError) as exc:
        svc.apply_change(order_id, {'qty': 5}, reason='客户改量')

    assert exc.value.rule == CHANGE_REJECTED_BY_FULFILLMENT
    entry = next(item for item in emitted
                 if item['event_type'] == 'orchestration_change_rejected')
    assert entry['changes']['stage'] == (None, 'compensation')
    assert entry['changes']['failed_action'] == (None, 'shipment.ship')

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
