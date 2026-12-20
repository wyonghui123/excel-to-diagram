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
