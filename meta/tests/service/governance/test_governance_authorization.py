# ALLOW_RAW_SQL: 用例直接调整审批过期时间并查询审计/种子账本断言。
# -*- coding: utf-8 -*-
"""PR-1.2 执行面审批收敛测试（TG-1.1 收敛）。

覆盖：flag off 旧 env 行为不变；flag on 无审批拒绝（CHANGE_REQUIRED）/
有控制面 approved 审批放行（执行面 service 端到端）；break-glass 审计+告警；
伪造 approval_env 字段在 API 边界拒绝。
"""
from __future__ import annotations

import pytest

from meta.core import change_control_contract as cc
from meta.services.approval_service import ApprovalService
from meta.services.change_control_service import ChangeControlService
from meta.services.governance_authorization import resolve_execution_approval
from meta.services.master_data_seed_service import (
    MasterDataSeedError,
    MasterDataSeedService,
    SEED_APPROVAL_REQUIRED,
)
from meta.services.release_flag_service import ReleaseFlagService
from tools.lib import release_gate
from tools.lib.release_gate import ReleaseGateError

pytestmark = pytest.mark.unit

FLAG = 'ENABLE_CHANGE_CONTROL_PLANE'
PLAN_HASH = 'b' * 64


def _enable(db, state='on'):
    ReleaseFlagService(db.ds).set_override(
        FLAG, state, updated_by='ops', reason='PR-1.2 测试')


def _seed_manifest():
    return {
        'seed_code': 'acme.rating_levels',
        'version': '1.0.0',
        'business_object': 'rating_scale_level',
        'scope': ['101', '202'],
        'conflict_strategy': 'preserve',
        'business_key_fields': ['scale_id', 'score'],
    }


def _seed_row(scale_id):
    return {
        'scale_id': scale_id, 'score': 1.0, 'label': 'A',
        'band_code': 'LOW', 'sort_order': 1,
    }


def _insert_scale(db, tenant_id=101, code='SCALE_101'):
    cur = db.conn.execute(
        'INSERT INTO rating_scales (code, name, status, tenant_id) '
        'VALUES (?, ?, ?, ?)', (code, code, 'active', tenant_id))
    db.conn.commit()
    return cur.lastrowid


def _count(db, sql, params=()):
    return db.conn.execute(sql, params).fetchone()[0]


def _approved_seed_change(db, *, plan_hash, tenant_id=101, env='production'):
    """创建/提交/审批 seed 变更，返回 (change_code, approval_id)。"""
    svc = ChangeControlService(db.ds)
    created = svc.create_change({
        'change_type': 'seed',
        'title': 'seed apply acme.rating_levels',
        'plan_hash': plan_hash,
        'tenant_id': tenant_id,
        'env': env,
        'requested_by': 'alice',
        'requested_by_type': 'user',
        'targets': [{'tenant_id': tenant_id, 'env': env}],
    })
    submitted = svc.submit_change(
        created['change_code'], actor={'id': 'alice', 'type': 'user'})
    approval_id = submitted['approval_request']['id']
    ApprovalService(db.ds).decide(
        approval_id, actor_id='bob', decision='approve',
        actor_roles=['release_approver'], principal_type='user')
    return created['change_code'], approval_id


def test_flag_off_preserves_legacy_env_gate(db):
    with pytest.raises(ReleaseGateError) as exc:
        resolve_execution_approval(
            'package-install', plan_hash=PLAN_HASH, env={},
            data_source=db.ds)
    assert 'APPROVED_PACKAGE_INSTALL' in str(exc.value)
    assert _count(
        db, "SELECT COUNT(*) FROM audit_logs "
            "WHERE action = 'GOV_BREAK_GLASS_USED'") == 0

    resolved = resolve_execution_approval(
        'package-install', plan_hash=PLAN_HASH,
        env={'APPROVED_PACKAGE_INSTALL': '1'}, data_source=db.ds)
    assert resolved['source'] == 'legacy_env'
    assert resolved['approval_env'] == {'APPROVED_PACKAGE_INSTALL': '1'}
    assert resolved['approval_label'] == 'APPROVED_PACKAGE_INSTALL'
    assert resolved['break_glass'] is False


def test_flag_on_rejects_without_approval_and_break_glass_audits(db):
    _enable(db)
    with pytest.raises(ReleaseGateError) as exc:
        resolve_execution_approval(
            'package-install', plan_hash=PLAN_HASH, env={},
            data_source=db.ds, tenant_id=101, target_env='production')
    assert getattr(exc.value, 'code', None) == cc.CHANGE_REQUIRED
    assert cc.CHANGE_REQUIRED in str(exc.value)

    resolved = resolve_execution_approval(
        'package-install', plan_hash=PLAN_HASH,
        env={'APPROVED_PACKAGE_INSTALL': '1'}, data_source=db.ds,
        tenant_id=101, target_env='production', actor='alice',
        reason='紧急回退', incident_ref='INC-42')
    assert resolved['source'] == 'break_glass'
    assert resolved['break_glass'] is True
    assert resolved['approval_label'] == 'break-glass:APPROVED_PACKAGE_INSTALL'
    assert resolved['break_glass_alert']['severity'] == 'critical'
    row = db.conn.execute(
        "SELECT extra_data FROM audit_logs "
        "WHERE action = 'GOV_BREAK_GLASS_USED' AND extra_data IS NOT NULL "
        "ORDER BY id DESC LIMIT 1").fetchone()
    assert row is not None
    assert 'INC-42' in str(row[0])
    assert 'break_glass' in str(row[0])


def test_flag_on_approval_mismatch_rejected(db):
    _enable(db)
    code, approval_id = _approved_seed_change(db, plan_hash=PLAN_HASH)
    # 动作/plan_hash/租户/环境任一不匹配均拒绝
    for kwargs in (
            {'action': 'package-install', 'plan_hash': PLAN_HASH,
             'tenant_id': 101, 'target_env': 'production'},
            {'action': 'seed-apply', 'plan_hash': 'c' * 64,
             'tenant_id': 101, 'target_env': 'production'},
            {'action': 'seed-apply', 'plan_hash': PLAN_HASH,
             'tenant_id': 999, 'target_env': 'production'},
            {'action': 'seed-apply', 'plan_hash': PLAN_HASH,
             'tenant_id': 101, 'target_env': 'staging'}):
        action = kwargs.pop('action')
        with pytest.raises(ReleaseGateError) as exc:
            resolve_execution_approval(
                action, approval_ref=approval_id, env={},
                data_source=db.ds, **kwargs)
        assert getattr(exc.value, 'code', None) == cc.CHANGE_REQUIRED

    # 过期审批拒绝
    with db.ds.transaction():
        db.ds.execute(
            'UPDATE governance_approval_requests SET expires_at = ? '
            'WHERE id = ?', ('2000-01-01T00:00:00+00:00', approval_id))
    with pytest.raises(ReleaseGateError) as exc:
        resolve_execution_approval(
            'seed-apply', plan_hash=PLAN_HASH, change_code=code, env={},
            data_source=db.ds, tenant_id=101, target_env='production')
    assert 'APPROVAL_EXPIRED' in str(exc.value)


def test_flag_on_approved_seed_change_allows_execution_without_env(db):
    _enable(db)
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    plan = svc.plan_import(
        _seed_manifest(), [_seed_row(scale_id)],
        tenant_id=101, env='production')
    change_code, approval_id = _approved_seed_change(
        db, plan_hash=plan['plan_hash'], tenant_id=101, env='production')

    resolved = resolve_execution_approval(
        'seed-apply', plan_hash=plan['plan_hash'],
        approval_ref=approval_id, env={}, data_source=db.ds,
        tenant_id=101, target_env='production')
    assert resolved['source'] == 'governance_approval'
    assert resolved['approval_label'] == 'governance:%s' % approval_id
    assert resolved['approval_env'] == {'APPROVED_SEED_APPLY': '1'}

    # 无审批的直连执行面调用拒绝且零写入
    with pytest.raises(MasterDataSeedError) as exc:
        svc.apply_import(
            _seed_manifest(), [_seed_row(scale_id)],
            tenant_id=101, env='production', operator='tester')
    assert exc.value.code == SEED_APPROVAL_REQUIRED
    assert cc.CHANGE_REQUIRED in exc.value.message
    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101') == 0

    # 携带控制面 approved approval_ref（旧 API 服务端透传）放行
    result = svc.apply_import(
        _seed_manifest(), [_seed_row(scale_id)],
        tenant_id=101, env='production', operator='tester',
        user_id='u1', user_name='测试员',
        approval_ref=approval_id, change_code=change_code)
    assert result['applied'] is True
    assert result['write_count'] == 1
    assert result['ledger']['approval'] == 'governance:%s' % approval_id
    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101') == 1


def test_flag_on_break_glass_allows_with_audit(db):
    _enable(db)
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    result = svc.apply_import(
        _seed_manifest(), [_seed_row(scale_id)],
        tenant_id=101, env='staging', operator='tester',
        approval_env={'APPROVED_SEED_APPLY': '1'})
    assert result['applied'] is True
    assert result['ledger']['approval'] == 'break-glass:APPROVED_SEED_APPLY'
    assert _count(
        db, "SELECT COUNT(*) FROM audit_logs "
            "WHERE action = 'GOV_BREAK_GLASS_USED'") >= 1


def test_unknown_action_fails_closed(db):
    with pytest.raises(ReleaseGateError) as exc:
        resolve_execution_approval(
            'unknown-action', env={'APPROVED_UNKNOWN': '1'},
            data_source=db.ds)
    assert getattr(exc.value, 'code', None) == cc.CHANGE_REQUIRED


def test_release_gate_error_attributes_preserved(db):
    with pytest.raises(release_gate.ReleaseGateError) as exc:
        resolve_execution_approval(
            'package-install', env={}, data_source=db.ds)
    assert exc.value.action == 'package-install'
    assert exc.value.env_var == 'APPROVED_PACKAGE_INSTALL'
