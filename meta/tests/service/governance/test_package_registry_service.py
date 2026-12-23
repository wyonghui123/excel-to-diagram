# -*- coding: utf-8 -*-
"""PR-1.4 制品仓库服务测试：不可变/验签/状态机/依赖解析。"""
from __future__ import annotations

import pytest

from meta.core.package_registry_contract import (
    PackageRegistryError,
    REGISTRY_DEPENDENCY_UNRESOLVED,
    REGISTRY_INVALID,
    REGISTRY_SIGNATURE_INVALID,
    REGISTRY_VERSION_IMMUTABLE,
)
from meta.services.package_registry_service import PackageRegistryService

pytestmark = pytest.mark.unit


def _meta(code='acme.industry.erp', version='1.0.0', sha='a', **extra):
    meta = {
        'publisher': 'acme', 'namespace': 'acme.industry',
        'package_code': code, 'package_version': version,
        'package_type': 'customizing', 'package_sha256': sha * 64,
        'metadata': {'dependencies': [], 'component_kinds': ['component'],
                     'counts': {'components': 1}},
    }
    meta.update(extra)
    return meta


def _published(svc, meta):
    art = svc.publish_artifact(meta, actor='alice')
    if art['signature_ref']:
        svc.verify_artifact(art['id'], env='production', actor='alice')
    else:
        svc.verify_artifact(art['id'], policy={'production': 'off'},
                            env='production', actor='alice')
    return svc.promote_artifact(
        art['id'], 'published', actor='alice', reason='发布')


def test_register_immutable_and_idempotent(db):
    svc = PackageRegistryService(db.ds)
    first = svc.publish_artifact(_meta(), actor='alice')
    assert first['status'] == 'uploaded'
    assert first['duplicate'] is False
    again = svc.publish_artifact(_meta(), actor='alice')
    assert again['duplicate'] is True and again['id'] == first['id']
    with pytest.raises(PackageRegistryError) as exc:
        svc.publish_artifact(_meta(sha='b'), actor='alice')
    assert exc.value.code == REGISTRY_VERSION_IMMUTABLE
    with pytest.raises(PackageRegistryError) as exc:
        svc.publish_artifact(_meta(payload={'x': 1}), actor='alice')
    assert exc.value.code == REGISTRY_INVALID


def test_verify_signature_policy_and_fail_closed(db):
    svc = PackageRegistryService(db.ds)
    unsigned = svc.publish_artifact(_meta(), actor='alice')
    with pytest.raises(PackageRegistryError) as exc:
        svc.verify_artifact(unsigned['id'], env='production')
    assert exc.value.code == REGISTRY_SIGNATURE_INVALID
    row = svc.get_artifact(unsigned['id'])
    assert row['status'] == 'uploaded'
    assert row['signature_status'] == 'failed'

    # staging warn 允许 unsigned，但保留 warning
    second = svc.publish_artifact(_meta(version='1.0.1'), actor='alice')
    ok = svc.verify_artifact(second['id'], env='staging')
    assert ok['verified'] is True and ok['status'] == 'verified'
    assert ok['signature_status'] == 'unsigned'
    assert ok['warnings'] == ['unsigned_allowed']

    signed = svc.publish_artifact(
        _meta(version='1.0.2', signature_ref='cosign://acme/erp@sha256:abc'),
        actor='alice')
    verified = svc.verify_artifact(signed['id'], env='production')
    assert verified['status'] == 'verified'
    assert verified['signature_status'] == 'verified'

    bad_svc = PackageRegistryService(db.ds, verify_signature=lambda art: False)
    bad = bad_svc.publish_artifact(
        _meta(version='1.0.3', signature_ref='cosign://bad'),
        actor='alice')
    with pytest.raises(PackageRegistryError) as exc:
        bad_svc.verify_artifact(bad['id'], env='production')
    assert exc.value.code == REGISTRY_SIGNATURE_INVALID
    assert bad_svc.get_artifact(bad['id'])['signature_status'] == 'failed'


def test_lifecycle_and_revoke_requires_reason(db):
    svc = PackageRegistryService(db.ds)
    art = svc.publish_artifact(_meta(), actor='alice')
    svc.verify_artifact(art['id'], env='staging')
    published = svc.promote_artifact(
        art['id'], 'published', actor='alice', reason='发布')
    assert published['status'] == 'published'
    with pytest.raises(PackageRegistryError):
        svc.revoke_artifact(art['id'], reason='')
    revoked = svc.revoke_artifact(art['id'], reason='供应链事件', actor='sec')
    assert revoked['status'] == 'revoked'
    with pytest.raises(PackageRegistryError) as exc:
        svc.promote_artifact(art['id'], 'published', actor='sec')
    assert exc.value.code == REGISTRY_INVALID


def test_resolve_dependencies_highest_published_and_fail_closed(db):
    svc = PackageRegistryService(db.ds)
    _published(svc, _meta(code='acme.industry.base', version='1.0.0'))
    _published(svc, _meta(code='acme.industry.base', version='1.2.0', sha='b'))
    _published(svc, _meta(code='acme.industry.base', version='2.0.0', sha='c'))
    root_meta = _meta(
        code='acme.industry.erp', version='1.0.0',
        metadata={
            'dependencies': [{'package': 'acme.industry.base',
                              'version_range': '^1.0.0', 'optional': False}],
            'component_kinds': ['component'], 'counts': {},
        })
    _published(svc, root_meta)
    resolved = svc.resolve_dependencies(
        'acme.industry', 'acme.industry.erp', '1.0.0', publisher='acme')
    assert [item['package_code'] for item in resolved['resolved']] == [
        'acme.industry.base', 'acme.industry.erp']
    assert resolved['resolved'][0]['package_version'] == '1.2.0'
    assert resolved['resolved'][1]['package_version'] == '1.0.0'
    assert resolved['install_order'] == [
        'acme.industry.base', 'acme.industry.erp']

    # 未发布/不可解 fail-closed
    with pytest.raises(PackageRegistryError) as exc:
        svc.resolve_dependencies(
            'acme.industry', 'acme.industry.base', '^9.0.0', publisher='acme')
    assert exc.value.code == REGISTRY_DEPENDENCY_UNRESOLVED
    with pytest.raises(PackageRegistryError) as exc:
        svc.resolve_dependencies(
            'acme.industry', 'missing.pkg', '1.0.0', publisher='acme')
    assert exc.value.code == REGISTRY_DEPENDENCY_UNRESOLVED


def test_artifact_dependencies_revoke_impact_and_fail_closed(db):
    svc = PackageRegistryService(db.ds)
    base_art = _published(svc, _meta(
        code='acme.industry.base', version='1.0.0', sha='a'))
    _published(svc, _meta(
        code='acme.industry.erp', version='1.0.0', sha='e',
        metadata={
            'dependencies': [{'package': 'acme.industry.base',
                              'version_range': '^1.0.0', 'optional': False}],
            'component_kinds': ['component'], 'counts': {},
        }))
    deps = svc.artifact_dependencies(base_art['id'])
    assert deps['package_code'] == 'acme.industry.base'
    assert any(item['package_code'] == 'acme.industry.erp'
               for item in deps['dependents'])
    assert deps['deployment_impact']['available'] is True

    revoked = svc.revoke_artifact(base_art['id'], reason='CVE-2026-1', actor='sec')
    assert revoked['status'] == 'revoked'
    assert revoked['impact']['dependents']
    assert revoked['alert']['event'] == 'registry_artifact_revoked'
    again = svc.revoke_artifact(base_art['id'], reason='CVE-2026-1')
    assert again.get('already_revoked') is True
    # 已 revoke 的制品不可再被依赖解析选中（fail-closed）
    with pytest.raises(PackageRegistryError) as exc:
        svc.resolve_dependencies(
            'acme.industry', 'acme.industry.base', '1.0.0', publisher='acme')
    assert exc.value.code == REGISTRY_DEPENDENCY_UNRESOLVED


def test_where_used_target_keys_and_upgrade_impact(db):
    from meta.services.rule_package_delivery_service import (
        RulePackageDeliveryService)
    delivery = RulePackageDeliveryService(db.ds)
    record = {
        'package_code': 'acme.industry.erp', 'package_type': 'customizing',
        'version': '1.0.0', 'package_sha256': 'a' * 64,
        'plan_hash': 'b' * 64, 'tenant_id': 991, 'env': 'staging',
        'status': 'applied',
        'components': [{
            'component': 'type_dictionary', 'result': 'applied', 'rows': 2,
            'component_key': 'type_dictionary',
            'target_code': 'acme.industry.erp',
            'target_key': 'acme.industry.erp:type_dictionary',
            'artifact_digest': 'a' * 64,
            'entities': ['type_definition'],
        }],
    }
    created = delivery.record_deployment(record)
    assert created['created'] is True
    where_used = delivery.where_used_package(
        package_code='acme.industry.erp', component_key='type_dictionary')
    assert where_used['total'] == 1
    group = where_used['groups'][0]
    assert group['target_key'] == 'acme.industry.erp:type_dictionary'
    assert group['tenants'] == [991] and group['envs'] == ['staging']
    impact = delivery.upgrade_impact(
        'acme.industry.erp', target_version='1.1.0')
    assert impact['total_deployments'] == 1
    assert len(impact['needs_upgrade']) == 1
    assert impact['needs_upgrade'][0]['deployment_id'] == created['record']['id']
    same = delivery.upgrade_impact(
        'acme.industry.erp', target_version='1.0.0')
    assert same['needs_upgrade'] == []


def test_install_enforces_artifact_ref_and_freezes_resolved_dependencies(
        db, monkeypatch):
    from meta.core import customizing_package as cp
    from meta.core import extension_package_contract as extension
    from meta.services.rule_package_delivery_service import (
        PACKAGE_APPROVAL_REQUIRED,
        PackageDeliveryError,
        RulePackageDeliveryService,
    )

    monkeypatch.setenv('ENABLE_PACKAGE_REGISTRY', 'on')
    svc = PackageRegistryService(db.ds)
    _published(svc, _meta(code='acme.industry.base', version='1.0.0',
                          sha='d'))
    row = {
        'code': 'GOV_REG_TYPE', 'name': 'Registry 校验类型',
        'scope_bo': 'sales_order', 'level': 'header', 'direction': 0,
        'is_default': False, 'delivery_relevant': True, 'status': 'active',
        'document_category': 'standard',
    }
    component = cp.seal_component(
        'type_dictionary', 'types', {'type_definition': [row]})
    manifest = extension.build_extension_manifest(
        package_code='acme.industry.govtest', publisher='acme',
        namespace='acme.industry', package_type='industry', version='1.0.0',
        platform_compat='>=1.0.0 <2.0.0', scope='*',
        components=[component],
        dependencies=[{'package': 'acme.industry.base',
                       'version_range': '^1.0.0', 'optional': False}])
    delivery = RulePackageDeliveryService(db.ds)
    plan = delivery.plan_import(manifest, tenant_id=991, env='staging')

    base_meta = _meta(code='acme.industry.govtest', version='1.0.0')
    base_meta['package_sha256'] = plan['package_sha256']
    base_meta['package_type'] = plan['package_type']
    base_meta['signature_ref'] = 'cosign://acme/govtest@sha256:ok'
    art = svc.publish_artifact(base_meta, actor='alice')
    svc.verify_artifact(art['id'], env='production', actor='alice')
    approved = {'APPROVED_PACKAGE_INSTALL': '1'}

    with pytest.raises(PackageDeliveryError) as exc:
        delivery.apply_import(
            manifest, tenant_id=991, env='staging', operator='tester',
            approval_env=approved)
    assert exc.value.code == REGISTRY_SIGNATURE_INVALID

    revoked = svc.revoke_artifact(art['id'], reason='供应链撤回', actor='sec')
    with pytest.raises(PackageDeliveryError) as exc:
        delivery.apply_import(
            manifest, tenant_id=991, env='staging', operator='tester',
            approval_env=approved, artifact_ref=revoked['id'])
    assert exc.value.code == REGISTRY_SIGNATURE_INVALID

    # 新版本/同摘要重新登记验证通过后安装，依赖解析结果冻结入安装态
    fresh_meta = dict(base_meta, signature_ref='cosign://acme/govtest@sha256:v2')
    fresh_meta['package_version'] = '1.0.1'
    manifest2 = extension.build_extension_manifest(
        package_code='acme.industry.govtest', publisher='acme',
        namespace='acme.industry', package_type='industry', version='1.0.1',
        platform_compat='>=1.0.0 <2.0.0', scope='*',
        components=[component],
        dependencies=[{'package': 'acme.industry.base',
                       'version_range': '^1.0.0', 'optional': False}])
    plan2 = delivery.plan_import(manifest2, tenant_id=991, env='staging')
    fresh_meta['package_sha256'] = plan2['package_sha256']
    fresh_meta['package_type'] = plan2['package_type']
    fresh = svc.publish_artifact(fresh_meta, actor='alice')
    svc.verify_artifact(fresh['id'], env='production', actor='alice')
    installed = delivery.apply_import(
        manifest2, tenant_id=991, env='staging', operator='tester',
        approval_env=approved, artifact_ref=fresh['id'])
    assert installed['applied'] is True
    managed = installed['installation']['managed']
    assert managed['registry_artifact_id'] == fresh['id']
    resolved = managed['resolved_dependencies']
    assert len(resolved) == 1
    assert resolved[0]['package'] == 'acme.industry.base'
    assert [item['package_code'] for item in resolved[0]['resolved']] == [
        'acme.industry.base']
    assert resolved[0]['resolved'][0]['package_version'] == '1.0.0'
