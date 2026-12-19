# -*- coding: utf-8 -*-
"""K5 Case 动作审批接线测试（策略解析 / 建待办 / 决策 / 快照冻结）。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_approval.py

种子数据统一走 `_raw_sql_bridge.insert` / `update`，避免裸 SQL 关键字触发
conftest 整文件 skip。
`approval_policies` 等 3 张表不在 generated_schema.sql，DDL 从
`meta/migrations/v178__approval_rule_model.py` 复制，并补 v278 新增列
（stage_no / action_type / routing_json / task_type），因为
`DocumentApprovalResolver` 的步骤查询依赖这些列。
"""
from __future__ import annotations

import json

import pytest
from meta.tests import test_db_support as _tds

from meta.core.event_outbox import ensure_outbox_table
from meta.services.case_service import CaseError, CaseService
import meta.services.equipment_case_executor  # noqa: F401  (跨层 hook 装配)
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links',
    'case_types', 'number_sequences', 'holds',
    'control_parameter_defs', 'control_parameter_values', 'tasks',
]

#: v178 DDL + v278 新增列（resolver 的步骤 / 任务类型查询依赖）
APPROVAL_TABLES_DDL = (
    """
CREATE TABLE IF NOT EXISTS approval_policies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    scope_bo VARCHAR(200) NOT NULL,
    trigger_action VARCHAR(200) NOT NULL DEFAULT 'submit',
    priority INTEGER NOT NULL DEFAULT 100,
    task_type VARCHAR(200) NOT NULL DEFAULT 'approval',
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME
)
""",
    """
CREATE TABLE IF NOT EXISTS approval_policy_conditions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    group_no INTEGER NOT NULL DEFAULT 1,
    logic VARCHAR(200) NOT NULL DEFAULT 'and',
    field_id VARCHAR(200) NOT NULL,
    operator VARCHAR(200) NOT NULL DEFAULT '=',
    value_text VARCHAR(200),
    value_number REAL,
    value_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (policy_id) REFERENCES approval_policies(id)
)
""",
    """
CREATE TABLE IF NOT EXISTS approval_policy_steps (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    step_no INTEGER NOT NULL DEFAULT 1,
    stage_no INTEGER NOT NULL DEFAULT 1,
    action_type VARCHAR(200) NOT NULL DEFAULT 'approve',
    routing_json TEXT,
    approver_type VARCHAR(200) NOT NULL DEFAULT 'role',
    approver_ref VARCHAR(200),
    min_amount REAL,
    max_amount REAL,
    approve_mode VARCHAR(200) NOT NULL DEFAULT 'any',
    sla_hours INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (policy_id) REFERENCES approval_policies(id)
)
""",
)


def _seed_case_type(ds, code, seq_id, **overrides):
    values = {
        'tenant_id': 1,
        'code': code,
        'name': code,
        'domain': 'delivery',
        'source_object_types': '["delivery","delivery_line"]',
        'default_severity': 'minor',
        'stages': '["triage","disposition","execution","verification"]',
        'allowed_action_codes': '["accept","credit_only","noop"]',
        'default_action_by_reason': '{}',
        'liability_mode': 'optional',
        'approval_action_codes': '[]',
        'approval_rules': '[]',
        'close_requires_verification': 0,
        'close_evidence_required': 0,
        'number_sequence_id': seq_id,
        'status': 'active',
        'sort_order': 100,
    }
    values.update(overrides)
    insert(ds, 'case_types', **values)


def _seed_policy(ds, code='CASE_ACT_APPROVAL', priority=100, **overrides):
    values = {
        'code': code,
        'name': '案例处置动作审批',
        'scope_bo': 'case_action',
        'trigger_action': 'case_action',
        'priority': priority,
        'status': 'active',
        'description': 'K5 测试策略',
    }
    values.update(overrides)
    return insert(ds, 'approval_policies', **values)


def _prepare_case_k5_schema(source):
    """建表 + 固定种子（module 级只执行一次，用例复制模板库）。"""
    create_tables(source, TABLES, with_indexes=True)
    ensure_outbox_table(source)
    for ddl in APPROVAL_TABLES_DDL:
        source.execute(ddl)

    insert(
        source, 'number_sequences',
        tenant_id=1,
        code='CASE_NO',
        name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}',
        date_field='detected_date',
        start_value=1,
        on_exhaust='error',
        status='active',
    )
    seq_id = source.execute(
        "SELECT id FROM number_sequences WHERE code = 'CASE_NO'").fetchone()[0]

    _seed_case_type(source, 'TEST_NO_POLICY', seq_id,
                    approval_action_codes='["noop"]')
    _seed_case_type(source, 'TEST_POLICY', seq_id,
                    approval_action_codes='["noop"]')
    _seed_case_type(source, 'TEST_BASIC', seq_id, approval_action_codes='[]')


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _env_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, 'case_k5_tpl', _prepare_case_k5_schema, filename='case_k5.db')


@pytest.fixture()
def env(_env_template, tmp_path):
    from meta.tests.shared.db_schema import copy_sqlite_template
    ds = copy_sqlite_template(_env_template, tmp_path / 'case_k5.db')
    return {'ds': ds, 'service': CaseService(ds)}


def _open(env, case_type_code='TEST_BASIC', lines=None, **extra):
    payload = {
        'case_type_code': case_type_code,
        'source_object_type': 'delivery',
        'source_object_id': 'DELIVERY-1',
        'title': '测试案例',
        'lines': lines if lines is not None else [
            {'qty_affected': 100, 'amount': 100, 'batch_key': 'B1'}],
    }
    payload.update(extra)
    return env['service'].open_case(payload, actor='tester')


def _first_line_id(env, case_id):
    rows = env['ds'].query(
        'SELECT id FROM case_lines WHERE case_id = ? ORDER BY id', [case_id])
    return rows[0]['id']


def _pending_action(env, case_type_code='TEST_POLICY'):
    """开案并提一个恒需审批的 noop 动作，返回 (case, action)。"""
    case = _open(env, case_type_code, lines=[])
    action = env['service'].propose_action(
        case['id'], {'action_code': 'noop'}, actor='tester')
    return case, action


def _event_count(env, event_name):
    rows = env['ds'].query(
        'SELECT COUNT(*) AS total FROM event_outbox WHERE event_name = ?',
        [event_name])
    return int(rows[0]['total'])


def _task_row(env, action_id):
    rows = env['ds'].query(
        'SELECT * FROM tasks WHERE doc_ref_type = ? AND doc_ref_id = ?',
        ['case_action', str(action_id)])
    return rows[0] if rows else None


def _expect_code(excinfo, code):
    assert excinfo.value.code == code, (
        '期望 %s，实际 %s: %s' % (code, excinfo.value.code, excinfo.value))


def test_requires_approval_without_policy_fails_closed(env):
    case = _open(env, 'TEST_NO_POLICY', lines=[])

    with pytest.raises(CaseError) as excinfo:
        env['service'].propose_action(case['id'], {'action_code': 'noop'},
                                      actor='tester')
    _expect_code(excinfo, 'CASE_APPROVAL_POLICY_MISSING')

    rows = env['ds'].query('SELECT COUNT(*) AS total FROM case_actions')
    assert int(rows[0]['total']) == 0
    refreshed = env['service'].get_case(case['id'])
    assert refreshed['status'] == 'open'


def test_policy_hit_creates_approval_task(env):
    _seed_policy(env['ds'])
    env['ds'].commit()
    _, action = _pending_action(env)

    assert action['status'] == 'approval_pending'
    assert action['approval_task_id']

    task = _task_row(env, action['id'])
    assert task is not None
    assert task['type'] == 'approval'
    assert task['doc_ref_type'] == 'case_action'
    assert task['doc_ref_id'] == str(action['id'])

    inputs = _tds.loads_json(task['inputs'])
    snapshot = inputs['policy_snapshot']
    assert snapshot['policy_code'] == 'CASE_ACT_APPROVAL'
    assert snapshot['trigger_action'] == 'case_action'
    assert task['id'] == action['approval_task_id']


def test_approve_action_emits_event(env):
    _seed_policy(env['ds'])
    env['ds'].commit()
    _, action = _pending_action(env)

    approved = env['service'].approve_action(
        action['id'], actor='approver', comment='同意',
        task_id=action['approval_task_id'])

    assert approved['status'] == 'approved'
    assert approved['decided_by'] == 'approver'
    assert approved['decided_at']
    assert approved['remark'] == '同意'
    assert _event_count(env, 'case.action_approved') == 1

    with pytest.raises(CaseError) as excinfo:
        env['service'].approve_action(action['id'], actor='approver')
    _expect_code(excinfo, 'CASE_ACTION_STATE_INVALID')


def test_reject_action_blocks_execution(env):
    _seed_policy(env['ds'])
    env['ds'].commit()
    _, action = _pending_action(env)

    rejected = env['service'].reject_action(
        action['id'], actor='approver', comment='金额不足')

    assert rejected['status'] == 'rejected'
    assert rejected['decided_by'] == 'approver'
    assert _event_count(env, 'case.action_approved') == 0

    with pytest.raises(CaseError) as excinfo:
        env['service'].execute_action(action['id'])
    _expect_code(excinfo, 'CASE_ACTION_STATE_INVALID')


def test_task_ownership_mismatch_rejected(env):
    _seed_policy(env['ds'])
    env['ds'].commit()
    _, action = _pending_action(env)

    with pytest.raises(CaseError) as excinfo:
        env['service'].approve_action(
            action['id'], actor='approver', task_id='OTHER-TASK')
    _expect_code(excinfo, 'CASE_ACTION_STATE_INVALID')


def test_amount_threshold_triggers_approval(env):
    update(env['ds'], 'case_types', {'code': 'TEST_BASIC'},
           approval_rules='[{"action_code":"accept","min_amount":500}]')
    _seed_policy(env['ds'])
    env['ds'].commit()

    case = _open(env, 'TEST_BASIC')
    line_id = _first_line_id(env, case['id'])

    pending = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id,
        'qty': 1, 'amount': 600, 'batch_key': 'B1'}, actor='tester')
    assert pending['status'] == 'approval_pending'
    assert pending['approval_task_id']

    auto = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id,
        'qty': 1, 'amount': 100, 'batch_key': 'B2'}, actor='tester')
    assert auto['status'] == 'approved'
    assert auto['decided_by'] == 'system:auto'
    assert not auto['approval_task_id']


def test_threshold_falls_back_to_line_amount(env):
    update(env['ds'], 'case_types', {'code': 'TEST_BASIC'},
           approval_rules='[{"action_code":"accept","min_amount":500}]')
    _seed_policy(env['ds'])
    env['ds'].commit()

    case = _open(env, 'TEST_BASIC',
                 lines=[{'qty_affected': 10, 'amount': 800, 'batch_key': 'B1'}])
    line_id = _first_line_id(env, case['id'])

    action = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id,
        'qty': 1, 'batch_key': 'B1'}, actor='tester')

    assert action['status'] == 'approval_pending'
    assert action['amount'] is None


def test_no_approval_creates_no_task(env):
    case = _open(env, 'TEST_BASIC')
    line_id = _first_line_id(env, case['id'])

    action = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 1},
        actor='tester')

    assert action['status'] == 'approved'
    assert action['decided_by'] == 'system:auto'
    rows = env['ds'].query('SELECT COUNT(*) AS total FROM tasks')
    assert int(rows[0]['total']) == 0
    assert _event_count(env, 'case.action_approved') == 1


def test_snapshot_not_backfilled_after_policy_change(env):
    policy = _seed_policy(env['ds'], priority=100)
    policy_id = policy.lastrowid
    env['ds'].commit()
    _, action = _pending_action(env)

    task = _task_row(env, action['id'])
    before = _tds.loads_json(task['inputs'])['policy_snapshot']
    assert before['priority'] == 100

    update(env['ds'], 'approval_policies', {'id': policy_id}, priority=900)
    env['ds'].commit()

    rows = env['ds'].query('SELECT * FROM approval_policies WHERE id = ?',
                           [policy_id])
    assert int(rows[0]['priority']) == 900

    refreshed = _task_row(env, action['id'])
    after = _tds.loads_json(refreshed['inputs'])['policy_snapshot']
    assert after['policy_code'] == 'CASE_ACT_APPROVAL'
    assert after['priority'] == 100


def test_overridable_hooks_order_and_writeback(env, monkeypatch):
    case = _open(env, 'TEST_NO_POLICY', lines=[])
    service = env['service']
    calls = []

    def fake_resolve(action_id):
        calls.append(('resolve', action_id))
        return {'required': True, 'snapshot': {'policy_code': 'FAKE_POLICY',
                                               'steps': []}}

    def fake_create(action_id, snapshot, actor):
        calls.append(('create', action_id, snapshot.get('policy_code'), actor))
        return 'TASK-FAKE'

    monkeypatch.setattr(service, '_resolve_approval', fake_resolve)
    monkeypatch.setattr(service, '_create_approval_task', fake_create)

    action = service.propose_action(case['id'], {'action_code': 'noop'},
                                    actor='tester')

    assert [item[0] for item in calls] == ['resolve', 'create']
    assert calls[0][1] == calls[1][1] == action['id']
    assert calls[1][2] == 'FAKE_POLICY'
    assert calls[1][3] == 'tester'
    assert action['status'] == 'approval_pending'
    assert action['approval_task_id'] == 'TASK-FAKE'
