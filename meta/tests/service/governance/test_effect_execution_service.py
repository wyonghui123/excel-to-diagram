# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例构造主数据前置行并断言补偿后业务行/账本真实回退。
"""L23 B 执行协议服务测试（23.4–23.6）：引用固化/解析/真实 adapter/回退。"""
from __future__ import annotations

import pytest

from meta.core import effect_contract as ec
from meta.core import fleet_rollout_contract as rc
from meta.core.effect_contract import EffectContractError
from meta.services.change_control_service import (
    ChangeControlService,
    FLAG_NAME,
)
from meta.services.effect_execution_service import build_ref_for_content
from meta.services.fleet_rollout_service import FleetRolloutService
from meta.services.master_data_seed_service import MasterDataSeedService
from meta.services.package_registry_service import PackageRegistryService
from meta.services.release_flag_service import ReleaseFlagService

pytestmark = pytest.mark.unit


def _enable_control_plane(db):
    ReleaseFlagService(db.ds).set_override(
        FLAG_NAME, 'on', updated_by='ops', reason='L23 B 测试')


def _flag_plan_hash(flag_name, state):
    return ec.compute_content_digest({
        'effect_kind': 'feature_flag',
        'flag_name': flag_name,
        'state': state,
    })


def _flag_ref(flag_name, state, *, tenant_id, env):
    return build_ref_for_content(
        'feature_flag', {'flag_name': flag_name, 'state': state},
        tenant_id=int(tenant_id), env=env,
        resolver_type='flag_snapshot',
        resolver_ref='%s=%s' % (flag_name, state),
        snapshot_ref='flag_state:clear',
        plan_hash=_flag_plan_hash(flag_name, state))


def _base_payload(change_type, *, tenant_id=101, env='staging', **extra):
    data = {
        'change_type': change_type,
        'title': 'L23 B %s' % change_type,
        'tenant_id': tenant_id,
        'env': env,
        'requested_by': 'alice',
        'requested_by_type': 'user',
        'targets': [{'tenant_id': tenant_id, 'env': env}],
    }
    data.update(extra)
    return data


def test_flag_rollout_real_adapter_and_compensation(db):
    _enable_control_plane(db)
    flag_name = 'ENABLE_FLEET_ROLLOUT'
    state = 'on'
    plan_hash = _flag_plan_hash(flag_name, state)
    targets = [
        {'tenant_id': 101, 'env': 'staging', 'ring_code': 'canary'},
        {'tenant_id': 102, 'env': 'staging', 'ring_code': 'general'},
    ]
    refs = [
        _flag_ref(flag_name, state, tenant_id=101, env='staging'),
        _flag_ref(flag_name, state, tenant_id=102, env='staging'),
    ]
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_base_payload(
        'feature_flag', plan_hash=plan_hash, targets=targets,
        execution_refs=refs))
    assert created['execution_ref']['ref_code'] == refs[0]['ref_code']
    stored = db.ds.query(
        'SELECT COUNT(*) AS c FROM governance_execution_refs '
        'WHERE change_request_id = ?', (created['id'],))[0]['c']
    assert int(stored) == 2
    submitted = svc.submit_change(created['change_code'])
    assert submitted['status'] == 'approved'

    rollout = FleetRolloutService(
        db.ds, health_checker=lambda tenant, env: int(tenant) == 101)
    plan = rollout.create_plan(
        created['change_code'], ['canary', 'general'], strategy='rings',
        auto_rollback=True, actor={'id': 'alice'})
    result = rollout.start(plan['id'], actor={'id': 'alice'})
    assert result['status'] == 'rolled_back'
    steps = db.ds.query(
        'SELECT * FROM rollout_steps WHERE rollout_plan_id = ? '
        'ORDER BY sequence ASC', (plan['id'],))
    # 第一环成功，第二环健康失败；自动回退两步都走真实 flag 补偿
    assert [s['status'] for s in steps] == ['compensated', 'compensated']
    assert all(s['result_ref'] for s in steps)
    assert all(s['receipt_json'] for s in steps)
    assert all('compensated' in (s['receipt_json'] or '') for s in steps)
    override = ReleaseFlagService(db.ds).get_override(flag_name)
    assert override is None
    assert result['paused_reason'] == rc.ROLLOUT_HEALTH_GATE_FAILED


def test_seed_ref_apply_and_compensation_restore_rows(db):
    _enable_control_plane(db)
    cur = db.conn.execute(
        'INSERT INTO rating_scales (code, name, status, tenant_id) '
        "VALUES ('SCALE_L23', 'SCALE_L23', 'active', 101)")
    db.conn.commit()
    scale_id = cur.lastrowid
    manifest = {
        'seed_code': 'acme.rating_levels',
        'version': '1.0.0',
        'business_object': 'rating_scale_level',
        'scope': ['101'],
        'conflict_strategy': 'preserve',
        'business_key_fields': ['scale_id', 'score'],
    }
    rows = [{
        'scale_id': scale_id, 'score': 1.0, 'label': 'A',
        'band_code': 'LOW', 'sort_order': 1,
    }]
    seed_service = MasterDataSeedService(db.ds)
    planned = seed_service.plan_import(manifest, rows, tenant_id=101,
                                       env='staging')
    batch = seed_service.create_manifest_batch(
        manifest, rows, tenant_id=101, env='staging', actor='alice')
    content = {'manifest': manifest, 'rows': rows}
    ref = build_ref_for_content(
        'seed', content, tenant_id=101, env='staging',
        resolver_type='seed_manifest_batch', resolver_ref=batch['batch_code'],
        plan_hash=planned['plan_hash'],
        manifest_sha256=batch['manifest_sha256'])
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_base_payload(
        'seed', plan_hash=planned['plan_hash'], execution_ref=ref,
        targets=[{'tenant_id': 101, 'env': 'staging',
                  'ring_code': 'canary'}]))
    svc.submit_change(created['change_code'])
    rollout = FleetRolloutService(
        db.ds, health_checker=lambda tenant, env: False)
    plan = rollout.create_plan(
        created['change_code'], ['canary'], strategy='rings',
        auto_rollback=True, actor={'id': 'alice'})
    result = rollout.start(plan['id'], actor={'id': 'alice'})
    assert result['status'] == 'rolled_back'
    step = db.ds.query(
        'SELECT * FROM rollout_steps WHERE rollout_plan_id = ?',
        (plan['id'],))[0]
    assert step['status'] == 'compensated', step
    assert step['result_ref'].startswith('seed_deployment:')
    remaining = db.conn.execute(
        "SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101 "
        "AND label = 'A'").fetchone()[0]
    assert remaining == 0
    ledger = db.ds.query(
        'SELECT status FROM seed_deployments WHERE seed_code = ?',
        ('acme.rating_levels',))[0]
    assert ledger['status'] == 'reverted'


def test_rollback_compensation_failure_pauses_without_faking_success(db):
    _enable_control_plane(db)
    flag_name = 'ENABLE_FLEET_ROLLOUT'
    plan_hash = _flag_plan_hash(flag_name, 'on')
    ref = _flag_ref(flag_name, 'on', tenant_id=101, env='staging')
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_base_payload(
        'feature_flag', plan_hash=plan_hash, execution_ref=ref,
        targets=[{'tenant_id': 101, 'env': 'staging',
                  'ring_code': 'canary'}]))
    svc.submit_change(created['change_code'])
    rollout = FleetRolloutService(
        db.ds,
        executor=lambda plan, step, actor=None: {
            'status': 'applied', 'result_ref': 'fake:1'},
        health_checker=lambda tenant, env: False,
        rollback_executor=lambda plan, step, reason='': {
            'status': 'compensation_failed',
            'error_code': ec.EFFECT_COMPENSATION_UNAVAILABLE})
    plan = rollout.create_plan(
        created['change_code'], ['canary'], strategy='rings',
        auto_rollback=True, actor={'id': 'alice'})
    result = rollout.start(plan['id'], actor={'id': 'alice'})
    assert result['status'] == 'paused'
    assert result['steps'][0]['status'] == 'compensation_failed'
    assert str(result['paused_reason']).startswith('compensation_failed')
    assert svc.get_change(created['change_code'])['status'] != 'rolled_back'


def test_missing_ref_and_tampered_digest_fail_closed(db):
    _enable_control_plane(db)
    svc = ChangeControlService(db.ds)
    # 缺引用：即使已有审批通过也不得占位执行
    created = svc.create_change(_base_payload('feature_flag'))
    svc.submit_change(created['change_code'])
    with pytest.raises(EffectContractError) as exc_info:
        svc.execute_change(created['change_code'])
    assert exc_info.value.code == ec.EFFECT_REF_REQUIRED
    assert svc.get_change(created['change_code'])['status'] == 'approved'
    # 旧 execution_payload 兼容开关默认关闭 -> 仍拒绝
    with pytest.raises(EffectContractError) as exc_info:
        svc.execute_change(
            created['change_code'], execution_payload={'flag_name': 'X'})
    assert exc_info.value.code == ec.EFFECT_REF_REQUIRED

    # 摘要不一致 fail-closed
    flag_name = 'ENABLE_FLEET_ROLLOUT'
    plan_hash = _flag_plan_hash(flag_name, 'on')
    bad_ref = ec.build_execution_ref(
        'feature_flag', 'flag:%s:%s' % (101, 'staging'),
        'flag_snapshot', '%s=on' % flag_name,
        tenant_id=101, env='staging',
        snapshot_ref='flag_state:clear', plan_hash=plan_hash,
        metadata={'content_sha256': '0' * 64})
    bad = svc.create_change(_base_payload(
        'feature_flag', plan_hash=plan_hash, execution_ref=bad_ref))
    svc.submit_change(bad['change_code'])
    failed = svc.execute_change(bad['change_code'])
    assert failed['status'] == 'failed'
    target = failed['targets'][0]
    assert target['status'] == 'failed'
    assert target['error_code'] == ec.EFFECT_REF_DIGEST_MISMATCH

    # 租户/环境绑定不一致：创建期 fail-closed
    wrong_ref = _flag_ref(flag_name, 'on', tenant_id=202, env='staging')
    with pytest.raises(EffectContractError) as exc_info:
        svc.create_change(_base_payload(
            'feature_flag', tenant_id=101, env='staging',
            plan_hash=plan_hash, execution_ref=wrong_ref))
    assert exc_info.value.code == ec.EFFECT_REF_TENANT_MISMATCH


def test_compensation_change_requires_approval_action_and_restores(db):
    from meta.services.approval_service import ApprovalService

    _enable_control_plane(db)
    flag_name = 'ENABLE_FLEET_ROLLOUT'
    plan_hash = _flag_plan_hash(flag_name, 'on')
    ref = _flag_ref(flag_name, 'on', tenant_id=101, env='production')
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_base_payload(
        'feature_flag', env='production', plan_hash=plan_hash,
        execution_ref=ref,
        targets=[{'tenant_id': 101, 'env': 'production'}]))
    submitted = svc.submit_change(created['change_code'])
    assert submitted['approval_request']['action'] == 'config-apply'
    ApprovalService(db.ds).decide(
        submitted['approval_request']['id'], actor_id='bob',
        decision='approve', actor_roles=['release_approver'])
    applied = svc.execute_change(created['change_code'],
                                 actor={'id': 'alice', 'type': 'user'})
    assert applied['status'] == 'applied'
    assert (ReleaseFlagService(db.ds).get_override(flag_name) or {}).get(
        'state') == 'on'
    parent_target_before = dict(applied['targets'][0])

    comp = svc.create_compensation_change(
        created['change_code'], actor={'id': 'alice', 'type': 'user'})
    assert comp['status'] == 'draft'
    assert comp['parent_change_id'] == created['id']
    assert comp['compensation_plan']['mode'] == 'compensate'
    assert comp['compensation_plan']['target_receipt_ref']
    comp_submitted = svc.submit_change(
        comp['change_code'], actor={'id': 'alice', 'type': 'user'})
    assert comp_submitted['status'] == 'submitted'
    assert comp_submitted['approval_request']['action'] == 'config-revert'
    ApprovalService(db.ds).decide(
        comp_submitted['approval_request']['id'], actor_id='bob',
        decision='approve', actor_roles=['release_approver'])
    done = svc.execute_change(comp['change_code'],
                              actor={'id': 'alice', 'type': 'user'})
    assert done['status'] == 'applied', done['targets']
    assert done['targets'][0]['status'] == 'applied'
    assert ReleaseFlagService(db.ds).get_override(flag_name) is None
    # 原变更证据只读保留
    parent_after = svc.get_change(created['change_code'])
    assert parent_after['status'] == 'applied'
    assert parent_after['targets'][0]['result_ref'] == \
        parent_target_before['result_ref']
    # 重复补偿拒绝
    with pytest.raises(EffectContractError) as exc_info:
        svc.create_compensation_change(
            created['change_code'], actor={'id': 'alice'})
    assert exc_info.value.code == ec.EFFECT_COMPENSATION_UNAVAILABLE


def test_package_ref_executes_via_registry_and_compensates(db, tmp_path):
    import json

    from meta.core import customizing_package as cp
    from meta.core import extension_package_contract as extension
    from meta.services.rule_package_delivery_service import (
        RulePackageDeliveryService)

    _enable_control_plane(db)
    row = {
        'code': 'GOV_L23_TYPE', 'name': 'L23 适配器校验类型',
        'scope_bo': 'sales_order', 'level': 'header', 'direction': 0,
        'is_default': False, 'delivery_relevant': True, 'status': 'active',
        'document_category': 'standard',
    }
    component = cp.seal_component(
        'type_dictionary', 'types', {'type_definition': [row]})
    manifest = extension.build_extension_manifest(
        package_code='acme.industry.l23pkg', publisher='acme',
        namespace='acme.industry', package_type='industry', version='1.0.0',
        platform_compat='>=1.0.0 <2.0.0', scope='*',
        components=[component])
    planned = RulePackageDeliveryService(db.ds).plan_import(
        manifest, tenant_id=101, env='staging')
    manifest_path = tmp_path / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False),
                             encoding='utf-8')
    registry = PackageRegistryService(db.ds)
    artifact = registry.publish_artifact({
        'publisher': 'acme', 'namespace': 'acme.industry',
        'package_code': 'acme.industry.l23pkg',
        'package_version': '1.0.0', 'package_type': 'industry',
        'package_sha256': planned['package_sha256'],
        'metadata': {'dependencies': [], 'component_kinds': ['type_dictionary'],
                     'counts': {'components': 1}},
        'storage_uri': str(manifest_path),
    }, actor='alice')
    registry.verify_artifact(
        artifact['id'], policy={'production': 'off'},
        env='production', actor='alice')
    published = registry.promote_artifact(
        artifact['id'], 'published', actor='alice', reason='L23 B 测试')
    ref = build_ref_for_content(
        'extension_package', manifest, tenant_id=101, env='staging',
        resolver_type='package_registry', resolver_ref=str(published['id']),
        plan_hash=planned['plan_hash'],
        manifest_sha256=published.get('manifest_sha256'))
    svc = ChangeControlService(db.ds)
    created = svc.create_change(_base_payload(
        'extension_package', title='L23 B package',
        publisher='acme', namespace='acme.industry',
        package_code='acme.industry.l23pkg', package_version='1.0.0',
        plan_hash=planned['plan_hash'], execution_ref=ref,
        targets=[{'tenant_id': 101, 'env': 'staging',
                  'ring_code': 'canary'}]))
    submitted = svc.submit_change(created['change_code'])
    assert submitted['status'] == 'approved'
    rollout = FleetRolloutService(
        db.ds, health_checker=lambda tenant, env: False)
    plan = rollout.create_plan(
        created['change_code'], ['canary'], strategy='rings',
        auto_rollback=True, actor={'id': 'alice'})
    result = rollout.start(plan['id'], actor={'id': 'alice'})
    step = db.ds.query(
        'SELECT * FROM rollout_steps WHERE rollout_plan_id = ?',
        (plan['id'],))[0]
    assert result['status'] == 'rolled_back'
    # 真实执行写业务行与安装态；健康失败后真实卸载并标记 compensated
    assert step['status'] == 'compensated', step
    assert step['result_ref'].startswith('uninstall:')
    assert 'compensated' in (step['receipt_json'] or '')
    rows = db.conn.execute(
        "SELECT COUNT(*) FROM extension_package_installations "
        "WHERE package_code = 'acme.industry.l23pkg' AND status = 'uninstalled'"
    ).fetchone()[0]
    assert rows >= 1

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
