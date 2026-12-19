# -*- coding: utf-8 -*-
"""AI-L5 扩展治理测试：版本兼容矩阵 / 启动健康 / 租户脚本载荷拒绝 / 审计守卫。"""
from __future__ import annotations

import pytest

from meta.core import rule_extensions as rex
from meta.tools import rule_model_audit as audit

pytestmark = pytest.mark.unit


def _fact_spec(**overrides):
    data = {
        'extension_id': 'ext_fact',
        'kind': 'fact_provider',
        'version': '1.0.0',
        'owner': 'partner_a',
        'capabilities': ('facts',),
        'tenant_scope': (1,),
        'contract': {
            'source': 'extension_provider',
            'fields': [{
                'field_id': 'ext_score', 'data_type': 'number',
                'label': '扩展分'}],
            'resolver': lambda object_id: [{
                'field_id': 'ext_score', 'data_type': 'number',
                'label': '扩展分'}],
        },
    }
    data.update(overrides)
    return data


def test_platform_compat_matrix_and_registration(monkeypatch):
    monkeypatch.setattr(rex, 'current_platform_version', lambda: '0.9.5')
    ok_spec = rex.ExtensionSpec(**_fact_spec(
        extension_id='ext_ok',
        platform_compat='>=0.9.0 <1.0.0',
        hook_version='v1'))
    bad_spec = rex.ExtensionSpec(**_fact_spec(
        extension_id='ext_bad',
        platform_compat='>=1.0.0'))

    rows = rex.compat_matrix(
        [ok_spec, bad_spec], platform_version='0.9.5')
    assert [(row['extension_id'], row['compatible']) for row in rows] == [
        ('ext_ok', True), ('ext_bad', False)]
    assert rows[0]['hook_version'] == 'v1'
    assert rows[0]['platform_compat'] == '>=0.9.0 <1.0.0'

    registry = rex.ExtensionRegistry()
    registry.register(ok_spec)
    assert registry.compat_matrix()[0]['compatible'] is True

    with pytest.raises(rex.RuleExtensionError) as incompatible:
        registry.register(bad_spec)
    assert incompatible.value.code == rex.RULE_EXTENSION_INCOMPATIBLE

    loaded = rex.ExtensionRegistry()
    loaded.load([ok_spec, bad_spec])
    summary = loaded.health_summary()
    assert summary['ok'] is False
    assert summary['total'] == 1
    assert summary['platform_version'] == '0.9.5'
    assert summary['errors'][0]['code'] == rex.RULE_EXTENSION_INCOMPATIBLE
    manifest = summary['extensions'][0]
    assert manifest['platform_compat'] == '>=0.9.0 <1.0.0'
    assert manifest['hook_version'] == 'v1'

    boot = rex.bootstrap_extensions(
        [_fact_spec(extension_id='ext_bad_boot',
                    platform_compat='>=1.0.0')],
        registry=rex.ExtensionRegistry())
    assert boot['ok'] is False
    assert boot['errors'][0]['code'] == rex.RULE_EXTENSION_INCOMPATIBLE


def test_invalid_platform_compat_and_hook_version_rejected():
    with pytest.raises(rex.RuleExtensionError) as bad_range:
        rex.ExtensionSpec(**_fact_spec(
            extension_id='ext_bad_range', platform_compat='not-a-range'))
    assert bad_range.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    registry = rex.ExtensionRegistry()
    with pytest.raises(rex.RuleExtensionError) as bad_hook:
        registry.register(rex.ExtensionSpec(
            **_fact_spec(extension_id='ext_bad_hook', hook_version='v2')))
    assert bad_hook.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    summary = rex.bootstrap_extensions(
        [_fact_spec(extension_id='ext_bad_hook2', hook_version='v2')],
        registry=rex.ExtensionRegistry())
    assert summary['ok'] is False
    assert summary['errors'][0]['code'] == rex.RULE_EXTENSION_CONTRACT_INVALID


def test_registry_rejects_script_payload_for_tenant_upload():
    registry = rex.ExtensionRegistry()
    script_spec = _fact_spec(
        extension_id='ext_script',
        contract={**_fact_spec()['contract'], 'script': 'print(1)'})
    with pytest.raises(rex.RuleExtensionError) as rejected:
        registry.register(rex.ExtensionSpec(**script_spec))
    assert rejected.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    nested_spec = _fact_spec(extension_id='ext_nested_script')
    nested_spec['contract'] = {
        **nested_spec['contract'],
        'fields': [{
            'field_id': 'ext_score', 'data_type': 'number',
            'label': '扩展分', 'source_code': 'return 1',
        }],
    }
    with pytest.raises(rex.RuleExtensionError) as nested_rejected:
        registry.register(rex.ExtensionSpec(**nested_spec))
    assert nested_rejected.value.code == rex.RULE_EXTENSION_CONTRACT_INVALID

    boot = rex.bootstrap_extensions(
        [script_spec], registry=rex.ExtensionRegistry())
    assert boot['ok'] is False
    assert boot['errors'][0]['code'] == rex.RULE_EXTENSION_CONTRACT_INVALID


def test_extension_governance_audit_passes_and_catches_eval(tmp_path):
    findings = audit.audit_extension_governance()
    assert [item for item in findings
            if item['level'] in ('error', 'warning')] == []
    assert audit._CHECKS['extension_governance'] is (
        audit.audit_extension_governance)

    missing = audit.audit_extension_governance(project_root=tmp_path)
    assert {item['code'] for item in missing} == {
        'EXTENSION_OWNER_MISSING'}

    target = tmp_path / 'meta' / 'core' / 'rule_extensions.py'
    target.parent.mkdir(parents=True)
    target.write_text(
        "def bad(payload):\n    return eval(payload)\n", encoding='utf-8')
    bad = audit.audit_extension_governance(project_root=tmp_path)
    codes = {item['code'] for item in bad}
    assert 'EXTENSION_SCRIPT_EVAL_FORBIDDEN' in codes
