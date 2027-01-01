# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: v543 迁移用例的 PRAGMA table_info 经兼容连接翻译到 PG，其余用例已后端中性
"""履约编排 M1 接线测试（spec §9.2 / §13-M1）。

覆盖：
  1. 建单后自动启动 run 并回填 `fulfillment_orders.workflow_run_id`（一单一 run）
  2. `run.meta.doc_ref` / `line_refs` 由 start_run 入参派生
  3. 多行聚合（most_restrictive + severity 最大 + `promoted_lines`）
  4. 幂等 replay（同单再次启动不新建 run）
  5. 无行 → header_only
  6. 无规则且 channel_defaults 无法给出模板 → ORCHESTRATION_TEMPLATE_INVALID（不落 run）
  7. 引擎失败 → FULFILLMENT_ORCHESTRATION_START_FAILED 回执
  8. describe_order / rebuild_link / V5 单写入口 / v543 迁移 / API 路由
  9. M2：`orchestration_progress()` 消费步骤元数据（lead_time / expected_status /
     completion_step），`jeopardy` 阈值来自 YAML，`change` 只落库不消费
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_schema import ensure_task_tables
from meta.core.workflow_engine import (
    find_run_by_idempotency_key,
    get_run,
    list_run_tasks,
    run_progress,
)
from meta.services import fulfillment_orchestration_service as orchestration_module
from meta.services.fulfillment_action_registrations import register_fulfillment_actions
from meta.services.fulfillment_orchestration_service import (
    MATCHED_DEFAULT,
    MATCHED_FALLBACK,
    MATCHED_HEADER_ONLY,
    MATCHED_MERGED,
    MATCHED_RULE,
    ORDER_NOT_FOUND,
    RUN_NOT_FOUND,
    START_FAILED,
    FulfillmentOrchestrationService,
    OrchestrationStartError,
    doc_ref_for,
    idempotency_key_for,
)
from meta.services.fulfillment_templates import (
    ERROR_CODE as TEMPLATE_ERROR_CODE,
    WORKFLOW_MIXED,
    WORKFLOW_MTO,
    WORKFLOW_SERVICE,
    WORKFLOW_STOCK,
)
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

ORDERS = 'fulfillment_orders'
LINES = 'fulfillment_order_lines'
RULES = 'fulfillment_routing_rules'

#: 非跟踪引用表：只保留编排只读所需的最小列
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
    register_fulfillment_actions()  # publish_workflow 校验节点 action_id 已注册（E14）
    source = new_compat_conn('m1_wiring.db')
    create_tables(source, [ORDERS, LINES, RULES])
    for ddl in STUB_DDL:
        source.execute(ddl)
    # 外键目标最小行（真实 adapter 开启 FK 约束）
    for table in ('sales_orders', 'customer_accounts', 'type_definitions', 'uoms'):
        insert(source, table, id=1)
    insert(source, 'sales_order_lines', rows=[{'id': 1}, {'id': 2}, {'id': 3}])
    insert(source, 'items', rows=[{'id': 100, 'item_type': 'goods'},
                                  {'id': 200, 'item_type': 'service'}])
    source.commit()
    # 快照里的 FK 目标（handling_units / orgs 等）不在本用例范围：关闭外键校验
    source.execute('PRAGMA foreign_keys = OFF')
    with source.transaction():
        ensure_task_tables(source)
        ensure_task_event_tables(source)
    yield source


# ─────────────────────────────────────────────────────────────────────────────
# 造数
# ─────────────────────────────────────────────────────────────────────────────

def _order(ds, *, fulfillment_no='FO-1', fulfillment_type='delivery', site_id=1):
    cursor = insert(ds, ORDERS, fulfillment_no=fulfillment_no, order_id=1,
                    site_id=site_id, fulfillment_type=fulfillment_type)
    return cursor.lastrowid


def _line(ds, order_id, *, line_no='1', item_id=100):
    cursor = insert(ds, LINES, fulfillment_order_id=order_id,
                    fulfillment_line_no=line_no,
                    order_line_id=int(line_no), item_id=item_id,
                    uom_id=1, qty_requested=1)
    return cursor.lastrowid


def _rule(ds, *, workflow_key, priority=100, is_default=0, item_type=None,
          procurement_type=None, delivery_mode=None):
    cursor = insert(ds, RULES, priority=priority, item_type=item_type,
                    procurement_type=procurement_type,
                    delivery_mode=delivery_mode, workflow_key=workflow_key,
                    is_default=is_default, enabled=1)
    return cursor.lastrowid


def _bound_run_id(ds, order_id):
    row = ds.execute('SELECT workflow_run_id FROM %s WHERE id = ?' % ORDERS,
                     (order_id,)).fetchone()
    return row[0] if row else None


def _run_count(ds):
    return ds.execute('SELECT COUNT(*) FROM workflow_runs').fetchone()[0]


# ─────────────────────────────────────────────────────────────────────────────
# §9.2-1/2：自动启动 + 回填 + 派生 meta
# ─────────────────────────────────────────────────────────────────────────────

def test_start_for_order_binds_run_and_derives_meta(ds):
    order_id = _order(ds)
    line_id = _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)

    result = svc.start_for_order(order_id, created_by='tester')

    # 无规则 → 声明式降级（channel_defaults: delivery → stock）
    assert result['matched'] == MATCHED_FALLBACK
    assert result['workflow_key'] == WORKFLOW_STOCK
    assert result['rule_id'] is None
    assert result['promoted_lines'] == []
    assert result['derived_from']['item_type'] == 'items.item_type'
    assert result['replayed'] is False
    assert result['task_count'] >= 1

    # 一单一 run 的锚点列被唯一写入口回填
    run_id = _bound_run_id(ds, order_id)
    assert run_id == result['workflow_run_id']
    assert len(run_id) == 32  # uuid4().hex

    run = get_run(ds, run_id)
    assert run['meta']['doc_ref'] == doc_ref_for(order_id)
    assert run['meta']['line_refs'] == [line_id]
    assert run['idempotency_key'] == idempotency_key_for(order_id)
    assert run['trigger_kind'] == 'fulfillment_create'
    assert run['inputs']['routing']['matched'] == MATCHED_FALLBACK
    assert run['inputs']['line_ids'] == [line_id]
    assert run['inputs']['line_count'] == 1

    # run 不回写业务状态（D6）
    row = ds.execute('SELECT status FROM %s WHERE id = ?' % ORDERS,
                     (order_id,)).fetchone()
    assert row[0] == 'draft'
    line_status = ds.execute('SELECT status FROM %s WHERE id = ?' % LINES,
                             (line_id,)).fetchone()
    assert line_status[0] == 'pending'

    progress = run_progress(ds, run_id)
    assert progress['total'] == result['task_count']


def test_matched_rule_receipt_carries_rule_id_and_priority(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    rule_id = _rule(ds, workflow_key=WORKFLOW_MTO, priority=5,
                    procurement_type='stock')
    svc = FulfillmentOrchestrationService(ds)

    result = svc.start_for_order(order_id)

    assert result['matched'] == MATCHED_RULE
    assert result['workflow_key'] == WORKFLOW_MTO
    assert result['rule_id'] == rule_id
    assert result['priority'] == 5


def test_default_rule_backfills_when_nothing_matches(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    # 规则匹配键不覆盖本单（procurement_type=make vs 本单 stock）
    _rule(ds, workflow_key=WORKFLOW_MIXED, priority=100, is_default=1,
          procurement_type='make')
    svc = FulfillmentOrchestrationService(ds)

    result = svc.start_for_order(order_id)

    assert result['matched'] == MATCHED_DEFAULT
    assert result['workflow_key'] == WORKFLOW_MIXED


# ─────────────────────────────────────────────────────────────────────────────
# §9.2-3：多行聚合（most_restrictive）
# ─────────────────────────────────────────────────────────────────────────────

def test_multi_line_merge_uses_max_severity_and_promoted_lines(ds):
    order_id = _order(ds)
    line_goods = _line(ds, order_id, line_no='1', item_id=100)
    line_service = _line(ds, order_id, line_no='2', item_id=200)
    _rule(ds, workflow_key=WORKFLOW_STOCK, priority=20, item_type='goods')
    _rule(ds, workflow_key=WORKFLOW_SERVICE, priority=10, item_type='service')
    svc = FulfillmentOrchestrationService(ds)

    result = svc.start_for_order(order_id)

    assert result['matched'] == MATCHED_MERGED
    # severity: stock=10 < service=30 → 取 service
    assert result['workflow_key'] == WORKFLOW_SERVICE
    assert result['promoted_lines'] == [
        {'line_id': line_goods, 'workflow_key': WORKFLOW_STOCK, 'severity': 10}]
    assert result['derived_from']['item_type'] == 'items.item_type'

    run = get_run(ds, result['workflow_run_id'])
    assert run['meta']['line_refs'] == [line_goods, line_service]
    assert run['inputs']['routing']['promoted_lines'] == result['promoted_lines']
    assert run['inputs']['routing']['matched'] == MATCHED_MERGED


# ─────────────────────────────────────────────────────────────────────────────
# §9.2-4/5：幂等 replay / header_only
# ─────────────────────────────────────────────────────────────────────────────

def test_repeated_start_is_replayed_without_new_run(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)

    first = svc.start_for_order(order_id)
    second = svc.start_for_order(order_id)

    assert second['replayed'] is True
    assert second['workflow_run_id'] == first['workflow_run_id']
    assert _run_count(ds) == 1
    assert find_run_by_idempotency_key(
        ds, idempotency_key_for(order_id))['id'] == first['workflow_run_id']


def test_order_without_lines_uses_header_only(ds):
    order_id = _order(ds)
    svc = FulfillmentOrchestrationService(ds)

    result = svc.start_for_order(order_id)

    assert result['matched'] == MATCHED_HEADER_ONLY
    assert result['workflow_key'] == WORKFLOW_STOCK
    assert result['derived_from'] == {'item_type': 'channel_defaults',
                                      'procurement_type': 'channel_defaults',
                                      'delivery_mode': 'channel_defaults'}
    run = get_run(ds, result['workflow_run_id'])
    assert run['inputs']['line_ids'] == []
    assert run['inputs']['line_count'] == 0
    assert 'line_refs' not in run['meta']


# ─────────────────────────────────────────────────────────────────────────────
# §9.2-10/11：配置错误与启动失败
# ─────────────────────────────────────────────────────────────────────────────

def test_missing_channel_defaults_and_no_rules_rejects_start(ds, monkeypatch):
    order_id = _order(ds)
    _line(ds, order_id)
    monkeypatch.setattr(
        orchestration_module, 'planning_config',
        lambda *args, **kwargs: {'merge_policy': 'most_restrictive',
                                 'severity': {}, 'channel_defaults': {}})
    svc = FulfillmentOrchestrationService(ds)

    with pytest.raises(OrchestrationStartError) as exc_info:
        svc.start_for_order(order_id)

    assert exc_info.value.rule == TEMPLATE_ERROR_CODE
    assert exc_info.value.details['fulfillment_type'] == 'delivery'
    # 配置错误必须先于建 run：不落 run，不回填列
    assert _run_count(ds) == 0
    assert _bound_run_id(ds, order_id) is None


def test_unsupported_merge_policy_is_rejected(ds, monkeypatch):
    order_id = _order(ds)
    _line(ds, order_id)
    monkeypatch.setattr(
        orchestration_module, 'planning_config',
        lambda *args, **kwargs: {'merge_policy': 'first_wins',
                                 'severity': {}, 'channel_defaults': {}})
    svc = FulfillmentOrchestrationService(ds)

    with pytest.raises(OrchestrationStartError) as exc_info:
        svc.start_for_order(order_id)

    assert exc_info.value.rule == TEMPLATE_ERROR_CODE
    assert exc_info.value.details['merge_policy'] == 'first_wins'
    assert _run_count(ds) == 0


def test_engine_failure_returns_start_failed(ds, monkeypatch):
    order_id = _order(ds)
    _line(ds, order_id)

    def _boom(*args, **kwargs):
        raise RuntimeError('engine down')

    monkeypatch.setattr('meta.core.workflow_engine.start_run', _boom)
    svc = FulfillmentOrchestrationService(ds)

    with pytest.raises(OrchestrationStartError) as exc_info:
        svc.start_for_order(order_id)

    assert exc_info.value.rule == START_FAILED
    assert exc_info.value.details == {'order_id': order_id,
                                      'workflow_key': WORKFLOW_STOCK}
    assert _run_count(ds) == 0
    assert _bound_run_id(ds, order_id) is None


def test_start_on_missing_order_raises_not_found(ds):
    svc = FulfillmentOrchestrationService(ds)
    with pytest.raises(OrchestrationStartError) as exc_info:
        svc.start_for_order(999)
    assert exc_info.value.rule == ORDER_NOT_FOUND


# ─────────────────────────────────────────────────────────────────────────────
# describe_order / rebuild_link
# ─────────────────────────────────────────────────────────────────────────────

def test_describe_order_tracks_started_state(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)

    before = svc.describe_order(order_id)
    assert before['started'] is False
    assert before['run_missing'] is False
    assert before['workflow_run_id'] is None

    started = svc.start_for_order(order_id)
    after = svc.describe_order(order_id)
    assert after['started'] is True
    assert after['run_missing'] is False
    assert after['workflow_run_id'] == started['workflow_run_id']
    assert after['workflow_key'] == WORKFLOW_STOCK
    assert after['task_count'] == started['task_count']
    assert after['completed'] == 0
    assert after['progress_status'] in ('pending', 'in_progress')
    assert after['matched'] == MATCHED_FALLBACK


def test_describe_order_flags_dirty_run_reference(ds):
    order_id = _order(ds)
    update(ds, ORDERS, {'id': order_id}, workflow_run_id='deadbeef' * 4)
    svc = FulfillmentOrchestrationService(ds)

    view = svc.describe_order(order_id)

    assert view['started'] is False
    assert view['run_missing'] is True


def test_rebuild_link_restores_binding_from_idempotency_key(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)
    started = svc.start_for_order(order_id)

    # 模拟锚点列丢失（run 仍在）
    update(ds, ORDERS, {'id': order_id}, workflow_run_id=None)
    assert _bound_run_id(ds, order_id) is None

    rebuilt = svc.rebuild_link(order_id)

    assert rebuilt['rebuilt'] is True
    assert rebuilt['workflow_run_id'] == started['workflow_run_id']
    assert _bound_run_id(ds, order_id) == started['workflow_run_id']


def test_rebuild_link_without_run_raises(ds):
    order_id = _order(ds)
    svc = FulfillmentOrchestrationService(ds)
    with pytest.raises(OrchestrationStartError) as exc_info:
        svc.rebuild_link(order_id)
    assert exc_info.value.rule == RUN_NOT_FOUND


# ─────────────────────────────────────────────────────────────────────────────
# M2：步骤元数据生效（orchestration_progress）
# ─────────────────────────────────────────────────────────────────────────────

def test_progress_reports_steps_and_lead_times(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)
    started = svc.start_for_order(order_id)

    view = svc.orchestration_progress(order_id)

    assert view['order_id'] == order_id
    assert view['workflow_run_id'] == started['workflow_run_id']
    assert view['workflow_key'] == WORKFLOW_STOCK
    assert view['orchestration_started'] is True
    assert view['run_status'] == 'pending'
    # 主线三步在前，分支节点（exception）排在末尾
    assert [step['key'] for step in view['steps']] == [
        'pick', 'ship', 'deliver', 'exception']
    assert [step['lead_time_minutes'] for step in view['steps']] == [
        120, 240, 1440, 240]
    assert view['planned_minutes'] == 1800
    assert view['current_step'] == 'pick'
    assert view['completion_step'] == 'deliver'
    assert view['is_complete'] is False
    assert view['jeopardy'] == 'low'

    run = get_run(ds, started['workflow_run_id'])
    expected = (datetime.fromisoformat(run['started_at'])
                + timedelta(minutes=1800))
    assert view['expected_finish_at'] == expected.isoformat(timespec='seconds')


@pytest.mark.parametrize('minutes, expected', [
    (600, 'low'),      # 600/1800 = 33%
    (1500, 'medium'),  # 1500/1800 = 83% > 80%
    (2000, 'high'),    # 2000/1800 = 111% > 100%
])
def test_progress_jeopardy_tiers_follow_yaml_thresholds(ds, minutes, expected):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)
    started = svc.start_for_order(order_id)
    update(ds, 'workflow_runs', {'id': started['workflow_run_id']},
           started_at=(datetime.now() - timedelta(minutes=minutes)
                       ).isoformat(timespec='seconds'))

    view = svc.orchestration_progress(order_id)

    assert view['jeopardy'] == expected
    assert view['elapsed_minutes'] >= minutes


def test_progress_marks_complete_when_completion_step_done(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)
    started = svc.start_for_order(order_id)
    stamp = datetime.now().isoformat(timespec='seconds')
    for task in list_run_tasks(ds, started['workflow_run_id']):
        update(ds, 'tasks', {'id': task['id']}, status='done',
               started_at=stamp, finished_at=stamp)

    view = svc.orchestration_progress(order_id)

    assert view['run_status'] == 'done'
    assert view['is_complete'] is True
    assert view['current_step'] is None
    assert view['jeopardy'] == 'none'
    for step in view['steps']:
        value = step['completed_at']
        if isinstance(value, datetime):
            normalized = value.strftime('%Y-%m-%dT%H:%M:%S')
        else:
            normalized = str(value).replace(' ', 'T')[:19]
        assert normalized == stamp


def test_progress_reads_expected_status_and_does_not_consume_change(ds):
    order_id = _order(ds)
    _line(ds, order_id)
    svc = FulfillmentOrchestrationService(ds)
    started = svc.start_for_order(order_id)

    view = svc.orchestration_progress(order_id)

    pick = view['steps'][0]
    assert pick['expected_status'] == 'staged'
    # 无业务输出时不臆测比对结果（只读，且不伪造数据）
    assert pick['observed_status'] is None
    assert pick['status_matches'] is None
    # change.* 落库但不在进度视图里消费（M2 只读，不改业务对象）
    assert 'change' not in pick
    tasks = list_run_tasks(ds, started['workflow_run_id'])
    pick_task = next(task for task in tasks
                     if task['workflow_node_id'] == 'pick')
    assert pick_task['meta']['change']['on_update_action'] == 'shipment.pick'
    row = ds.execute('SELECT status FROM %s WHERE id = ?' % ORDERS,
                     (order_id,)).fetchone()
    assert row[0] == 'draft'


def test_republished_lead_time_changes_plan_and_expected_finish(
        ds, monkeypatch, tmp_path):
    """DoD-5：改 YAML lead_time → 重新发布 → 新 run 的进度数值随之变化。"""
    import meta.services.fulfillment_templates as templates_module

    svc = FulfillmentOrchestrationService(ds)
    # 先用真实声明发布 v1（在途 run 的进度口径此后必须保持不变）
    order_before = _order(ds, fulfillment_no='FO-BEFORE')
    _line(ds, order_before)
    before = svc.start_for_order(order_before)

    source = templates_module.SCHEMA_FILE.read_text(encoding='utf-8')
    patched = tmp_path / 'fulfillment_orchestration.yaml'
    patched.write_text(
        source.replace('lead_time_minutes: 120', 'lead_time_minutes: 60'),
        encoding='utf-8')
    monkeypatch.setattr(templates_module, 'SCHEMA_FILE', patched)
    monkeypatch.setattr(templates_module, 'TEMPLATES',
                        templates_module.registry(patched))

    order_id = _order(ds, fulfillment_no='FO-REL')
    _line(ds, order_id)
    started = svc.start_for_order(order_id)

    view = svc.orchestration_progress(order_id)

    assert view['steps'][0]['lead_time_minutes'] == 60
    assert view['planned_minutes'] == 1740  # 60 + 240 + 1440
    run = get_run(ds, started['workflow_run_id'])
    assert run['workflow_version'] == 2  # 重新发布产生新版本

    # 在途 run 走自己的定义快照：重新发布不影响既有进度口径
    old_view = svc.orchestration_progress(order_before)
    assert old_view['steps'][0]['lead_time_minutes'] == 120
    assert old_view['planned_minutes'] == 1800
    assert get_run(ds, before['workflow_run_id'])['workflow_version'] == 1


def test_progress_for_unstarted_and_dirty_order(ds):
    order_id = _order(ds)
    svc = FulfillmentOrchestrationService(ds)

    view = svc.orchestration_progress(order_id)
    assert view['run_status'] == 'not_started'
    assert view['orchestration_started'] is False
    assert view['steps'] == []
    assert view['current_step'] is None
    assert view['is_complete'] is False

    update(ds, ORDERS, {'id': order_id}, workflow_run_id='deadbeef' * 4)
    dirty = svc.orchestration_progress(order_id)
    assert dirty['run_missing'] is True
    assert dirty['run_status'] == 'missing'


# ─────────────────────────────────────────────────────────────────────────────
# §8-V5 单写入口 / API 路由 / v543 迁移
# ─────────────────────────────────────────────────────────────────────────────

def test_v5_only_orchestration_service_writes_anchor_column():
    root = Path(__file__).resolve().parents[3]
    needle = 'SET ' + 'workflow_run' + '_id'
    offenders = []
    for path in root.joinpath('meta').rglob('*.py'):
        if 'tests' in path.parts or path.name == 'fulfillment_orchestration_service.py':
            continue
        if needle in path.read_text(encoding='utf-8'):
            offenders.append(str(path.relative_to(root)))
    assert offenders == [], 'workflow_run_id 必须由 FulfillmentOrchestrationService 唯一写入'


def test_api_routes_registered():
    from flask import Flask

    from meta.api.fulfillment_orchestration_api import fulfillment_orchestration_bp

    app = Flask('m1_orchestration_api')
    app.register_blueprint(fulfillment_orchestration_bp)
    rules = {str(rule) for rule in app.url_map.iter_rules()}
    assert ('/api/v1/fulfillment-orders/<int:order_id>/orchestration'
            in rules)
    assert ('/api/v1/fulfillment-orders/<int:order_id>/orchestration/retry'
            in rules)


def test_v543_migration_aligns_anchor_column_type(tmp_path):
    from meta.migrations import v543__fulfillment_order_run_id_type as migration

    conn = new_compat_conn('legacy.db', tmp_path=tmp_path)
    try:
        conn.execute(
            'CREATE TABLE fulfillment_orders ('
            'id INTEGER PRIMARY KEY, '
            'fulfillment_no VARCHAR(32) NOT NULL, '
            "status VARCHAR(20) CHECK (status IN ('draft', 'planned')), "
            'workflow_run_id INTEGER)')
        insert(conn, 'fulfillment_orders', fulfillment_no='FO-LEGACY',
               status='planned')
        conn.commit()

        assert migration.migrate_conn(conn) is True
        columns = {row[1]: row[2] for row in conn.execute(
            'PRAGMA table_info(fulfillment_orders)')}
        # SQLite 报 VARCHAR(200)，PG 报 CHARACTER VARYING（不带长度）
        assert columns['workflow_run_id'].upper() in (
            'VARCHAR(200)', 'CHARACTER VARYING')
        # 既有 CHECK 不被重建剥离
        with pytest.raises(sqlite3.IntegrityError):
            update(conn, 'fulfillment_orders', {'id': 1}, status='bogus')
        # 存量行保留
        assert conn.execute(
            'SELECT COUNT(*) FROM fulfillment_orders').fetchone()[0] == 1
        assert migration.verify_conn(conn) is True

        # 幂等：第二次迁移不改变终态
        assert migration.migrate_conn(conn) is True
        assert migration.verify_conn(conn) is True
    finally:
        conn.close()

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
