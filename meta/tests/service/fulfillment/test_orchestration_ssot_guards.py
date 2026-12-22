# -*- coding: utf-8 -*-
"""P1 单一事实源护栏（spec §9 测试矩阵 / §10-8 DoD）。

五条不可回退的机器化断言（任何一条变红都说明「第二份事实」回潮）：

  ① generic `/tasks/<id>/hold` 默认 `mode=record`，**不阻断** ready/in_progress；
  ② YAML 申请落 `mode=stop`，且改声明后在途任务行为不变（引擎只读事件，D20）；
  ③ `apply_change` 只读 `run.definition_snapshot`（D21），服务不往 `tasks.meta` 写声明副本；
  ④ 换 key：旧 run 有 `superseded_by`、快照不被修改、进度报 `replaced`（D22 / DoD 5）；
  ⑤ 发布闸门 `_assert_actions_registered` 的判定源 = YAML `action_runtime` 集合（F15）。
"""

import inspect
import json
import sqlite3

import pytest

from meta.api import task_inbox_api
from meta.core import workflow_engine
from meta.core.action_runtime_loader import load_declarations
from meta.core.datasource import get_data_source
from meta.core.task_assignment import AssignmentError, _require_no_stop_hold
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_hold import (
    HOLD_MODE_RECORD,
    HOLD_MODE_STOP,
    active_hold_modes,
    hold_task,
    stop_hold_codes,
)
from meta.core.task_schema import ensure_task_tables
from meta.core.workflow_engine import get_run, list_run_tasks
from meta.core.workflow_store import WorkflowStoreError, _assert_actions_registered
from meta.services import fulfillment_action_registrations as action_reg
from meta.services import fulfillment_orchestration_service as fos
from meta.services.fulfillment_orchestration_service import (
    CHANGE_IN_PROGRESS_HOLD,
    CHANGE_NO_STEP_MATCHED,
    RUN_STATUS_REPLACED,
    FulfillmentOrchestrationService,
)
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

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
    action_reg.register_fulfillment_actions()
    db_path = tmp_path / 'p1_ssot.db'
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


def _start_stock_order(ds):
    order_id = insert(ds, ORDERS, fulfillment_no='FO-SSOT', order_id=1, site_id=1,
                      fulfillment_type='delivery').lastrowid
    insert(ds, LINES, fulfillment_order_id=order_id, fulfillment_line_no='1',
           order_line_id=1, item_id=100, uom_id=1, qty_requested=1)
    svc = FulfillmentOrchestrationService(ds)
    result = svc.start_for_order(order_id, created_by='tester')
    return svc, order_id, result['workflow_run_id']


def _tasks(ds, run_id):
    return {task['workflow_node_id']: task
            for task in list_run_tasks(ds, str(run_id))}


def _status(ds, task_id):
    return ds.execute('SELECT status FROM tasks WHERE id = ?', (task_id,)).fetchone()[0]


def _patch_registry(monkeypatch):
    from meta.core.bo_action_registry import bo_action_registry

    calls = []

    def fake_call(action_id, params, context):
        calls.append({'action_id': action_id, 'params': dict(params or {})})
        return {'success': True, 'data': None, 'message': 'ok'}

    monkeypatch.setattr(bo_action_registry, 'call', fake_call)
    return calls


# ─────────────────────────────────────────────────────────────────────────────
# ① generic 端点默认 record：只记录、不阻断
# ─────────────────────────────────────────────────────────────────────────────

def test_generic_hold_endpoint_defaults_to_record(ds):
    svc, order_id, run_id = _start_stock_order(ds)
    pick = _tasks(ds, run_id)['pick']

    hold_task(ds, pick['id'], hold_code='manual_note', actor='u1')  # 默认 mode
    assert active_hold_modes(ds, pick['id']) == {'manual_note': HOLD_MODE_RECORD}
    assert stop_hold_codes(ds, pick['id']) == []
    _require_no_stop_hold(ds, pick['id'])  # 不抛 = 不阻断认领/派发

    # 端点实现显式 `mode="record"`（防回潮：generic 通道不得升格为阻断）
    source = inspect.getsource(task_inbox_api.task_hold_service)
    assert 'mode="record"' in source


# ─────────────────────────────────────────────────────────────────────────────
# ② 编排申请落 stop；改声明不改变在途任务行为（D20）
# ─────────────────────────────────────────────────────────────────────────────

def test_orchestration_hold_lands_stop_mode_and_yaml_change_is_inert(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    ship = _tasks(ds, run_id)['ship']
    update(ds, 'tasks', {'id': ship['id']}, status='in_progress')

    result = svc.apply_hold(order_id, 'ship_hold', reason='等待承运商', actor='op')
    assert result['effects']['suspended'] == [
        {'task_id': ship['id'], 'step': 'ship', 'status': 'in_progress'}]
    assert active_hold_modes(ds, ship['id']) == {'ship_hold': HOLD_MODE_STOP}
    assert _status(ds, ship['id']) == 'blocked'

    # 改 YAML：把 ship_hold 降级为 record —— 在途任务仍按已落盘事件阻断
    real_config = fos.planning_config

    def _patched():
        config = json.loads(json.dumps(real_config()))
        config['holds']['ship_hold']['stop_in_progress'] = False
        return config

    monkeypatch.setattr(fos, 'planning_config', _patched)
    assert stop_hold_codes(ds, ship['id']) == ['ship_hold']
    with pytest.raises(AssignmentError, match='HOLD_ACTIVE'):
        _require_no_stop_hold(ds, ship['id'])

    # 引擎不认识履约业务：零引用声明文件 / 声明读取函数（只能读事件）
    engine_source = inspect.getsource(workflow_engine)
    assert 'fulfillment_templates' not in engine_source
    assert 'planning_config' not in engine_source


# ─────────────────────────────────────────────────────────────────────────────
# ③ 变更只读快照；服务不往 tasks.meta 写声明副本（D21 / §10-8）
# ─────────────────────────────────────────────────────────────────────────────

def test_apply_change_reads_snapshot_not_task_meta(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    pick = _tasks(ds, run_id)['pick']
    update(ds, 'tasks', {'id': pick['id']},
           meta=json.dumps({'change': {'on_update_action': 'shipment.pick',
                                       'delta_keys': ['probe_field']}}))
    calls = _patch_registry(monkeypatch)

    result = svc.apply_change(order_id, {'probe_field': 1}, reason='伪造声明')

    assert result['applied'] is False
    assert result['rule'] == CHANGE_NO_STEP_MATCHED
    assert result['affected_steps'] == []
    assert calls == []

    # 服务源码没有「把声明写回 tasks.meta」的通道（唯一 tasks 写是 status 推进）
    service_source = inspect.getsource(fos)
    assert ('UPDATE tasks' + ' SET meta') not in service_source


# ─────────────────────────────────────────────────────────────────────────────
# ④ 换 key：旧 run replaced 且快照不变（D22 / DoD 5）
# ─────────────────────────────────────────────────────────────────────────────

def test_replan_supersedes_old_run_without_touching_snapshot(ds, monkeypatch):
    svc, order_id, run_id = _start_stock_order(ds)
    tasks = _tasks(ds, run_id)
    update(ds, 'tasks', {'id': tasks['pick']['id']}, status='done')
    _patch_registry(monkeypatch)

    snapshot_before = json.loads(json.dumps(get_run(ds, str(run_id))['definition_snapshot']))
    result = svc.apply_change(order_id, {'replan': True,
                                         'workflow_key': 'wf-fulfill-mto'},
                              reason='改走按单生产')

    assert result['replanned'] is True
    old = get_run(ds, str(run_id))
    assert old['meta']['superseded_by'] == result['new_run_id']
    assert old['definition_snapshot'] == snapshot_before

    replaced = svc.orchestration_progress(order_id, run_id=run_id)
    assert replaced['run_status'] == RUN_STATUS_REPLACED
    assert replaced['is_complete'] is False
    assert svc.orchestration_progress(order_id)['run_status'] != RUN_STATUS_REPLACED


# ─────────────────────────────────────────────────────────────────────────────
# ⑥ DoD 2：拦截只在引擎边界，业务 handler 零 `if hold`
# ─────────────────────────────────────────────────────────────────────────────

def test_business_handlers_have_no_hold_checks():
    from meta.services import shipment_advice_actions

    for module in (action_reg, shipment_advice_actions):
        source = inspect.getsource(module)
        assert 'stop_hold_codes' not in source
        assert '_require_no_stop_hold' not in source
        assert 'if hold' not in source


# ─────────────────────────────────────────────────────────────────────────────
# ⑤ 发布闸门判定源 = YAML 集合（F15：删掉代码清单仍可发布）
# ─────────────────────────────────────────────────────────────────────────────

def test_publish_gate_uses_yaml_action_set(ds):
    declared = {item.action_ref for item in load_declarations()
                if item.source.split('[', 1)[0] in action_reg.DECLARATION_FILES}
    node_actions = {code for code in declared if code in action_reg.HANDLERS}
    assert {'shipment.pick', 'shipment.ship', 'shipment.reverse'} <= node_actions

    # 声明集合 → registry（发布闸门只认这里）
    _assert_actions_registered([
        {'node_id': code, 'executor_config': {'action_id': code}}
        for code in sorted(node_actions)
    ])
    with pytest.raises(WorkflowStoreError, match='ACTION_NOT_REGISTERED'):
        _assert_actions_registered([
            {'node_id': 'ghost', 'executor_config': {'action_id': 'ghost.action'}}])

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
