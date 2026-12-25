# ALLOW_RAW_SQL: 用例直接设置变更状态为 approved 作为有效变更引用。
# -*- coding: utf-8 -*-
"""PR-1.5 Agent 治理服务测试（TG-1.4）：负向优先/scope/自治/预算/证据白名单。"""
from __future__ import annotations

import pytest

from meta.core import agent_governance_contract as ac
from meta.core.agent_governance_contract import AgentGovernanceError
from meta.services.agent_governance_service import AgentGovernanceService
from meta.services.change_control_service import ChangeControlService

pytestmark = pytest.mark.unit


def _scope(tools=('read_file',), budget=1.0):
    return {
        'tenants': [101], 'envs': ['staging'],
        'tools': list(tools), 'repos': [], 'max_budget_usd': budget,
    }


def _evidence(tool='read_file', status='succeeded', cost_usd=None, **extra):
    item = {
        'tool_name': tool, 'args_hash': 'a' * 64,
        'decision_effect': 'allow', 'status': status,
        'duration_ms': 12, 'cost_usd': cost_usd,
    }
    item.update(extra)
    return item


def test_principal_lifecycle_and_no_credentials(db):
    svc = AgentGovernanceService(db.ds)
    principal = svc.create_principal(
        'agent-codex-01', display_name='Codex', owner_user_id='alice',
        scope=_scope(), actor='alice')
    assert principal['autonomy_level'] == 'read_only'
    assert principal['credential_mode'] == 'short_lived'
    assert 'token' not in principal and 'scope_json' not in principal
    with pytest.raises(AgentGovernanceError) as exc:
        svc.create_principal('agent-codex-01', scope=_scope())
    assert exc.value.code == ac.AGENT_INVALID
    with pytest.raises(AgentGovernanceError):
        svc.create_principal('bad', credential_mode='long_lived')
    with pytest.raises(AgentGovernanceError) as exc:
        svc.update_principal(
            'agent-codex-01', autonomy_level='execute_with_approval')
    assert exc.value.code == ac.AGENT_AUTONOMY_EXCEEDED
    updated = svc.update_principal(
        'agent-codex-01', display_name='Codex2', status='suspended')
    assert updated['status'] == 'suspended'
    revoked = svc.update_principal('agent-codex-01', status='revoked')
    assert revoked['revoked_at']
    with pytest.raises(AgentGovernanceError):
        svc.update_principal('agent-codex-01', status='active')


def test_start_run_scope_deny_and_policy_decision(db):
    svc = AgentGovernanceService(db.ds)
    svc.create_principal('agent-1', owner_user_id='alice', scope=_scope())
    denied = None
    try:
        svc.start_run('agent-1', task_ref='t1', tenant_id=202, env='staging')
    except AgentGovernanceError as exc:
        denied = exc
    assert denied is not None and denied.code == ac.AGENT_SCOPE_DENIED
    rows = db.ds.query(
        'SELECT * FROM governance_policy_decisions WHERE subject_type = ?',
        ('agent',))
    decisions = [r for r in (dict(x) for x in rows)
                 if 'AGENT_SCOPE_DENIED' in str(r.get('reason_codes_json') or '')]
    assert len(decisions) >= 1

    run = svc.start_run(
        'agent-1', task_ref='t1', tenant_id=101, env='staging')
    assert run['status'] == 'running'
    assert run['autonomy_level'] == 'read_only'
    assert run['policy_decision_id']
    # 请求更高自治级别按 contract 降级到主体上限，不放大权限
    run2 = svc.start_run(
        'agent-1', task_ref='t2', tenant_id=101, env='staging',
        requested_autonomy='execute_bounded')
    assert run2['status'] == 'running'
    assert run2['autonomy_level'] == 'read_only'


def test_tool_call_readonly_write_denied_and_evidence_guard(db):
    svc = AgentGovernanceService(db.ds)
    svc.create_principal(
        'agent-1', owner_user_id='alice',
        scope=_scope(tools=('read_file', 'write_tool')))
    run = svc.start_run('agent-1', task_ref='t1', tenant_id=101, env='staging')

    with pytest.raises(AgentGovernanceError) as exc:
        svc.record_tool_call(
            run['id'], _evidence('write_tool', 'succeeded'),
            action_name='execute')
    assert exc.value.code == ac.AGENT_AUTONOMY_EXCEEDED
    invocations = svc.list_tool_calls(run['id'])
    assert invocations[-1]['status'] == 'denied'
    assert invocations[-1]['decision_effect'] == 'deny'

    with pytest.raises(AgentGovernanceError) as exc:
        svc.record_tool_call(
            run['id'], _evidence('read_file', args={'secret': 1}))
    assert exc.value.code == ac.AGENT_INVALID

    ok = svc.record_tool_call(run['id'], _evidence('read_file', cost_usd=0.2))
    assert ok['status'] == 'succeeded'
    assert ok['tool_name'] == 'read_file'
    row = db.ds.query(
        'SELECT tool_call_count, cost_usd FROM agent_runs WHERE id = ?',
        (run['id'],))[0]
    assert int(row['tool_call_count']) == 1
    assert float(row['cost_usd']) == pytest.approx(0.2)


def test_write_tool_requires_valid_change_reference(db):
    svc = AgentGovernanceService(db.ds)
    svc.create_principal(
        'agent-2', owner_user_id='alice', autonomy_level='execute_with_approval',
        scope=_scope(tools=('write_tool',)))
    run = svc.start_run('agent-2', task_ref='t1', tenant_id=101,
                        env='staging')
    with pytest.raises(AgentGovernanceError) as exc:
        svc.record_tool_call(
            run['id'], _evidence('write_tool'), action_name='execute')
    assert exc.value.code == ac.AGENT_AUTONOMY_EXCEEDED
    assert svc.list_tool_calls(run['id'])[-1]['status'] == 'denied'

    created = ChangeControlService(db.ds).create_change({
        'change_type': 'extension_package', 'title': 'agent write',
        'tenant_id': 101, 'env': 'staging', 'plan_hash': 'b' * 64,
        'requested_by': 'alice', 'requested_by_type': 'user',
        'targets': [{'tenant_id': 101, 'env': 'staging'}],
    })
    with db.ds.transaction():
        db.ds.execute(
            'UPDATE governance_change_requests SET status = ? '
            'WHERE id = ?', ('approved', created['id']))
    run2 = svc.start_run(
        'agent-2', task_ref='t2', tenant_id=101, env='staging',
        change_request_id=created['id'])
    inv = svc.record_tool_call(
        run2['id'], _evidence('write_tool'), action_name='execute')
    assert inv['status'] == 'succeeded'
    assert inv['decision_effect'] in ('allow', 'require_approval',
                                      'allow_with_conditions')


def test_budget_exceeded_and_finish(db):
    svc = AgentGovernanceService(db.ds)
    svc.create_principal('agent-3', owner_user_id='alice', scope=_scope())
    run = svc.start_run('agent-3', task_ref='t1', tenant_id=101, env='staging')
    with pytest.raises(AgentGovernanceError) as exc:
        svc.finish_run(run['id'], cost_usd=2.0)
    assert exc.value.code == ac.AGENT_BUDGET_EXCEEDED
    row = db.ds.query('SELECT status, error_code FROM agent_runs WHERE id = ?',
                      (run['id'],))[0]
    assert row['status'] == 'failed'
    assert row['error_code'] == ac.AGENT_BUDGET_EXCEEDED

    run2 = svc.start_run('agent-3', task_ref='t2', tenant_id=101, env='staging')
    done = svc.finish_run(
        run2['id'], status='succeeded', token_usage=100, cost_usd=0.5,
        evidence_uri='trace://run/2')
    assert done['status'] == 'succeeded'
    assert done['token_usage'] == 100
    with pytest.raises(AgentGovernanceError):
        svc.finish_run(run2['id'], status='failed')


def test_run_summary_isolation_and_observability(db):
    from meta.core import governance_otel
    governance_otel.reset_metrics()
    svc = AgentGovernanceService(db.ds)
    svc.create_principal('agent-obs', owner_user_id='alice', scope=_scope())
    run = svc.start_run(
        'agent-obs', task_ref='trace-me', tenant_id=101, env='staging')
    svc.record_tool_call(
        run['id'], _evidence('read_file', 'succeeded', cost_usd=0.2))
    summary = svc.get_run_summary(
        run['id'], viewer={'id': 'agent:agent-obs', 'type': 'agent'},
        tenant_id=101)
    assert summary['run']['run_code'] == run['run_code']
    assert summary['run']['principal_code'] == 'agent-obs'
    assert summary['budget']['cost_usd'] == pytest.approx(0.2)
    assert summary['budget']['max_budget_usd'] == pytest.approx(1.0)
    assert summary['budget']['within_budget'] is True
    assert summary['error'] == {
        'has_error': False, 'error_code': None, 'category': 'none'}
    assert summary['trace']['available'] is True
    assert summary['trace']['trace_id']
    assert 'worktree' not in summary['run']
    with pytest.raises(AgentGovernanceError) as exc:
        svc.get_run_summary(
            run['id'], viewer={'id': 'agent:other', 'type': 'agent'})
    assert exc.value.code == ac.AGENT_SCOPE_DENIED
    with pytest.raises(AgentGovernanceError) as exc:
        svc.get_run_summary(
            run['id'], viewer={'id': 'alice', 'type': 'user'}, tenant_id=999)
    assert exc.value.code == ac.AGENT_SCOPE_DENIED
    snap = governance_otel.get_metrics_snapshot()
    assert snap['counters'].get('governance.agent.scope_denied', 0) >= 1

    with pytest.raises(AgentGovernanceError) as exc:
        svc.finish_run(run['id'], cost_usd=2.0)
    assert exc.value.code == ac.AGENT_BUDGET_EXCEEDED
    budget_summary = svc.get_run_summary(
        run['id'], viewer={'id': 'alice', 'type': 'user'})
    assert budget_summary['error']['category'] == 'budget'
    assert budget_summary['error']['error_code'] == ac.AGENT_BUDGET_EXCEEDED
    assert budget_summary['budget']['budget_exceeded'] is True
    snap = governance_otel.get_metrics_snapshot()
    assert snap['counters'].get('governance.agent.budget_exceeded', 0) >= 1
