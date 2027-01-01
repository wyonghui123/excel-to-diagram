# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具审批表 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
"""EX-02 审批单链：YAML seeds.approval → 投影 → DocumentApprovalResolver。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core import seed_declaration
from meta.services import approval_workflow_service as approval_flow
from meta.tests.service.expense._ex_helpers import (
    seed_actors,
    make_env,
    create_claim,
)


def _create_approval_tables(conn):
    ddl = '''
    CREATE TABLE IF NOT EXISTS approval_policies (
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
        scope_bo TEXT, trigger_action TEXT, priority INTEGER,
        status TEXT, description TEXT, action_type TEXT, version INTEGER DEFAULT 1,
        task_type TEXT, effective_from TEXT, effective_to TEXT,
        created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS approval_policy_conditions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, policy_id INTEGER, group_no INTEGER,
        logic TEXT, field_id TEXT, operator TEXT, value_text TEXT,
        value_number REAL, value_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS approval_policy_steps (
        id INTEGER PRIMARY KEY AUTOINCREMENT, policy_id INTEGER, step_no INTEGER,
        stage_no INTEGER, approver_type TEXT, approver_ref TEXT,
        min_amount REAL, max_amount REAL,
        approve_mode TEXT, action_type TEXT, routing_json TEXT,
        sla_hours INTEGER, created_at TEXT);
    '''
    for stmt in ddl.split(';'):
        if stmt.strip():
            conn.execute(stmt)
    conn.commit()


def test_yaml_declares_approval_policies_and_steps():
    decls = seed_declaration.load_declarations()
    for bo in ('expense_claim', 'expense_request', 'expense_advance'):
        decl = decls[bo]
        assert decl.approval, bo
        policy = decl.approval[0]
        assert policy.get('conditions')
        step = policy['steps'][0]
        assert step.get('stage_no') == 1
        assert step.get('action_type') == 'approve'
        assert step.get('sla_hours') == 24


def test_sync_projects_stage_action_routing_sla_and_verify(tmp_path):
    adapter, _ = make_env(tmp_path)
    try:
        _create_approval_tables(adapter)
        from meta.tools.sync_expense_seeds import sync_database_conn
        sync_database_conn(adapter)
        row = adapter.execute(
            "SELECT s.stage_no, s.approver_type, s.action_type, s.sla_hours "
            "FROM approval_policy_steps s JOIN approval_policies p "
            "ON p.id = s.policy_id WHERE p.code = 'EXPENSE_CLAIM_APPROVAL'"
        ).fetchone()
        assert tuple(row) == (1, 'manager', 'approve', 24)
        issues = [i for i in seed_declaration.declared_issues(adapter)
                  if i.bo.startswith('expense_')
                  and i.item.startswith('seeds.approval') and i.level == 'ERROR']
        assert not issues, [i.message for i in issues]
    finally:
        adapter.disconnect()


def test_configured_policy_uses_resolver_not_manager_fallback(tmp_path):
    adapter, _ = make_env(tmp_path)
    try:
        seed_actors(adapter)
        _create_approval_tables(adapter)
        from meta.tools.sync_expense_seeds import sync_database_conn
        sync_database_conn(adapter)
        claim = create_claim(adapter)
        plan = approval_flow.resolve_approval_plan(
            adapter, 'expense_claim', claim, trigger_action='submit')
        assert plan['required'] is True
        assert plan['source'] == 'platform_policy'
        assert plan['policy_code'] == 'EXPENSE_CLAIM_APPROVAL'
        snapshot = plan['policy_snapshot']
        assert snapshot['policy_code'] == 'EXPENSE_CLAIM_APPROVAL'
        assert snapshot['steps'][0]['approver_type'] == 'manager'
    finally:
        adapter.disconnect()


def test_legacy_unconfigured_env_keeps_compat_plan(tmp_path):
    adapter, _ = make_env(tmp_path)
    try:
        seed_actors(adapter)
        from meta.tests.shared.expense_test_env import set_manager
        set_manager(adapter, employee_id=21, manager_employee_id=22)
        claim = create_claim(adapter)
        plan = approval_flow.resolve_approval_plan(
            adapter, 'expense_claim', claim, trigger_action='submit')
        assert plan['source'] == 'legacy_unconfigured'
        assert plan['required'] is True
    finally:
        adapter.disconnect()

@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    # 夹具审批表/平台表未必含 tenant_id，PG 模式放开严格租户守卫并注入默认租户上下文
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
