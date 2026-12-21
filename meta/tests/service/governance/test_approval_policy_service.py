# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 测试需模拟策略表不可用（rename）与查行计数（服务未暴露该故障注入接口）。
"""PR-1.1 审批/策略服务测试（TG-1.1）：策略落库/审批单复用/过期/quorum/查询过滤。"""
from __future__ import annotations

import pytest

from meta.core import approval_policy_contract as approval
from meta.core import change_control_contract as cc
from meta.core import policy_decision_contract as policy
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services.approval_service import ApprovalService
from meta.services.change_control_service import ChangeControlService
from meta.services.policy_decision_service import PolicyDecisionService

pytestmark = pytest.mark.unit


def _payload(**overrides):
    data = {
        'change_type': 'extension_package',
        'title': 'install acme.erp 1.2.0',
        'publisher': 'acme',
        'namespace': 'acme.industry',
        'package_code': 'acme.industry.erp',
        'package_version': '1.2.0',
        'artifact_sha256': 'a' * 64,
        'plan_hash': 'b' * 64,
        'tenant_id': 101,
        'env': 'production',
        'requested_by': 'alice',
        'requested_by_type': 'user',
        'targets': [{'tenant_id': 101, 'env': 'production'}],
    }
    data.update(overrides)
    return data


def _count(db, table, where='', params=()):
    sql = 'SELECT COUNT(*) AS c FROM {0}'.format(table)
    if where:
        sql += ' WHERE ' + where
    return int(db.ds.query(sql, tuple(params))[0]['c'])


def test_policy_decision_append_only_and_persist_false(db):
    svc = PolicyDecisionService(db.ds)
    preview = svc.evaluate(
        {'type': 'user', 'id': 'alice', 'status': 'active'},
        'apply.extension_package', {'type': 'change_request'},
        tenant_id=101, env='production', risk_level='medium', target_count=1,
        persist=False)
    assert preview['id'] is None
    assert preview['effect'] == 'require_approval'
    assert preview['policy_version'] == policy.BUILTIN_POLICY_SET_VERSION
    assert preview['config_version'] == policy.DEFAULT_CONFIG_VERSION
    assert preview['next_actions'] == ['obtain_approval']
    assert _count(db, 'governance_policy_decisions') == 0

    configured = svc.evaluate(
        {'type': 'user', 'id': 'alice', 'status': 'active'},
        'apply.extension_package', {'type': 'change_request'},
        tenant_id=101, env='production', risk_level='medium', target_count=1,
        persist=False, config_version='cfg-2026.12.21')
    assert configured['config_version'] == 'cfg-2026.12.21'
    assert configured['policy_version'] == policy.BUILTIN_POLICY_SET_VERSION

    first = svc.evaluate(
        {'type': 'user', 'id': 'alice', 'status': 'active'},
        'apply.extension_package', {'type': 'change_request'},
        tenant_id=101, env='staging', risk_level='low', target_count=1)
    second = svc.evaluate(
        {'type': 'user', 'id': 'alice', 'status': 'active'},
        'apply.extension_package', {'type': 'change_request'},
        tenant_id=101, env='staging', risk_level='low', target_count=1)
    assert first['decision_code'] != second['decision_code']
    assert _count(db, 'governance_policy_decisions') == 2
    assert svc.list_for_change(123) == []
    assert first['policy_set_version'] == policy.BUILTIN_POLICY_SET_VERSION


def test_policy_decision_fail_closed_on_invalid_input_and_missing_table(
        db, monkeypatch):
    svc = PolicyDecisionService(db.ds)
    invalid = svc.evaluate(
        {'type': 'user', 'id': 'alice'}, '', {'type': 'change_request'},
        tenant_id=101, env='staging', persist=False)
    assert invalid['effect'] == 'deny'
    assert policy.POLICY_INPUT_INVALID in invalid['reason_codes']
    # agent 审批动作 deny（即使环境非生产）
    agent_approve = svc.evaluate(
        {'type': 'agent', 'id': 'agent:coder'},
        'approve', {'type': 'approval_request', 'id': '1'},
        tenant_id=101, env='staging', persist=False)
    assert agent_approve['effect'] == 'deny'
    assert policy.POLICY_AGENT_APPROVAL_FORBIDDEN in agent_approve['reason_codes']

    # 落库失败 → POLICY_ENGINE_UNAVAILABLE（不可静默忽略）
    def _broken_insert(table_name, data):
        raise RuntimeError('db down')

    monkeypatch.setattr(db.ds, 'insert', _broken_insert)
    with pytest.raises(PolicyDecisionError) as exc_info:
        svc.evaluate(
            {'type': 'user', 'id': 'alice', 'status': 'active'},
            'apply.extension_package', {'type': 'change_request'},
            tenant_id=101, env='staging')
    assert exc_info.value.code == policy.POLICY_ENGINE_UNAVAILABLE


def _submitted(db, **overrides):
    changes = ChangeControlService(db.ds)
    created = changes.create_change(_payload(**overrides))
    submitted = changes.submit_change(created['change_code'])
    return created, submitted


def test_create_request_reuses_pending_and_validates_action(db):
    _created, submitted = _submitted(db)
    req = submitted['approval_request']
    approvals = ApprovalService(db.ds)
    assert req['created'] is True
    reused = approvals.create_request(
        req['change_request_id'], action=req['action'],
        requested_by='alice', plan_hash=req['plan_hash'])
    assert reused['id'] == req['id']
    assert reused['created'] is False
    assert _count(db, 'governance_approval_requests') == 1

    with pytest.raises(ApprovalPolicyError) as exc_info:
        approvals.create_request(
            req['change_request_id'], action='not-an-action',
            requested_by='alice')
    assert exc_info.value.code == approval.APPROVAL_INVALID


def test_high_risk_quorum_cannot_be_lowered(db):
    created, submitted = _submitted(
        db, title='high risk change',
        plan_summary={
            'components': [{'kind': 'extension_package', 'rows': 10, 'revert': 1}],
            'totals': {'revert': 1},
        })
    assert created['risk_level'] == 'high'
    req = submitted['approval_request']
    approvals = ApprovalService(db.ds)
    with pytest.raises(ApprovalPolicyError) as exc_info:
        approvals.create_request(
            req['change_request_id'], action=req['action'],
            requested_by='alice', quorum_rule='any_of', required_approvals=1,
            plan_hash=req['plan_hash'])
    assert exc_info.value.code == approval.APPROVAL_INVALID
    # plan_hash 不一致同样拒绝
    with pytest.raises(Exception) as exc_info:
        approvals.create_request(
            req['change_request_id'], action=req['action'],
            requested_by='alice', plan_hash='c' * 64)
    assert getattr(exc_info.value, 'code', '') == cc.CHANGE_PLAN_MISMATCH


def test_expire_stale_and_quorum_evaluation(db):
    _created, submitted = _submitted(
        db, title='high risk change',
        plan_summary={
            'components': [{'kind': 'extension_package', 'rows': 10, 'revert': 1}],
            'totals': {'revert': 1},
        })
    approval_id = submitted['approval_request']['id']
    approvals = ApprovalService(db.ds)
    approvals.decide(approval_id, actor_id='bob', decision='approve',
                     actor_roles=['release_approver'])
    quorum = approvals.evaluate_quorum(approval_id)
    assert quorum['approve_count'] == 1
    assert quorum['quorum_met'] is False
    assert quorum['status'] == 'pending'
    approvals.decide(approval_id, actor_id='carol', decision='approve',
                     actor_roles=['release_approver'])
    quorum = approvals.evaluate_quorum(approval_id)
    assert quorum['approve_count'] == 2
    assert quorum['quorum_met'] is True
    assert quorum['status'] == 'approved'

    # 过期：expire_stale 把 pending 转 expired
    _created2, submitted2 = _submitted(db, title='expiry case')
    approval2 = submitted2['approval_request']['id']
    expired = approvals.expire_stale(now='2099-01-01T00:00:00+00:00')
    assert approval2 in expired
    assert approvals.get_request(approval2)['status'] == 'expired'
    assert _count(db, 'governance_approval_decisions', 'approval_request_id = ?',
                  (approval2,)) == 0


def test_reject_decision_and_list_filters(db):
    _created, submitted = _submitted(db)
    approval_id = submitted['approval_request']['id']
    approvals = ApprovalService(db.ds)
    decided = approvals.decide(
        approval_id, actor_id='bob', decision='reject', comment='no',
        actor_roles=['release_approver'])
    assert decided['approval_status'] == 'rejected'
    assert decided['change_status'] == 'rejected'
    listed = approvals.list_requests(
        status='rejected', tenant_id=101, env='production',
        assignee='bob')
    assert [item['id'] for item in listed] == [approval_id]
    assert approvals.list_requests(tenant_id=999, status='rejected') == []
    with pytest.raises(ApprovalPolicyError):
        approvals.list_requests(status='bogus')
    with pytest.raises(ApprovalPolicyError):
        approvals.get_request(approval_id, tenant_id=999)


def test_approver_role_and_directory_validation(tmp_path):
    from meta.core.datasource import get_data_source
    ds = get_data_source('sqlite', database=str(tmp_path / 'dir.db'))
    ds.execute('CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, '
               'username TEXT, status TEXT)')
    ds.execute('CREATE TABLE permission_sets (id INTEGER PRIMARY KEY, '
               'code TEXT, is_active INTEGER DEFAULT 1)')
    ds.execute('CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT)')
    ds.execute('CREATE TABLE permission_set_permissions ('
               'id INTEGER PRIMARY KEY AUTOINCREMENT, permission_set_id INTEGER, '
               'permission_id INTEGER, granted INTEGER DEFAULT 1)')
    ds.execute('CREATE TABLE user_permission_sets ('
               'id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, '
               'permission_set_id INTEGER)')
    ds.execute("INSERT INTO users (id, username, status) VALUES "
               "(1, 'no_perm', 'active'), (2, 'approver', 'active'), "
               "(3, 'inactive_approver', 'disabled')")
    ds.execute("INSERT INTO permissions (id, code) VALUES (1, 'governance:approve')")
    ds.execute("INSERT INTO permission_sets (id, code) VALUES "
               "(1, 'release_approver')")
    ds.execute('INSERT INTO permission_set_permissions '
               '(permission_set_id, permission_id, granted) VALUES (1, 1, 1)')
    ds.execute('INSERT INTO user_permission_sets (user_id, permission_set_id) '
               'VALUES (2, 1), (3, 1)')
    approvals = ApprovalService(ds)

    with pytest.raises(ApprovalPolicyError) as exc_info:
        approvals._validate_approver_authority('ghost', '')
    assert exc_info.value.code == approval.APPROVAL_INVALID
    with pytest.raises(ApprovalPolicyError):
        approvals._validate_approver_authority('no_perm', '')
    with pytest.raises(ApprovalPolicyError):
        approvals._validate_approver_authority('inactive_approver', '')
    with pytest.raises(ApprovalPolicyError):
        approvals._validate_approver_authority('approver', ['viewer'])
    roles = approvals._validate_approver_authority('approver', '')
    assert 'governance:approve' in roles and 'release_approver' in roles
    assert approvals._validate_approver_authority(
        'bob', ['*']) == ('*',)


def test_approval_progress_and_next_actions(db):
    _created, submitted = _submitted(db, title='progress case')
    approval_id = submitted['approval_request']['id']
    approvals = ApprovalService(db.ds)
    view = approvals.get_request(approval_id)
    progress = view['approval_progress']
    assert progress['remaining_approvals'] == 1
    assert progress['expired'] is False
    assert 'quorum_not_met' in progress['blocking_reasons']
    assert 'collect_1_more_human_approval(s)' in progress[
        'supplementary_requirements']
    assert progress['pending_approver']['eligible_role'] == 'release_approver'
    assert progress['pending_approver']['required_permission'] == 'governance:approve'
    assert progress['pending_approver']['agent_forbidden'] is True
    assert 'obtain_approval' in view['next_actions']
    decided = approvals.decide(
        approval_id, actor_id='bob', decision='approve',
        actor_roles=['release_approver'])
    assert decided['approval_status'] == 'approved'
    assert decided['approval']['next_actions'] == ['execute_change']
    assert decided['approval_progress']['quorum_met'] is True


def test_run_expire_stale_batch_idempotent_and_alert_shape(db):
    _c1, s1 = _submitted(db, title='expire batch 1')
    _c2, s2 = _submitted(db, title='expire batch 2')
    approvals = ApprovalService(db.ds)
    first = approvals.run_expire_stale(
        now='2099-01-01T00:00:00+00:00', tenant_id=101, env='production')
    assert first['ok'] is True
    assert set([s1['approval_request']['id'], s2['approval_request']['id']]
               ).issubset(set(first['expired_ids']))
    assert first['expired_count'] == len(first['expired_ids'])
    assert len(first['alerts']) == first['expired_count']
    assert first['alerts'][0]['id'] == 'approval_expired'
    assert {'id', 'severity', 'summary'}.issubset(first['alerts'][0].keys())
    second = approvals.run_expire_stale(
        now='2099-01-01T00:00:00+00:00', tenant_id=101, env='production')
    assert second['ok'] is True and second['expired_count'] == 0
    assert second['alerts'] == []

    def _boom(**kwargs):
        raise RuntimeError('db locked')

    approvals.expire_stale = _boom
    failed = approvals.run_expire_stale(now='2099-01-01T00:00:00+00:00')
    assert failed['ok'] is False
    assert failed['error'] == 'db locked'
    assert failed['alerts'][0]['id'] == 'approval_expire_failed'
    assert failed['alerts'][0]['severity'] == 'critical'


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
