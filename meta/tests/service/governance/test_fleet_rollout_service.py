# -*- coding: utf-8 -*-
"""PR-1.3 舰队发布服务测试（TG-1.2）：环顺序/租户隔离/健康门控/暂停续跑/自动回退/取消。"""
from __future__ import annotations

import pytest

from meta.core import fleet_rollout_contract as rc
from meta.core.fleet_rollout_contract import FleetRolloutError
from meta.services.approval_service import ApprovalService
from meta.services.change_control_service import ChangeControlService
from meta.services.fleet_rollout_service import FleetRolloutService

pytestmark = pytest.mark.unit


def _targets(tenants_rings):
    return [
        {'tenant_id': tenant, 'env': 'production', 'ring_code': ring}
        for tenant, ring in tenants_rings
    ]


def _approved_change(db, tenants_rings):
    svc = ChangeControlService(db.ds)
    created = svc.create_change({
        'change_type': 'extension_package',
        'title': 'rollout acme.erp 1.2.0',
        'publisher': 'acme',
        'namespace': 'acme.industry',
        'package_code': 'acme.industry.erp',
        'package_version': '1.2.0',
        'artifact_sha256': 'a' * 64,
        'plan_hash': 'b' * 64,
        'tenant_id': tenants_rings[0][0],
        'env': 'production',
        'requested_by': 'alice',
        'requested_by_type': 'user',
        'targets': _targets(tenants_rings),
    })
    svc.submit_change(created['change_code'],
                      actor={'id': 'alice', 'type': 'user'})
    detail = svc.get_change(created['change_code'])
    ApprovalService(db.ds).decide(
        detail['approval_request_id'], actor_id='bob', decision='approve',
        actor_roles=['release_approver'], principal_type='user')
    return created['change_code']


def _steps(db, plan_id):
    return db.ds.query(
        'SELECT * FROM rollout_steps WHERE rollout_plan_id = ? '
        'ORDER BY sequence ASC', (plan_id,))


def test_create_plan_ring_order_and_complete(db):
    code = _approved_change(db, [(101, 'canary'), (102, 'general')])
    calls = []

    def executor(plan, step, actor=None):
        calls.append((step['tenant_id'], step['env'], step['ring_code']))
        return {'status': 'applied', 'result_ref': 'ledger:%s' % step['id']}

    svc = FleetRolloutService(
        db.ds, executor=executor, health_checker=lambda t, e: True)
    plan = svc.create_plan(
        code, ['canary', 'general'], strategy='rings',
        actor={'id': 'alice'})
    assert plan['status'] == 'draft'
    assert [s['ring_code'] for s in plan['steps']] == ['canary', 'general']
    assert [s['tenant_id'] for s in plan['steps']] == [101, 102]
    change = ChangeControlService(db.ds).get_change(code)
    assert change['status'] == 'scheduled'
    assert change['rollout_plan_id'] == plan['id']

    done = svc.start(plan['id'], actor={'id': 'alice'})
    assert done['status'] == 'completed'
    assert [s['status'] for s in done['steps']] == ['succeeded', 'succeeded']
    # 严格环顺序 + 租户隔离（每个 step 只调用对应 tenant/env）
    assert calls == [(101, 'production', 'canary'),
                     (102, 'production', 'general')]
    change = ChangeControlService(db.ds).get_change(code)
    assert change['status'] == 'applied'
    assert all(t['status'] == 'applied' for t in change['targets'])
    assert all(t['result_ref'] for t in change['targets'])
    for step in done['steps']:
        assert step['attempt_count'] == 1
        assert step['health_json']
        assert '{}' != step['health_json']


def test_ring_gate_pause_and_resume_only_pending_failed(db):
    code = _approved_change(
        db, [(101, 'canary'), (102, 'early'), (103, 'general')])
    calls = []
    health_fail = {102}

    def executor(plan, step, actor=None):
        calls.append(step['tenant_id'])
        return {'status': 'applied', 'result_ref': 'ok:%s' % step['tenant_id']}

    svc = FleetRolloutService(
        db.ds, executor=executor,
        health_checker=lambda tenant, env: tenant not in health_fail)
    plan = svc.create_plan(
        code, ['canary', 'early', 'general'], strategy='rings',
        auto_rollback=False)
    paused = svc.start(plan['id'], actor={'id': 'alice'})
    assert paused['status'] == 'paused'
    states = {s['ring_code']: s['status'] for s in _steps(db, plan['id'])}
    assert states == {'canary': 'succeeded', 'early': 'failed',
                      'general': 'pending'}
    # 环未完成不进入下一环：103 未被调用
    assert calls == [101, 102]
    failed = [s for s in _steps(db, plan['id']) if s['tenant_id'] == 102][0]
    assert failed['last_error_code'] == rc.ROLLOUT_HEALTH_GATE_FAILED

    health_fail.clear()
    resumed = svc.resume(plan['id'], actor={'id': 'alice'}, reason='修复后继续')
    assert resumed['status'] == 'completed'
    assert calls == [101, 102, 102, 103]  # 101 不重复执行
    assert [s['status'] for s in resumed['steps']] == [
        'succeeded', 'succeeded', 'succeeded']
    assert [s['attempt_count'] for s in resumed['steps']] == [1, 2, 1]


def test_auto_rollback_on_health_gate_failure(db):
    code = _approved_change(db, [(101, 'canary'), (102, 'general')])
    svc = FleetRolloutService(
        db.ds,
        executor=lambda plan, step, actor=None: {
            'status': 'applied', 'result_ref': 'ok'},
        health_checker=lambda tenant, env: tenant == 101)
    plan = svc.create_plan(
        code, ['canary', 'general'], strategy='rings', auto_rollback=True)
    result = svc.start(plan['id'], actor={'id': 'alice'})
    assert result['status'] == 'rolled_back'
    assert [s['status'] for s in result['steps']] == [
        'rolled_back', 'rolled_back']
    assert result['paused_reason'] == rc.ROLLOUT_HEALTH_GATE_FAILED
    change = ChangeControlService(db.ds).get_change(code)
    assert change['status'] == 'rolled_back'


def test_health_probe_exception_fail_closed(db):
    code = _approved_change(db, [(101, 'canary')])

    def boom(tenant, env):
        raise RuntimeError('probe down')

    svc = FleetRolloutService(
        db.ds,
        executor=lambda plan, step, actor=None: {'status': 'applied'},
        health_checker=boom)
    plan = svc.create_plan(code, ['canary'], auto_rollback=False)
    result = svc.start(plan['id'])
    assert result['status'] == 'paused'
    assert result['steps'][0]['status'] == 'failed'
    assert result['steps'][0]['last_error_code'] == (
        rc.ROLLOUT_HEALTH_GATE_FAILED)


def test_cancel_draft_and_invalid_transitions(db):
    code = _approved_change(db, [(101, 'canary')])
    svc = FleetRolloutService(
        db.ds,
        executor=lambda plan, step, actor=None: {'status': 'applied'},
        health_checker=lambda t, e: True)
    plan = svc.create_plan(code, ['canary'])
    with pytest.raises(FleetRolloutError) as exc:
        svc.pause(plan['id'], reason='x')
    assert exc.value.code == rc.ROLLOUT_INVALID_TRANSITION
    cancelled = svc.cancel(plan['id'], actor={'id': 'alice'}, reason='放弃')
    assert cancelled['status'] == 'cancelled'
    assert ChangeControlService(db.ds).get_change(code)['status'] == 'cancelled'
    with pytest.raises(FleetRolloutError):
        svc.start(plan['id'])


def test_create_plan_validation_errors(db):
    code = _approved_change(db, [(101, 'canary')])
    svc = FleetRolloutService(db.ds)
    with pytest.raises(FleetRolloutError) as exc:
        svc.create_plan(code, ['ghost'])
    assert exc.value.code == rc.ROLLOUT_INVALID

    draft_svc = ChangeControlService(db.ds)
    draft = draft_svc.create_change({
        'change_type': 'extension_package',
        'title': 'draft', 'tenant_id': 1, 'env': 'production',
        'requested_by': 'alice', 'targets': [
            {'tenant_id': 1, 'env': 'production', 'ring_code': 'canary'}],
    })
    with pytest.raises(FleetRolloutError) as exc:
        svc.create_plan(draft['change_code'], ['canary'])
    assert exc.value.code == rc.ROLLOUT_INVALID

    plan = svc.create_plan(code, ['canary'])
    with pytest.raises(FleetRolloutError):
        svc.create_plan(code, ['canary'])
    assert plan['id']

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
