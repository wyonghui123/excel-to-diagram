# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用 raw SQL 断言安装态/账本/配置行实际写入与保留语义。
"""AI-L6r 扩展包完整运行时测试：安装态/升级/回滚/托管边界/push 白名单/push 审计。"""
from __future__ import annotations

import pytest

from meta.core import customizing_package as cp
from meta.core import extension_package_contract as extension
from meta.core import upgrade_preview_contract as preview
from meta.services.rule_package_delivery_service import (
    PACKAGE_APPROVAL_REQUIRED,
    PACKAGE_CODE_EXTENSION_STAGE_PENDING,
    PACKAGE_INSTALLATION_NOT_FOUND,
    PACKAGE_LEDGER_STATUS_INVALID,
    PACKAGE_MIGRATION_APPROVAL_REQUIRED,
    PACKAGE_PUSH_NOT_ALLOWED,
    PACKAGE_REVERT_APPROVAL_REQUIRED,
    PackageDeliveryError,
    RulePackageDeliveryService,
)

pytestmark = pytest.mark.unit

INSTALL = {'APPROVED_PACKAGE_INSTALL': '1'}
UPGRADE = {'APPROVED_PACKAGE_UPGRADE': '1'}


def _type_row(code='SO_STD', name='标准销售订单', **overrides):
    row = {
        'code': code,
        'name': name,
        'scope_bo': 'sales_order',
        'level': 'header',
        'direction': 0,
        'is_default': False,
        'delivery_relevant': True,
        'status': 'active',
        'document_category': 'standard',
    }
    row.update(overrides)
    return row


def _numbering_row(code='SEQ_SO', name='销售订单号',
                   pattern='SO-{DATE:yyyymmdd}-{SEQ:4}', **overrides):
    row = {
        'code': code,
        'name': name,
        'pattern': pattern,
        'scope_fields': [],
        'date_field': 'order_date',
        'start_value': 1,
        'on_exhaust': 'error',
        'status': 'active',
    }
    row.update(overrides)
    return row


def _code_extension(**overrides):
    entry = {
        'extension_id': 'acme_ext.wms_hook',
        'version': '1.0.0',
        'checksum': 'b' * 64,
        'platform_compat': '>=1.0.0 <2.0.0',
    }
    entry.update(overrides)
    return entry


def _seed_ref(**overrides):
    ref = {
        'seed_code': 'acme.items',
        'version': '1.0.0',
        'hash': 'a' * 64,
        'scope': '*',
    }
    ref.update(overrides)
    return ref


def _manifest(rows, *, version='1.0.0', components=None, **overrides):
    if components is None:
        components = [cp.seal_component(
            'type_dictionary', 'types', {'type_definition': rows})]
    kwargs = {
        'package_code': 'acme.industry.erp',
        'publisher': 'acme',
        'namespace': 'acme.industry',
        'package_type': 'industry',
        'version': version,
        'platform_compat': '>=1.0.0 <2.0.0',
        'scope': '*',
        'components': components,
        'master_data_seed_refs': [_seed_ref()],
    }
    kwargs.update(overrides)
    return extension.build_extension_manifest(**kwargs)


def _count(db, sql, params=()):
    return db.conn.execute(sql, params).fetchone()[0]


def _installations(db):
    rows = db.conn.execute(
        'SELECT tenant_id, package_code, installed_version, status, '
        'source_deployment_id, managed_json FROM '
        'extension_package_installations ORDER BY id').fetchall()
    return rows


def test_install_upgrade_preserves_overrides_and_installation_state(db):
    svc = RulePackageDeliveryService(db.ds)
    v1_rows = [
        _type_row('SO_STD', 'Base v1'),
        _type_row('SO_KEEP', 'Keep v1'),
    ]
    v1 = _manifest(v1_rows)
    installed = svc.apply_import(
        v1, tenant_id=101, env='staging', operator='tester',
        user_id='u1', user_name='测试员', approval_env=INSTALL)
    assert installed['applied'] is True
    ledger_id = installed['ledger']['id']
    inst = installed['installation']
    assert inst['status'] == 'installed'
    assert inst['installed_version'] == '1.0.0'
    assert inst['source_deployment_id'] == ledger_id
    assert inst['managed']['component_kinds'] == ['type_dictionary']
    assert inst['managed']['mode'] == 'update'
    assert inst['managed']['code_release_id'] == ''
    # 种子引用只产出独立 L4 轨结果，不写主数据/种子账本
    assert installed['seed_track'] == 'independent_l4_seed'
    assert installed['seed_track_result'][0]['seed_code'] == 'acme.items'
    assert (installed['seed_track_result'][0]['status']
            == 'pending_seed_track')
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 0

    # 租户覆盖（改已有行）+ 租户新增行
    db.conn.execute(
        "UPDATE type_definitions SET name = ? "
        "WHERE tenant_id = ? AND code = ?", ('Tenant定制', 101, 'SO_STD'))
    db.conn.execute(
        "INSERT INTO type_definitions (tenant_id, code, name, scope_bo, "
        "level, direction, is_default, delivery_relevant, status, "
        "document_category) VALUES (?, 'SO_TENANT', '租户新增', "
        "'sales_order', 'header', 0, 0, 1, 'active', 'standard')", (101,))
    db.conn.commit()

    v2_rows = [
        _type_row('SO_STD', 'Base v2'),
        _type_row('SO_KEEP', 'Keep v2'),
        _type_row('SO_NEW', 'New v2'),
    ]
    v2 = _manifest(v2_rows, version='1.0.1')
    base_rows = {'type_dictionary': {'type_definition': list(v1_rows)}}
    plan = svc.plan_import(
        v2, tenant_id=101, env='staging', previous_version='1.0.0',
        base_rows=base_rows)
    assert plan['action'] == 'package-upgrade'
    assert plan['approval_env'] == 'APPROVED_PACKAGE_UPGRADE'
    assert plan['installed_version'] == '1.0.0'
    assert plan['disposition_counts'] == {
        'manual_merge': 1, 'update': 1, 'insert': 1, 'preserve': 1}
    # 版本必须单调递增
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(
            v2, tenant_id=101, env='staging', previous_version='1.0.1',
            base_rows=base_rows)
    assert exc_info.value.code == extension.EXTENSION_VERSION_NOT_MONOTONIC
    # 升级审批门禁：仅持有 install 审批会被拒
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            v2, tenant_id=101, env='staging', previous_version='1.0.0',
            base_rows=base_rows, approval_env=INSTALL)
    assert exc_info.value.code == PACKAGE_APPROVAL_REQUIRED

    upgraded = svc.apply_import(
        v2, tenant_id=101, env='staging', previous_version='1.0.0',
        base_rows=base_rows, approval_env=UPGRADE)
    assert upgraded['applied'] is True
    assert upgraded['write_count'] == 2
    assert upgraded['ledger']['previous_version'] == '1.0.0'
    names = {
        row[0]: row[1] for row in db.conn.execute(
            "SELECT code, name FROM type_definitions "
            "WHERE tenant_id = 101").fetchall()
    }
    assert names == {
        'SO_STD': 'Tenant定制',
        'SO_KEEP': 'Keep v2',
        'SO_NEW': 'New v2',
        'SO_TENANT': '租户新增',
    }
    inst = upgraded['installation']
    assert inst['status'] == 'upgraded'
    assert inst['installed_version'] == '1.0.1'
    assert inst['source_deployment_id'] == upgraded['ledger']['id']
    # 升级保留首次安装时间（同一条安装态记录）
    assert _count(
        db, 'SELECT COUNT(*) FROM extension_package_installations '
            "WHERE tenant_id = 101 AND package_code = 'acme.industry.erp'") == 1
    assert len(_installations(db)) == 1


def test_code_extension_requires_bound_release_fail_closed(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _manifest(
        [_type_row()], code_extension=[_code_extension()],
        master_data_seed_refs=[_seed_ref()])
    plan = svc.plan_import(manifest, tenant_id=101, env='staging')
    assert plan['requires_code_release'] is True
    assert plan['requires_stage'] is True
    assert plan['code_release_bound'] is False

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            manifest, tenant_id=101, env='staging', approval_env=INSTALL)
    assert exc_info.value.code == PACKAGE_CODE_EXTENSION_STAGE_PENDING
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 0
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM extension_package_installations') == 0
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 0

    applied = svc.apply_import(
        manifest, tenant_id=101, env='staging', approval_env=INSTALL,
        code_release_id='rel-2026-001')
    assert applied['applied'] is True
    assert applied['ledger']['code_release_id'] == 'rel-2026-001'
    assert applied['installation']['managed']['code_release_id'] == (
        'rel-2026-001')
    # 配置基线正常写，种子/主数据仍不写
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 1
    assert _count(db, 'SELECT COUNT(*) FROM seed_deployments') == 0


def test_tampered_artifacts_fail_closed_with_zero_writes(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _manifest([_type_row()])
    tampered = dict(manifest)
    tampered['artifacts'] = [dict(item) for item in manifest['artifacts']]
    tampered['artifacts'][0]['sha256'] = 'f' * 64
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(tampered, tenant_id=101, approval_env=INSTALL)
    assert exc_info.value.code == extension.EXTENSION_ARTIFACT_HASH_MISMATCH
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM extension_package_installations') == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 0


def test_push_whitelist_positive_negative_and_audit(db):
    svc = RulePackageDeliveryService(db.ds)
    v1 = _manifest([_type_row('SO_STD', 'Base v1')])
    svc.apply_import(v1, tenant_id=101, env='staging', approval_env=INSTALL)

    push_kwargs = {
        'push_allowed': True,
        'upgrade_policy': {'mode': 'update', 'delivery': 'push'},
        'managed_properties': [{'component': 'type_dictionary', 'push': True}],
    }
    v2 = _manifest(
        [_type_row('SO_STD', 'Base v2')], version='1.0.1', **push_kwargs)
    # 负向：push 必须有 previous_version（补丁子集升级）
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(v2, tenant_id=101, env='staging')
    assert exc_info.value.code == PACKAGE_PUSH_NOT_ALLOWED

    plan = svc.plan_import(
        v2, tenant_id=101, env='staging', previous_version='1.0.0',
        base_rows={'type_dictionary': {'type_definition': [
            _type_row('SO_STD', 'Base v1')]}})
    assert plan['delivery'] == 'push'
    assert plan['push_whitelist'] == ['type_dictionary']
    result = svc.apply_import(
        v2, tenant_id=101, env='staging', previous_version='1.0.0',
        base_rows={'type_dictionary': {'type_definition': [
            _type_row('SO_STD', 'Base v1')]}},
        approval_env=UPGRADE)
    assert result['applied'] is True
    assert result['installation']['managed']['delivery'] == 'push'
    names = [row[0] for row in db.conn.execute(
        "SELECT name FROM type_definitions WHERE tenant_id = 101 "
        "AND code = 'SO_STD'").fetchall()]
    assert names == ['Base v2']
    assert _count(
        db, "SELECT COUNT(*) FROM audit_logs WHERE object_type = "
            "'package_deployment' AND action = 'PUSH'") >= 1

    # 契约负向：未显式允许 push 的 managed 策略被拒
    with pytest.raises(extension.ExtensionPackageError) as exc_info:
        _manifest(
            [_type_row('SO_STD', 'Base v3')], version='1.0.2',
            push_allowed=True,
            upgrade_policy={'mode': 'update', 'delivery': 'push'},
            managed_properties=[{'component': 'type_dictionary'}])
    assert exc_info.value.code == extension.EXTENSION_PUSH_NOT_ALLOWED
    # 契约负向：含 code_extension 不允许 push
    with pytest.raises(extension.ExtensionPackageError) as exc_info:
        _manifest(
            [_type_row('SO_STD', 'Base v3')], version='1.0.2',
            code_extension=[_code_extension()],
            push_allowed=True,
            upgrade_policy={'mode': 'update', 'delivery': 'push'},
            managed_properties=[
                {'component': 'type_dictionary', 'push': True}])
    assert exc_info.value.code in (
        extension.EXTENSION_PUSH_NOT_ALLOWED,
        extension.EXTENSION_UPGRADE_POLICY_INVALID)


def test_lifecycle_install_gate_and_deprecation_warning(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _manifest([_type_row()])
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(manifest, tenant_id=101, lifecycle_state='draft')
    assert exc_info.value.code == extension.EXTENSION_LIFECYCLE_NOT_INSTALLABLE
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            manifest, tenant_id=101, approval_env=INSTALL,
            lifecycle_state='draft')
    assert exc_info.value.code == extension.EXTENSION_LIFECYCLE_NOT_INSTALLABLE
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(manifest, tenant_id=101, lifecycle_state='retired')
    assert exc_info.value.code == extension.EXTENSION_LIFECYCLE_NOT_INSTALLABLE
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(manifest, tenant_id=101, lifecycle_state='ghost')
    assert exc_info.value.code == (
        extension.EXTENSION_INVALID_LIFECYCLE_TRANSITION)
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0

    plan = svc.plan_import(manifest, tenant_id=101, lifecycle_state='deprecated')
    assert plan['lifecycle_state'] == 'deprecated'
    assert len(plan['warnings']) == 1
    assert 'deprecated' in plan['warnings'][0]
    applied = svc.apply_import(
        manifest, tenant_id=101, approval_env=INSTALL,
        lifecycle_state='deprecated')
    assert applied['applied'] is True
    assert len(applied['warnings']) == 1


def test_rollback_requires_explicit_revert_and_keeps_state_consistent(db):
    svc = RulePackageDeliveryService(db.ds)
    v1_rows = [_type_row('SO_STD', 'Base v1')]
    svc.apply_import(
        _manifest(v1_rows), tenant_id=101, env='staging', approval_env=INSTALL)
    v101 = _manifest(v1_rows, version='1.0.1')
    upgraded = svc.apply_import(
        v101, tenant_id=101, env='staging', previous_version='1.0.0',
        base_rows={'type_dictionary': {'type_definition': list(v1_rows)}},
        approval_env=UPGRADE)
    deployment_id = upgraded['ledger']['id']
    installation_id = upgraded['installation']['id']
    key_fields = tuple(
        cp.component_spec('type_dictionary')[
            'entities']['type_definition']['key_fields'])
    key = list(preview.row_key(v1_rows[0], key_fields))
    requests = [('type_dictionary', 'type_definition', key)]

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.rollback_installation(
            deployment_id, tenant_id=101, approval_env={},
            revert_requests=requests, approved_reverts=requests)
    assert exc_info.value.code == PACKAGE_APPROVAL_REQUIRED
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.rollback_installation(
            deployment_id, tenant_id=101,
            approval_env={'APPROVED_CONFIG_REVERT': '1'})
    assert exc_info.value.code == PACKAGE_REVERT_APPROVAL_REQUIRED
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.rollback_installation(
            deployment_id, tenant_id=101,
            approval_env={'APPROVED_CONFIG_REVERT': '1'},
            revert_requests=requests, approved_reverts=[])
    assert exc_info.value.code == PACKAGE_REVERT_APPROVAL_REQUIRED
    # 跨租户隔离
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.rollback_installation(
            deployment_id, tenant_id=202,
            approval_env={'APPROVED_CONFIG_REVERT': '1'},
            revert_requests=requests, approved_reverts=requests)
    assert exc_info.value.code == PACKAGE_INSTALLATION_NOT_FOUND

    rolled = svc.rollback_installation(
        deployment_id, tenant_id=101,
        approval_env={'APPROVED_CONFIG_REVERT': '1'},
        revert_requests=requests, approved_reverts=requests)
    assert rolled['rolled_back'] is True
    assert rolled['previous_version'] == '1.0.0'
    assert rolled['ledger']['status'] == 'reverted'
    assert rolled['ledger']['rollback_ref'] == 'ledger:%s' % deployment_id
    assert rolled['installation']['status'] == 'rolled_back'
    assert rolled['installation']['installed_version'] == '1.0.0'
    assert rolled['installation']['source_deployment_id'] == deployment_id
    # 重复回滚 fail-closed（账本已 reverted）
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.rollback_installation(
            deployment_id, tenant_id=101,
            approval_env={'APPROVED_CONFIG_REVERT': '1'},
            revert_requests=requests, approved_reverts=requests)
    assert exc_info.value.code == PACKAGE_LEDGER_STATUS_INVALID

    # 卸载：需审批，安装态与账本同步
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.uninstall_installation(
            installation_id, tenant_id=101, approval_env={})
    assert exc_info.value.code == PACKAGE_APPROVAL_REQUIRED
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.uninstall_installation(
            installation_id, tenant_id=202,
            approval_env={'APPROVED_CONFIG_REVERT': '1'})
    assert exc_info.value.code == PACKAGE_INSTALLATION_NOT_FOUND
    uninstalled = svc.uninstall_installation(
        installation_id, tenant_id=101,
        approval_env={'APPROVED_CONFIG_REVERT': '1'})
    assert uninstalled['uninstalled'] is True
    assert uninstalled['installation']['status'] == 'uninstalled'
    assert uninstalled['ledger']['status'] == 'reverted'
    again = svc.uninstall_installation(
        installation_id, tenant_id=101,
        approval_env={'APPROVED_CONFIG_REVERT': '1'})
    assert again['idempotent'] is True
    assert again['uninstalled'] is False


def test_code_release_rollback_requires_rollback_approval(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _manifest(
        [_type_row()], code_extension=[_code_extension()])
    result = svc.apply_import(
        manifest, tenant_id=101, env='staging', approval_env=INSTALL,
        code_release_id='rel-2026-002')
    deployment_id = result['ledger']['id']
    key_fields = tuple(
        cp.component_spec('type_dictionary')[
            'entities']['type_definition']['key_fields'])
    key = list(preview.row_key(_type_row(), key_fields))
    requests = [('type_dictionary', 'type_definition', key)]

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.rollback_installation(
            deployment_id, tenant_id=101,
            approval_env={'APPROVED_CONFIG_REVERT': '1'},
            revert_requests=requests, approved_reverts=requests)
    assert exc_info.value.code == PACKAGE_APPROVAL_REQUIRED

    rolled = svc.rollback_installation(
        deployment_id, tenant_id=101,
        approval_env={
            'APPROVED_CONFIG_REVERT': '1',
            'APPROVED_ROLLBACK': '1',
        },
        revert_requests=requests, approved_reverts=requests)
    assert rolled['rolled_back'] is True
    assert rolled['ledger']['rollback_ref'] == (
        'code_release_rollback:rel-2026-002')
    assert any(step['step'] == 'code_release_rollback'
               for step in rolled['rollback_steps'])
    # 无上一版本 → 安装态视为卸载
    assert rolled['installation']['status'] == 'uninstalled'


def test_upgrade_component_removal_requires_migration_plan_and_approval(db):
    svc = RulePackageDeliveryService(db.ds)
    v1_components = [
        cp.seal_component(
            'type_dictionary', 'types',
            {'type_definition': [_type_row()]}),
        cp.seal_component(
            'numbering', 'numbering',
            {'number_sequence': [_numbering_row()]}),
    ]
    v1 = _manifest([], components=v1_components)
    installed = svc.apply_import(
        v1, tenant_id=101, env='staging', approval_env=INSTALL)
    assert installed['installation']['managed']['component_kinds'] == [
        'numbering', 'type_dictionary']

    v2_update = _manifest([_type_row()], version='1.0.1')
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(
            v2_update, tenant_id=101, env='staging',
            previous_version='1.0.0')
    assert exc_info.value.code == extension.EXTENSION_MIGRATION_PLAN_REQUIRED

    v2_upgrade = _manifest(
        [_type_row()], version='1.0.1',
        upgrade_policy={
            'mode': 'upgrade',
            'migration_plan': {'steps': ['drop numbering component']},
        })
    plan = svc.plan_import(
        v2_upgrade, tenant_id=101, env='staging', previous_version='1.0.0')
    assert plan['removed_components'] == ['numbering']
    assert plan['requires_migration_approval'] is True
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            v2_upgrade, tenant_id=101, env='staging',
            previous_version='1.0.0', approval_env=UPGRADE)
    assert exc_info.value.code == PACKAGE_MIGRATION_APPROVAL_REQUIRED
    result = svc.apply_import(
        v2_upgrade, tenant_id=101, env='staging', previous_version='1.0.0',
        approval_env={'APPROVED_PACKAGE_UPGRADE': '1',
                      'APPROVED_MIGRATION': '1'})
    assert result['applied'] is True
    assert result['removed_components'] == ['numbering']
    assert result['installation']['managed']['component_kinds'] == [
        'type_dictionary']


def test_baseline_row_removal_requires_upgrade_mode(db):
    svc = RulePackageDeliveryService(db.ds)
    v1_rows = [_type_row('SO_STD', 'Base v1'), _type_row('SO_OLD', 'Old v1')]
    svc.apply_import(
        _manifest(v1_rows), tenant_id=101, env='staging', approval_env=INSTALL)
    v2 = _manifest([_type_row('SO_STD', 'Base v2')], version='1.0.1')
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(
            v2, tenant_id=101, env='staging', previous_version='1.0.0',
            base_rows={'type_dictionary': {'type_definition': list(v1_rows)}})
    assert exc_info.value.code == extension.EXTENSION_MIGRATION_PLAN_REQUIRED


def test_cross_tenant_installation_isolation(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _manifest([_type_row()])
    first = svc.apply_import(
        manifest, tenant_id=101, env='staging', approval_env=INSTALL)
    second = svc.apply_import(
        manifest, tenant_id=202, env='staging', approval_env=INSTALL)
    assert first['installation']['tenant_id'] == 101
    assert second['installation']['tenant_id'] == 202
    all_rows = svc.list_installations()
    assert len(all_rows) == 2
    only_101 = svc.list_installations(tenant_id=101)
    assert [row['tenant_id'] for row in only_101] == [101]
    plan_202 = svc.plan_import(manifest, tenant_id=202, env='staging')
    assert plan_202['installed_version'] == '1.0.0'

    # 仅 202 升级，不影响 101
    v2 = _manifest([_type_row(name='Base v2')], version='1.0.1')
    svc.apply_import(
        v2, tenant_id=202, env='staging', previous_version='1.0.0',
        base_rows={'type_dictionary': {'type_definition': [_type_row()]}},
        approval_env=UPGRADE)
    inst_101 = svc.list_installations(tenant_id=101)[0]
    inst_202 = svc.list_installations(tenant_id=202)[0]
    assert inst_101['installed_version'] == '1.0.0'
    assert inst_101['status'] == 'installed'
    assert inst_202['installed_version'] == '1.0.1'
    assert inst_202['status'] == 'upgraded'
    # 越权访问他人安装态 fail-closed（不泄露）
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.uninstall_installation(
            inst_202['id'], tenant_id=101,
            approval_env={'APPROVED_CONFIG_REVERT': '1'})
    assert exc_info.value.code == PACKAGE_INSTALLATION_NOT_FOUND
