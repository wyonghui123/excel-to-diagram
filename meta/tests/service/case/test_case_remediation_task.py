# -*- coding: utf-8 -*-
"""K10e 整改任务 1:1 测试（批准 → 建任务 → 完成 → 执行动作）。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_remediation_task.py
"""
from __future__ import annotations

import json

import pytest
from meta.tests import test_db_support as _tds

from meta.core import approval_meta_loader
from meta.core.event_outbox import ensure_outbox_table
from meta.core.task_event_schema import ensure_task_event_tables
from meta.services.case_remediation_task import (
    RemediationTaskError, complete, create_for_action,
)
from meta.services.case_service import CaseService
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links',
    'case_types', 'number_sequences', 'holds', 'tasks',
]

APPROVAL_TABLES_DDL = (
    """
CREATE TABLE IF NOT EXISTS approval_policies (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    scope_bo VARCHAR(200) NOT NULL,
    trigger_action VARCHAR(200) NOT NULL DEFAULT 'submit',
    priority INTEGER NOT NULL DEFAULT 100,
    task_type VARCHAR(200) NOT NULL DEFAULT 'approval',
    effective_from DATETIME, effective_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT, created_at DATETIME, updated_at DATETIME
)
""",
    """
CREATE TABLE IF NOT EXISTS approval_policy_conditions (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    group_no INTEGER NOT NULL DEFAULT 1,
    logic VARCHAR(200) NOT NULL DEFAULT 'and',
    field_id VARCHAR(200) NOT NULL,
    operator VARCHAR(200) NOT NULL DEFAULT '=',
    value_text VARCHAR(200), value_number REAL, value_json TEXT,
    created_at DATETIME, updated_at DATETIME
)
""",
    """
CREATE TABLE IF NOT EXISTS approval_policy_steps (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    step_no INTEGER NOT NULL DEFAULT 1,
    stage_no INTEGER NOT NULL DEFAULT 1,
    action_type VARCHAR(200) NOT NULL DEFAULT 'approve',
    routing_json TEXT,
    approver_type VARCHAR(200) NOT NULL DEFAULT 'role',
    approver_ref VARCHAR(200),
    min_amount REAL, max_amount REAL,
    approve_mode VARCHAR(200) NOT NULL DEFAULT 'any',
    sla_hours INTEGER, created_at DATETIME, updated_at DATETIME
)
""",
)


def _seed_case_type(ds, code, seq_id, approval_action_codes):
    insert(
        ds, 'case_types',
        tenant_id=1, code=code, name=code, domain='delivery',
        source_object_types='["delivery","delivery_line"]',
        default_severity='minor',
        stages='["triage","disposition","execution","verification"]',
        allowed_action_codes='["accept","credit_only","noop"]',
        default_action_by_reason='{}', liability_mode='optional',
        approval_action_codes=json.dumps(approval_action_codes),
        approval_rules='[]', close_requires_verification=0,
        close_evidence_required=0, number_sequence_id=seq_id,
        status='active', sort_order=100)


def _prepare_case_k10e_schema(source):
    """建表 + 固定种子（module 级只执行一次，用例复制模板库）。"""
    create_tables(source, TABLES, with_indexes=True)
    ensure_outbox_table(source)
    ensure_task_event_tables(source)
    for ddl in APPROVAL_TABLES_DDL:
        source.execute(ddl)

    insert(
        source, 'number_sequences', tenant_id=1, code='CASE_NO', name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}', date_field='detected_date',
        start_value=1, on_exhaust='error', status='active')
    seq_id = source.execute(
        "SELECT id FROM number_sequences WHERE code = 'CASE_NO'").fetchone()[0]
    _seed_case_type(source, 'TEST_POLICY', seq_id, ['noop'])
    _seed_case_type(source, 'TEST_BASIC', seq_id, [])
    insert(
        source, 'approval_policies', code='CASE_ACT_APPROVAL',
        name='案例处置动作审批', scope_bo='case_action',
        trigger_action='case_action', priority=100, status='active',
        description='K10e 测试策略')


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _env_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, 'case_k10e_tpl', _prepare_case_k10e_schema,
        filename='case_k10e.db')


@pytest.fixture()
def env(_env_template, tmp_path):
    from meta.tests.shared.db_schema import copy_sqlite_template
    approval_meta_loader.reload()
    ds = copy_sqlite_template(_env_template, tmp_path / 'case_k10e.db')
    return {'ds': ds, 'service': CaseService(ds)}


def _open(env, case_type_code):
    return env['service'].open_case({
        'case_type_code': case_type_code,
        'source_object_type': 'delivery',
        'source_object_id': 'DELIVERY-K10E',
        'title': 'K10e 测试案例',
        'lines': [],
    }, actor='tester')


def _pending_action(env):
    case = _open(env, 'TEST_POLICY')
    action = env['service'].propose_action(
        case['id'], {'action_code': 'noop'}, actor='tester')
    assert action['status'] == 'approval_pending'
    return case, action


def _remediation_rows(env, action_id):
    return env['ds'].query(
        'SELECT * FROM tasks WHERE type = ? AND doc_ref_type = ? '
        'AND doc_ref_id = ? ORDER BY created_at',
        ['remediation', 'case_action', str(action_id)])


def _event_count(env, event_name):
    rows = env['ds'].query(
        'SELECT COUNT(*) AS total FROM event_outbox WHERE event_name = ?',
        [event_name])
    return int(rows[0]['total'])


def test_config_declaration_loaded(env):
    meta = approval_meta_loader.get_approval_meta('case_action')
    cfg = meta['remediation_task']
    assert cfg['enabled'] is True
    assert cfg['task_type'] == 'remediation'
    assert cfg['executor_type'] == 'human'


def test_approve_creates_single_remediation_task(env):
    case, action = _pending_action(env)
    approved = env['service'].approve_action(
        action['id'], actor='approver', task_id=action['approval_task_id'])

    rows = _remediation_rows(env, action['id'])
    assert len(rows) == 1
    task = rows[0]
    assert task['status'] == 'ready'
    assert task['executor_type'] == 'human'
    assert task['doc_ref'] == str(action['id'])
    config = _tds.loads_json(task['executor_config'])
    assert config['case_action_id'] == str(action['id'])
    assert config['case_id'] == str(case['id'])
    assert config['executor_key'] == approved['executor_key']
    assert _tds.loads_json(task['inputs'])['id'] == str(action['id'])

    # 幂等：重复调用不新增
    assert create_for_action(env['ds'], approved, case, actor='system') \
        == task['id']
    assert len(_remediation_rows(env, action['id'])) == 1


def test_complete_executes_action_idempotent(env):
    _, action = _pending_action(env)
    env['service'].approve_action(
        action['id'], actor='approver', task_id=action['approval_task_id'])
    task_id = _remediation_rows(env, action['id'])[0]['id']

    outcome = complete(env['ds'], task_id, actor='worker')
    assert outcome['task_status'] == 'done'
    assert outcome['action']['status'] == 'executed'
    assert _event_count(env, 'case.action_executed') == 1

    again = complete(env['ds'], task_id, actor='worker')
    assert again['task_status'] == 'done'
    assert again['action']['status'] == 'executed'
    assert _event_count(env, 'case.action_executed') == 1

    task = env['ds'].query('SELECT status FROM tasks WHERE id = ?', [task_id])
    assert task[0]['status'] == 'done'


def test_auto_approved_action_creates_no_task(env):
    case = _open(env, 'TEST_BASIC')
    action = env['service'].propose_action(
        case['id'], {'action_code': 'noop'}, actor='tester')
    assert action['status'] == 'approved'
    rows = env['ds'].query(
        'SELECT COUNT(*) AS total FROM tasks WHERE type = ?', ['remediation'])
    assert int(rows[0]['total']) == 0


def test_complete_rejects_non_case_action_task(env):
    insert(
        env['ds'], 'tasks', id='TASK-OTHER', title='其他任务', type='remediation',
        status='ready', executor_type='human', doc_ref_type='other',
        doc_ref_id='X', created_at='2026-11-20 10:00:00')
    env['ds'].commit()
    with pytest.raises(RemediationTaskError) as excinfo:
        complete(env['ds'], 'TASK-OTHER', actor='worker')
    assert excinfo.value.code == 'CASE_ACTION_STATE_INVALID'


def test_complete_terminal_task_rejected(env):
    insert(
        env['ds'], 'tasks', id='TASK-CANCELLED', title='已取消', type='remediation',
        status='cancelled', executor_type='human', doc_ref_type='case_action',
        doc_ref_id='X', inputs='{"case_action_id": "X"}',
        created_at='2026-11-20 10:00:00')
    env['ds'].commit()
    with pytest.raises(RemediationTaskError) as excinfo:
        complete(env['ds'], 'TASK-CANCELLED', actor='worker')
    assert excinfo.value.code == 'CASE_ACTION_STATE_INVALID'
