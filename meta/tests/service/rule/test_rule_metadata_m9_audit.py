# -*- coding: utf-8 -*-
"""M9-0b：rule_model_audit metadata_consistency 扩展与负向漂移测试。"""
import pytest

from meta.core import rule_custom_fields as rcf
from meta.core import rule_customization as rc
from meta.core import rule_package as rp
from meta.tools import metadata_gate
from meta.tools import rule_model_audit as audit

pytestmark = pytest.mark.unit


def _codes(findings):
    return {item['code'] for item in findings}


def test_metadata_consistency_passes_without_m9_drift():
    findings = audit.audit_metadata_consistency()
    assert findings == []


def test_owner_drift_is_detected_as_bundle_specs_diverge(monkeypatch):
    monkeypatch.setattr(
        rcf, 'BUNDLE_REQUIRED_FIELDS', ('object_id',))
    findings = audit.audit_metadata_consistency()
    assert 'BUNDLE_SPECS_DIVERGE' in _codes(findings)


def test_package_owner_drift_is_detected(monkeypatch):
    monkeypatch.setattr(
        rp, 'PACKAGE_MANIFEST_FIELDS',
        tuple(rp.PACKAGE_MANIFEST_FIELDS) + ('extra_field',))
    findings = audit.audit_metadata_consistency()
    assert 'BUNDLE_SPECS_DIVERGE' in _codes(findings)


def test_rule_targets_drift_is_detected(monkeypatch):
    from meta.core.rule_targets import RULE_TARGETS

    monkeypatch.setitem(
        RULE_TARGETS['decision_table'], 'value_fields', ('code',))
    findings = audit.audit_metadata_consistency()
    assert 'RULE_TARGET_FIELDS_DIVERGE' in _codes(findings)


def test_customization_axis_drift_is_detected(monkeypatch):
    monkeypatch.setattr(rc, 'CUSTOMIZATION_AXES', ('org_id',))
    findings = audit.audit_metadata_consistency()
    assert 'CUSTOMIZATION_AXIS_DIVERGE' in _codes(findings)


def test_dynamic_enum_in_new_schema_is_detected(monkeypatch):
    from meta.core import schema_metadata as sm

    real_map = sm.schema_field_map
    real_enum = sm.schema_enum_values

    def fake_map(schema_name):
        if schema_name == 'rule_package':
            return {'layer': {'id': 'layer', 'name': '层', 'type': 'string'}}
        if schema_name == 'decision_variant':
            return {}
        if schema_name == 'rule_custom_field':
            return {}
        if schema_name == 'rule_package_component':
            return {}
        return real_map(schema_name)

    def fake_enum(schema_name, field_id):
        if schema_name == 'rule_package' and field_id == 'layer':
            return ('base', 'partner', 'tenant')
        return real_enum(schema_name, field_id)

    monkeypatch.setattr(sm, 'schema_field_map', fake_map)
    monkeypatch.setattr(sm, 'schema_enum_values', fake_enum)
    findings = audit.audit_metadata_consistency()
    assert 'SCHEMA_DYNAMIC_ENUM_COPIED' in _codes(findings)
    assert 'PACKAGE_SCHEMA_FIELD_DIVERGE' in _codes(findings)
    assert 'CUSTOM_FIELD_SCHEMA_DIVERGE' in _codes(findings)


def test_package_component_target_drift_is_detected(monkeypatch):
    monkeypatch.setattr(
        rp, 'PACKAGE_COMPONENT_TARGETS',
        tuple(rp.PACKAGE_COMPONENT_TARGETS) + ('unknown_target',))
    findings = audit.audit_metadata_consistency()
    assert 'PACKAGE_TARGET_DIVERGE' in _codes(findings)


def test_decision_meta_customization_drift_is_detected(monkeypatch):
    original = rc.customization_decision_meta

    def fake_meta():
        meta = original()
        meta['axes'] = [dict(meta['axes'][0], label='篡改标签')] + list(
            meta['axes'][1:])
        return meta

    monkeypatch.setattr(rc, 'customization_decision_meta', fake_meta)
    findings = audit.audit_metadata_consistency()
    assert 'DECISION_META_DIVERGE' in _codes(findings)


def test_frontend_hardcoded_axis_is_detected(tmp_path, monkeypatch):
    target = tmp_path / 'src' / 'views' / 'RuleCenter' / 'decisionConfig.js'
    target.parent.mkdir(parents=True)
    target.write_text(
        "payload.scope_org_id = form.scope_org_id\n", encoding='utf-8')
    hits = audit._frontend_metadata_hardcode_hits(
        tmp_path, ('scope_org_id',))
    assert ('src/views/RuleCenter/decisionConfig.js', 'scope_org_id') in hits

    monkeypatch.setattr(
        audit, '_frontend_metadata_hardcode_hits',
        lambda root, columns: [('fake.vue', 'scope_org_id')])
    findings = audit.audit_metadata_consistency()
    assert 'FRONTEND_METADATA_HARDCODE' in _codes(findings)


def test_extension_owner_drift_is_detected(monkeypatch):
    from meta.core import rule_extensions as rext

    monkeypatch.setattr(rext, 'EXTENSION_KINDS', ('fact_provider',))
    findings = audit.audit_metadata_consistency()
    assert 'EXTENSION_OWNER_DIVERGE' in _codes(findings)


def test_rule_ops_csv_contract_drift_is_detected(monkeypatch):
    from meta.services import rule_ops_service as rops

    monkeypatch.setattr(
        rops, 'ENTRY_CSV_COLUMNS', ('seq', 'not_in_schema'))
    findings = audit.audit_metadata_consistency()
    assert 'RULE_OPS_CSV_CONTRACT_DIVERGE' in _codes(findings)


def test_owner_error_codes_drift_is_detected(monkeypatch):
    monkeypatch.setattr(
        rcf, 'RULE_CUSTOM_FIELD_ERROR_CODES',
        ('RULE_CUSTOM_FIELD_MISSING', 'RULE_CUSTOM_FIELD_MISSING'))
    findings = audit.audit_metadata_consistency()
    assert 'OWNER_ERROR_CODES_DIVERGE' in _codes(findings)


def test_metadata_gate_runner_and_unknown_step(tmp_path):
    calls = []

    def fake_runner(argv):
        calls.append(argv)
        return {'returncode': 0, 'stdout': 'ok', 'stderr': ''}

    report = metadata_gate.run_gate(
        ['declaration_gate', 'migration_policy'], runner=fake_runner,
        migrations_dir=tmp_path)
    assert report['ok'] is True
    assert report['steps'][0]['name'] == 'declaration_gate'
    assert calls

    failed = metadata_gate.run_gate(
        ['declaration_gate'],
        runner=lambda argv: {'returncode': 1, 'stdout': '', 'stderr': 'bad'})
    assert failed['ok'] is False

    unknown = metadata_gate.run_gate(['no_such_step'])
    assert unknown['ok'] is False
    assert any('未知门禁步骤' in item for item in unknown['errors'])
