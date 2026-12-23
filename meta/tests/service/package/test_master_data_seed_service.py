# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例构造主数据前置行并断言种子导入实际写入/未写入与独立账本。
"""AI-L4r 主数据种子运行时测试：独立账本/审批/行级错误/冲突策略/租户隔离。"""
from __future__ import annotations

import pytest

from meta.core import master_data_seed_contract as seed_contract
from meta.services.master_data_seed_service import (
    MasterDataSeedError,
    MasterDataSeedService,
    SEED_APPROVAL_REQUIRED,
    SEED_BUSINESS_OBJECT_INVALID,
    SEED_HASH_MISMATCH,
    SEED_IN_CONFIG_PACKAGE,
    SEED_LEDGER_REPLAY_CONFLICT,
    SEED_REVERT_APPROVAL_REQUIRED,
    SEED_ROW_APPLY_FAILED,
    SEED_SCOPE_DENIED,
)
from meta.services.rule_package_delivery_service import (
    PackageDeliveryError,
    RulePackageDeliveryService,
)
from tools.lib.release_manifest import canonical_json_sha256

pytestmark = pytest.mark.unit

APPROVED = {'APPROVED_SEED_APPLY': '1'}
APPROVED_REVERT = {
    'APPROVED_SEED_APPLY': '1',
    'APPROVED_CONFIG_REVERT': '1',
}


def _manifest(**overrides):
    data = {
        'seed_code': 'acme.rating_levels',
        'version': '1.0.0',
        'business_object': 'rating_scale_level',
        'scope': ['101', '202'],
        'conflict_strategy': 'preserve',
        'business_key_fields': ['scale_id', 'score'],
    }
    data.update(overrides)
    return data


def _row(scale_id, score=1.0, label='A', **overrides):
    row = {
        'scale_id': scale_id,
        'score': score,
        'label': label,
        'band_code': 'LOW',
        'sort_order': 1,
    }
    row.update(overrides)
    return row


def _count(db, sql, params=()):
    return db.conn.execute(sql, params).fetchone()[0]


def _insert_scale(db, tenant_id=101, code='SCALE_101'):
    cur = db.conn.execute(
        'INSERT INTO rating_scales (code, name, status, tenant_id) '
        'VALUES (?, ?, ?, ?)',
        (code, code, 'active', tenant_id))
    db.conn.commit()
    return cur.lastrowid


def test_plan_is_zero_write_and_scope_checked(db):
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    plan = svc.plan_import(
        _manifest(), [_row(scale_id)], tenant_id=101, env='staging')
    assert plan['dry_run'] is True
    assert plan['applied'] is False
    assert plan['write_count'] == 0
    assert plan['action'] == 'seed-apply'
    assert plan['approval_env'] == 'APPROVED_SEED_APPLY'
    assert len(plan['plan_hash']) == 64
    assert len(plan['seed_sha256']) == 64
    assert plan['table_name'] == 'rating_scale_levels'
    assert plan['summary']['insert'] == 1
    assert plan['summary']['error_count'] == 0
    assert plan['errors'] == []
    assert plan['items'][0]['action'] == 'insert'
    assert plan['items'][0]['key'] == [str(scale_id), '1.0']

    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101') == 0
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 0

    with pytest.raises(MasterDataSeedError) as exc:
        svc.plan_import(_manifest(), [_row(scale_id)], tenant_id=303)
    assert exc.value.code == SEED_SCOPE_DENIED


def test_apply_requires_approval_then_writes_and_ledgers(db):
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    with pytest.raises(MasterDataSeedError) as exc:
        svc.apply_import(
            _manifest(), [_row(scale_id)], tenant_id=101, env='staging',
            approval_env={})
    assert exc.value.code == SEED_APPROVAL_REQUIRED
    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101') == 0
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 0

    result = svc.apply_import(
        _manifest(), [_row(scale_id)], tenant_id=101, env='staging',
        operator='tester', user_id='u1', user_name='测试员',
        approval_env=APPROVED)
    assert result['applied'] is True
    assert result['write_count'] == 1
    assert result['idempotent'] is False
    assert result['ledger']['status'] == 'applied'
    assert result['ledger']['applied_by'] == 'tester'
    assert result['ledger']['seed_code'] == 'acme.rating_levels'
    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101 '
            "AND label = 'A'") == 1
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 1
    # 与 package_deployments 分账本
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0

    replay = svc.apply_import(
        _manifest(), [_row(scale_id)], tenant_id=101, env='staging',
        approval_env=APPROVED)
    assert replay['applied'] is False
    assert replay['idempotent'] is True
    assert replay['write_count'] == 0
    assert replay['ledger']['id'] == result['ledger']['id']
    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101') == 1
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 1


def test_preserve_skip_update_conflict_strategies(db):
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    first = svc.apply_import(
        _manifest(), [_row(scale_id)], tenant_id=101,
        approval_env=APPROVED)
    assert first['ledger']['status'] == 'applied'

    # 租户修改种子写入的行
    db.conn.execute(
        'UPDATE rating_scale_levels SET label = ? WHERE tenant_id = 101',
        ('租户覆盖',))
    db.conn.commit()

    # 同内容重放 → skip / preserve，不覆盖租户修改
    preserve_plan = svc.plan_import(
        _manifest(version='1.0.1', conflict_strategy='preserve'),
        [_row(scale_id, label='B')], tenant_id=101)
    assert preserve_plan['items'][0]['action'] == 'preserve'
    preserve = svc.apply_import(
        _manifest(version='1.0.1', conflict_strategy='preserve'),
        [_row(scale_id, label='B')], tenant_id=101,
        approval_env=APPROVED)
    assert preserve['write_count'] == 0
    assert preserve['ledger']['status'] == 'applied'
    assert _count(
        db, 'SELECT label FROM rating_scale_levels WHERE tenant_id = 101') == '租户覆盖'

    # 显式 update 策略 → 覆盖更新
    update_plan = svc.plan_import(
        _manifest(version='1.0.2', conflict_strategy='update'),
        [_row(scale_id, label='B')], tenant_id=101)
    assert update_plan['items'][0]['action'] == 'update'
    assert update_plan['items'][0]['changed_fields'] == ['label']
    update = svc.apply_import(
        _manifest(version='1.0.2', conflict_strategy='update'),
        [_row(scale_id, label='B')], tenant_id=101,
        approval_env=APPROVED)
    assert update['write_count'] == 1
    assert _count(
        db, 'SELECT label FROM rating_scale_levels WHERE tenant_id = 101') == 'B'

    # 与现状一致 → skip
    skip_plan = svc.plan_import(
        _manifest(version='1.0.3', conflict_strategy='update'),
        [_row(scale_id, label='B')], tenant_id=101)
    assert skip_plan['items'][0]['action'] == 'skip'
    assert skip_plan['items'][0]['changed_fields'] == []


def test_explicit_revert_requires_approval_then_overwrites(db):
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    svc.apply_import(
        _manifest(), [_row(scale_id, label='A')], tenant_id=101,
        approval_env=APPROVED)
    db.conn.execute(
        'UPDATE rating_scale_levels SET label = ? WHERE tenant_id = 101',
        ('租户覆盖',))
    db.conn.commit()

    key = [str(scale_id), '1.0']
    request = {'revert_requests': [key]}
    plan = svc.plan_import(
        _manifest(version='1.1.0'), [_row(scale_id, label='B')],
        tenant_id=101, **request)
    assert plan['items'][0]['action'] == 'revert'
    assert plan['items'][0]['requires_approval'] is True

    with pytest.raises(MasterDataSeedError) as missing_keys:
        svc.apply_import(
            _manifest(version='1.1.0'), [_row(scale_id, label='B')],
            tenant_id=101, approval_env=APPROVED_REVERT, **request)
    assert missing_keys.value.code == SEED_REVERT_APPROVAL_REQUIRED

    with pytest.raises(MasterDataSeedError) as missing_env:
        svc.apply_import(
            _manifest(version='1.1.0'), [_row(scale_id, label='B')],
            tenant_id=101, approval_env=APPROVED,
            approved_reverts=[key], **request)
    assert missing_env.value.code == SEED_REVERT_APPROVAL_REQUIRED
    assert _count(
        db, 'SELECT label FROM rating_scale_levels WHERE tenant_id = 101') == '租户覆盖'

    result = svc.apply_import(
        _manifest(version='1.1.0'), [_row(scale_id, label='B')],
        tenant_id=101, approval_env=APPROVED_REVERT,
        approved_reverts=[key], **request)
    assert result['write_count'] == 1
    assert _count(
        db, 'SELECT label FROM rating_scale_levels WHERE tenant_id = 101') == 'B'


def test_row_level_errors_and_partial_failed_status(db):
    scale_id = _insert_scale(db)
    svc = MasterDataSeedService(db.ds)
    rows = [
        _row(scale_id, score=1.0, label='A'),
        {'scale_id': scale_id, 'score': 2.0},  # 缺必填 label
    ]
    plan = svc.plan_import(_manifest(), rows, tenant_id=101)
    assert plan['summary']['insert'] == 1
    assert plan['summary']['error_count'] == 1
    assert plan['errors'][0]['code'] == seed_contract.SEED_ROW_INVALID
    assert plan['errors'][0]['fields'] == ['label']

    partial = svc.apply_import(
        _manifest(), rows, tenant_id=101, approval_env=APPROVED)
    assert partial['write_count'] == 1
    assert partial['ledger']['status'] == 'partial'
    assert partial['ledger']['result']['errors'][0]['code'] == seed_contract.SEED_ROW_INVALID
    assert _count(
        db, 'SELECT COUNT(*) FROM rating_scale_levels WHERE tenant_id = 101') == 1

    # DB CHECK 失败的 row 级错误 → 单行 failed 账本，不影响其他批次
    bad_rows = [_row(scale_id, score=2.0, label='C', band_code='BAD')]
    failed = svc.apply_import(
        _manifest(version='1.2.0'), bad_rows, tenant_id=101,
        approval_env=APPROVED)
    assert failed['write_count'] == 0
    assert failed['ledger']['status'] == 'failed'
    assert failed['row_results'][0]['result'] == 'failed'
    assert failed['row_results'][0]['code'] == SEED_ROW_APPLY_FAILED
    assert failed['ledger']['result']['errors'][0]['code'] == SEED_ROW_APPLY_FAILED


def test_tenant_isolation_rows_and_ledger(db):
    scale_101 = _insert_scale(db, tenant_id=101, code='SCALE_A')
    scale_202 = _insert_scale(db, tenant_id=202, code='SCALE_B')
    svc = MasterDataSeedService(db.ds)
    svc.apply_import(
        _manifest(), [_row(scale_101, label='A')], tenant_id=101,
        env='staging', approval_env=APPROVED)
    plan_202 = svc.plan_import(
        _manifest(), [_row(scale_202, label='Z')], tenant_id=202,
        env='staging')
    # 101 已存在的 scale 不影响 202 的计划
    assert plan_202['summary']['insert'] == 1
    result_202 = svc.apply_import(
        _manifest(), [_row(scale_202, label='Z')], tenant_id=202,
        env='staging', approval_env=APPROVED)
    assert result_202['write_count'] == 1
    assert _count(
        db, 'SELECT label FROM rating_scale_levels WHERE tenant_id = 101') == 'A'
    assert _count(
        db, 'SELECT label FROM rating_scale_levels WHERE tenant_id = 202') == 'Z'

    items_101 = svc.list_deployments(tenant_id=101, env='staging')
    items_202 = svc.list_deployments(tenant_id=202, env='staging')
    assert [item['tenant_id'] for item in items_101] == [101]
    assert [item['tenant_id'] for item in items_202] == [202]
    assert svc.get_deployment(items_101[0]['id'])['seed_code'] == 'acme.rating_levels'


def test_seed_rejected_in_config_package_and_invalid_targets(db):
    svc = MasterDataSeedService(db.ds)
    scale_id = _insert_scale(db)
    with pytest.raises(MasterDataSeedError) as embedded:
        svc.plan_import(
            {'seed_code': 'acme.rating_levels', 'version': '1.0.0',
             'business_object': 'rating_scale_level', 'scope': '*',
             'business_key_fields': ['scale_id', 'score'],
             'components': [{'kind': 'master_data_seed', 'payload': {}}]},
            [_row(scale_id)], tenant_id=101)
    assert embedded.value.code == SEED_IN_CONFIG_PACKAGE

    with pytest.raises(MasterDataSeedError) as bad_target:
        svc.plan_import(
            _manifest(business_object='sales_order'), [_row(scale_id)],
            tenant_id=101)
    assert bad_target.value.code == SEED_BUSINESS_OBJECT_INVALID

    digest = canonical_json_sha256({'tampered': True})
    with pytest.raises(MasterDataSeedError) as mismatch:
        svc.plan_import(
            _manifest(hash=digest), [_row(scale_id)], tenant_id=101)
    assert mismatch.value.code == SEED_HASH_MISMATCH

    # 服务层兜底：配置包 payload 内嵌种子行字段被拒绝
    delivery = RulePackageDeliveryService(db.ds)
    with pytest.raises(PackageDeliveryError) as delivery_exc:
        delivery.plan_import(
            {'package_format_version': '1.0', 'package_code': 'acme.bad',
             'publisher': 'acme', 'version': '1.0.0', 'scope': '*',
             'components': [{
                 'kind': 'type_dictionary', 'name': 'types',
                 'schema_version': '1.0',
                 'payload': {'type_definition': [], 'seed_rows': [_row(scale_id)]},
             }]},
            tenant_id=101)
    assert delivery_exc.value.code == 'CUSTOMIZING_PACKAGE_SEED_FORBIDDEN'


def test_ledger_replay_conflict_and_validation(db):
    svc = MasterDataSeedService(db.ds)
    digest = 'a' * 64
    plan_hash = 'b' * 64
    base_record = {
        'tenant_id': 101, 'env': 'staging',
        'seed_code': 'acme.rating_levels', 'version': '1.0.0',
        'seed_sha256': digest, 'plan_hash': plan_hash,
        'status': 'applied', 'approval': 'APPROVED_SEED_APPLY',
        'applied_by': 'tester', 'result': {},
    }
    created = svc.record_deployment(base_record, user_id='u1',
                                    user_name='测试员')
    assert created['created'] is True
    again = svc.record_deployment(base_record)
    assert again['idempotent'] is True
    with pytest.raises(MasterDataSeedError) as conflict:
        svc.record_deployment({**base_record, 'plan_hash': 'c' * 64})
    assert conflict.value.code == SEED_LEDGER_REPLAY_CONFLICT

    with pytest.raises(MasterDataSeedError) as invalid:
        svc.record_deployment({**base_record, 'status': 'pending'})
    assert invalid.value.code == 'SEED_LEDGER_INVALID'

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
