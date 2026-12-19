# -*- coding: utf-8 -*-
"""虚拟测试分发：扩展包/配置包全链路纯内存仿真（不建运行时表/API/UI/账本）。

模拟真实分发的验收语义（spec-layered-config-delivery §3.3/§3.4/§9/§15.15.6 #5）：
1. 虚拟租户安装 v1.0.0：零写入 plan → 显式物理子包拆分 → 纯内存 apply；
2. 租户覆盖/租户新增后升级 v1.0.1：默认 preserve/skip，不覆盖租户覆盖、不删新增，
   仅基线侧变更 update，双方都改 manual_merge；
3. revert 无显式审批拒绝、审批后 revert 生效；
4. 主数据种子走独立 L4 dry-run 轨（配置 apply 不触达种子行）；
5. scope 跨租户隔离与 push/生命周期/版本/账本记录契约校验。
"""
from __future__ import annotations

import copy

import pytest

from meta.core import customizing_package as cp
from meta.core import extension_package_contract as ep
from meta.core import master_data_seed_contract as seed_contract
from meta.core import upgrade_preview_contract as preview
from tools.lib import package_delivery_contract as delivery

pytestmark = pytest.mark.unit


def _row(kind, schema_name, suffix='1'):
    entity = cp.component_spec(kind)['entities'][schema_name]
    fields = set(entity['required_fields']) | set(entity['key_fields'])
    row = {}
    for field in sorted(fields):
        field_type = entity['field_types'].get(field, 'string')
        if field_type == 'integer':
            row[field] = int(suffix) if str(suffix).isdigit() else 1
        elif field_type == 'number':
            row[field] = 1.0
        elif field_type == 'boolean':
            row[field] = True
        elif isinstance(field_type, list):
            row[field] = '{}'
        else:
            row[field] = '%s_%s' % (field, suffix)
    return row


_KIND = 'type_dictionary'
_SCHEMA = 'type_definition'


def _entity():
    return cp.component_spec(_KIND)['entities'][_SCHEMA]


def _key_fields():
    return tuple(_entity()['key_fields'])


def _mutable_field():
    entity = _entity()
    key_fields = set(entity['key_fields'])
    if 'name' in entity['export_fields'] and 'name' not in key_fields:
        return 'name'
    for field in entity['export_fields']:
        if field in key_fields:
            continue
        if entity['field_types'].get(field) == 'string':
            return field
    raise AssertionError('未找到可修改的非键字段')


def _base_rows(version_tag):
    rows = [
        _row(_KIND, _SCHEMA, '1'),
        _row(_KIND, _SCHEMA, '2'),
        _row(_KIND, _SCHEMA, '3'),
    ]
    if version_tag != 'v1':
        mutable = _mutable_field()
        for index in (0, 1):
            rows[index] = dict(rows[index])
            rows[index][mutable] = 'vendor-%s-%d' % (version_tag, index + 1)
    return rows


def _component(rows, name='types'):
    return cp.seal_component(_KIND, name, {_SCHEMA: rows})


def _code_extension():
    return {
        'extension_id': 'acme_ext.wms_hook',
        'version': '1.0.0',
        'checksum': 'b' * 64,
        'platform_compat': '>=1.0.0 <2.0.0',
    }


def _seed_ref():
    return {
        'seed_code': 'acme.items',
        'version': '1.0.0',
        'hash': 'a' * 64,
        'scope': '*',
    }


def _manifest(version='1.0.0', *, tag='v1', scope='*', **overrides):
    kwargs = {
        'package_code': 'acme.industry.erp',
        'publisher': 'acme',
        'namespace': 'acme.industry',
        'package_type': 'industry',
        'version': version,
        'platform_compat': '>=1.0.0 <2.0.0',
        'scope': scope,
        'components': [_component(_base_rows(tag))],
    }
    kwargs.update(overrides)
    return ep.build_extension_manifest(**kwargs)


def _dispositions(plan):
    return {
        (item['component'], item['entity'], tuple(item['key'])):
            item['predicted_disposition']
        for item in plan['preview']['items']
    }


def _key(row):
    return preview.row_key(row, _key_fields())


def _find_row(rows, key):
    for row in rows.get(_KIND, {}).get(_SCHEMA, []):
        if _key(row) == key:
            return row
    return None


def _virtual_install(manifest, tenant_id):
    """虚拟安装：零写入 plan + 物理拆包 + 纯内存 apply 得到租户行快照。"""
    parts = ep.decompose_extension_package(manifest)
    baseline = parts['customizing_baseline']
    plan = ep.plan_extension_package_apply(manifest, tenant_id=tenant_id)
    assert plan['dry_run'] is True
    assert plan['applied'] is False
    assert plan['write_count'] == 0
    original = {}
    applied = cp.simulate_package_apply_in_memory(
        baseline, original, tenant_id=tenant_id)
    assert original == {}
    return plan, applied


def test_virtual_distribution_install_zero_write_and_subpackages():
    manifest = _manifest(
        code_extension=[_code_extension()],
        master_data_seed_refs=[_seed_ref()],
    )
    plan, applied = _virtual_install(manifest, tenant_id=101)
    assert [item['kind'] for item in manifest['artifacts']] == [
        'customizing_baseline', 'code_extension', 'seed_template_ref']
    assert plan['requires_stage'] is True
    assert plan['mode'] == 'stage'
    assert plan['delivery'] == 'pull'
    assert plan['seed_track'] == 'independent_l4_seed'
    assert plan['seed_refs'] == [_seed_ref()]
    assert plan['touches_master_data_rows'] is False
    assert plan['config_plan']['dry_run'] is True
    assert set(_dispositions(plan['config_plan']).values()) == {'insert'}
    assert len(plan['plan_hash']) == 64
    assert len(plan['extension_manifest_sha256']) == 64

    assert applied['write_count'] == len(_base_rows('v1'))
    assert len(applied['rows'][_KIND][_SCHEMA]) == len(_base_rows('v1'))

    record = {
        'package_code': manifest['package_code'],
        'package_type': manifest['package_type'],
        'version': manifest['version'],
        'package_sha256': ep.extension_manifest_sha256(manifest),
        'plan_hash': plan['plan_hash'],
        'tenant_id': 101,
        'env': 'virtual-sandbox',
        'status': 'applied',
        'previous_version': '',
        'rollback_ref': '',
        'approval': delivery.package_approval_env('package-install'),
        'operator': 'virtual-distribution-test',
        'code_release_id': '',
        'components': [{'component': _KIND, 'result': 'insert'}],
    }
    validated = delivery.validate_package_deployment_record(record)
    assert validated['plan_hash'] == plan['plan_hash']
    bad_record = dict(record)
    bad_record['plan_hash'] = 'not-a-sha'
    with pytest.raises(delivery.PackageDeliveryContractError) as exc_info:
        delivery.validate_package_deployment_record(bad_record)
    assert exc_info.value.code == 'PACKAGE_LEDGER_INVALID'
    with pytest.raises(delivery.PackageDeliveryContractError) as exc_info:
        delivery.package_approval_env('ghost-action')
    assert exc_info.value.code == 'PACKAGE_APPROVAL_ACTION_UNKNOWN'


def test_virtual_upgrade_preserves_overrides_and_manual_merge():
    manifest_v1 = _manifest()
    _, installed = _virtual_install(manifest_v1, tenant_id=101)
    base_rows = copy.deepcopy(installed['rows'])
    tenant_rows = copy.deepcopy(installed['rows'])

    rows = tenant_rows[_KIND][_SCHEMA]
    mutable = _mutable_field()
    row1_key = _key(rows[0])
    row2_key = _key(rows[1])
    row3_key = _key(rows[2])
    rows[0][mutable] = 'tenant-edit-1'
    rows.append(_row(_KIND, _SCHEMA, '9'))
    tenant_added_key = _key(rows[-1])

    manifest_v101 = _manifest(version='1.0.1', tag='v101')
    plan_snapshot = copy.deepcopy(tenant_rows)
    base_snapshot = copy.deepcopy(base_rows)
    plan = ep.plan_extension_package_apply(
        manifest_v101,
        tenant_id=101,
        existing_rows=tenant_rows,
        base_rows=base_rows,
        previous_version='1.0.0',
    )
    assert tenant_rows == plan_snapshot
    assert base_rows == base_snapshot
    assert plan['write_count'] == 0
    assert plan['delivery'] == 'pull'
    assert plan['mode'] == 'update'
    assert plan['touches_master_data_rows'] is False

    dispositions = _dispositions(plan['config_plan'])
    key_prefix = (_KIND, _SCHEMA)
    assert dispositions[key_prefix + (row1_key,)] == 'manual_merge'
    assert dispositions[key_prefix + (row2_key,)] == 'update'
    assert dispositions[key_prefix + (row3_key,)] == 'skip'
    assert dispositions[key_prefix + (tenant_added_key,)] == 'preserve'

    baseline_v101 = ep.decompose_extension_package(
        manifest_v101)['customizing_baseline']
    applied = cp.simulate_package_apply_in_memory(
        baseline_v101,
        tenant_rows,
        tenant_id=101,
        base_rows=base_rows,
        previous_version='1.0.0',
    )
    assert tenant_rows == plan_snapshot
    result_rows = applied['rows'][_KIND][_SCHEMA]
    row1 = _find_row(applied['rows'], row1_key)
    row2 = _find_row(applied['rows'], row2_key)
    row3 = _find_row(applied['rows'], row3_key)
    added = _find_row(applied['rows'], tenant_added_key)
    assert row1 is not None and row1[mutable] == 'tenant-edit-1'
    expected_vendor = _base_rows('v101')[1][mutable]
    assert row2 is not None and row2[mutable] == expected_vendor
    assert row3 is not None and row3[mutable] == _base_rows('v1')[2][mutable]
    assert added is not None
    assert len(result_rows) == len(base_rows[_KIND][_SCHEMA]) + 1
    assert applied['write_count'] == 1


def test_virtual_revert_requires_explicit_approval():
    manifest_v1 = _manifest()
    _, installed = _virtual_install(manifest_v1, tenant_id=101)
    policy = manifest_v1['override_policy']
    assert policy['revert_requires_approval'] is True
    assert policy['delete_requires_approval'] is True
    assert policy['default'] == 'preserve'

    base_rows = copy.deepcopy(installed['rows'])
    tenant_rows = copy.deepcopy(installed['rows'])
    rows = tenant_rows[_KIND][_SCHEMA]
    mutable = _mutable_field()
    rows[0][mutable] = 'tenant-edit-1'
    row1_key = _key(rows[0])
    manifest_v101 = _manifest(version='1.0.1', tag='v101')
    request = [(_KIND, _SCHEMA, list(row1_key))]

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        ep.plan_extension_package_apply(
            manifest_v101,
            tenant_id=101,
            existing_rows=tenant_rows,
            base_rows=base_rows,
            previous_version='1.0.0',
            revert_requests=request,
        )
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED

    plan = ep.plan_extension_package_apply(
        manifest_v101,
        tenant_id=101,
        existing_rows=tenant_rows,
        base_rows=base_rows,
        previous_version='1.0.0',
        revert_requests=request,
        approved_reverts=request,
    )
    dispositions = _dispositions(plan['config_plan'])
    assert dispositions[(_KIND, _SCHEMA, row1_key)] == 'revert'
    baseline_v101 = ep.decompose_extension_package(
        manifest_v101)['customizing_baseline']
    applied = cp.simulate_package_apply_in_memory(
        baseline_v101,
        tenant_rows,
        tenant_id=101,
        base_rows=base_rows,
        previous_version='1.0.0',
        revert_requests=request,
        approved_reverts=request,
    )
    reverted = _find_row(applied['rows'], row1_key)
    assert reverted is not None
    assert reverted[mutable] == _base_rows('v101')[0][mutable]


def test_virtual_seed_distribution_independent_dry_run():
    manifest = _manifest(master_data_seed_refs=[_seed_ref()])
    plan, _ = _virtual_install(manifest, tenant_id=101)
    assert plan['seed_track'] == 'independent_l4_seed'
    assert plan['config_plan']['write_count'] == 0
    assert seed_contract.validate_seed_ref(_seed_ref()) == _seed_ref()

    seed_manifest = {
        'seed_code': 'acme.items',
        'version': '1.0.0',
        'business_object': 'item',
        'scope': '*',
        'conflict_strategy': 'preserve',
        'business_key_fields': ['code'],
        'columns': ['code', 'name'],
    }
    rows = [
        {'code': 'I1', 'name': 'Item 1'},
        {'code': 'I2', 'name': 'Item 2'},
    ]
    existing = [{'code': 'I1', 'name': 'Tenant Edited'}]
    seed_plan = seed_contract.plan_seed_import(
        seed_manifest, rows, existing)
    assert seed_plan['dry_run'] is True
    assert seed_plan['applied'] is False
    assert seed_plan['write_count'] == 0
    assert seed_plan['errors'] == []
    actions = {
        tuple(item['key']): item['action'] for item in seed_plan['plan']}
    assert actions[('I1',)] == 'preserve'
    assert actions[('I2',)] == 'insert'
    assert seed_plan['summary']['preserve'] == 1
    assert seed_plan['summary']['insert'] == 1

    replay = seed_contract.plan_seed_import(
        seed_manifest, rows, list(rows))
    assert replay['write_count'] == 0
    assert all(item['action'] == 'skip' for item in replay['plan'])
    assert replay['summary']['skip'] == 2


def test_virtual_tenant_scope_isolation_and_patch_push_ledger():
    manifest = _manifest(scope=['101', '102'])
    _, tenant_a = _virtual_install(manifest, tenant_id=101)
    _, tenant_b = _virtual_install(manifest, tenant_id=102)
    rows_a = tenant_a['rows'][_KIND][_SCHEMA]
    rows_b = tenant_b['rows'][_KIND][_SCHEMA]
    mutable = _mutable_field()
    rows_a[0][mutable] = 'tenant-a-only'
    assert rows_b[0][mutable] == _base_rows('v1')[0][mutable]
    assert rows_a is not rows_b

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        ep.plan_extension_package_apply(manifest, tenant_id=103)
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_SCOPE_DENIED

    patch = _manifest(
        version='1.0.1',
        tag='v101',
        scope=['101', '102'],
        push_allowed=True,
        upgrade_policy={'delivery': 'push'},
        managed_properties=[{'component': _KIND, 'push': True}],
    )
    plan = ep.plan_extension_package_apply(
        patch,
        tenant_id=101,
        existing_rows=tenant_a['rows'],
        base_rows=tenant_a['rows'],
        previous_version='1.0.0',
    )
    assert plan['delivery'] == 'push'
    assert plan['mode'] == 'update'
    assert plan['write_count'] == 0
    assert ep.validate_version_bump(
        patch['package_code'], '1.0.0', '1.0.1') == '1.0.1'
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_version_bump(patch['package_code'], '1.0.1', '1.0.1')
    assert exc_info.value.code == ep.EXTENSION_VERSION_NOT_MONOTONIC

    assert ep.validate_lifecycle_transition('draft', 'published') == (
        'published')
    assert ep.validate_lifecycle_transition(
        'published', 'deprecated') == 'deprecated'
    assert ep.validate_lifecycle_transition(
        'deprecated', 'retired') == 'retired'
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_lifecycle_transition('draft', 'retired')
    assert exc_info.value.code == (
        ep.EXTENSION_INVALID_LIFECYCLE_TRANSITION)

    record = {
        'package_code': patch['package_code'],
        'package_type': patch['package_type'],
        'version': patch['version'],
        'package_sha256': ep.extension_manifest_sha256(patch),
        'plan_hash': plan['plan_hash'],
        'tenant_id': 101,
        'env': 'virtual-sandbox',
        'status': 'pending',
        'previous_version': '1.0.0',
        'rollback_ref': '',
        'approval': delivery.package_approval_env('package-upgrade'),
        'operator': 'virtual-distribution-test',
        'code_release_id': '',
        'components': [{'component': _KIND, 'result': 'update'}],
    }
    assert delivery.validate_package_deployment_record(
        record)['status'] == 'pending'
