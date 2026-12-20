# -*- coding: utf-8 -*-
"""Phase 0 分层交付守卫与验收命令集测试（AI-L0/L1/L2/L10/L11）。"""
import json
from pathlib import Path

import pytest

from meta.tools import layer_acceptance
from meta.tools import rule_model_audit as audit

pytestmark = pytest.mark.unit


def _codes(findings):
    return {item['code'] for item in findings}


def test_phase0_audits_pass_on_repo():
    findings = (
        audit.audit_layered_delivery()
        + audit.audit_doc_ssot()
        + audit.audit_metadata_driven()
    )
    assert [item for item in findings
            if item['level'] in ('error', 'warning')] == []
    # CD-3：doc_flow_rule 元数据债务已清零（schema 已迁入且含 tenant_id）
    assert not any(item['code'] == 'METADATA_SCHEMA_DEBT' for item in findings)
    from meta.core import schema_metadata as sm
    assert 'tenant_id' in sm.schema_field_names('doc_flow_rule')


def test_layered_delivery_detects_forbidden_rule_target(monkeypatch):
    from meta.core.rule_targets import RULE_TARGETS

    monkeypatch.setitem(RULE_TARGETS, 'doc_flow_edges', {
        'source': 'doc_flow',
        'table': 'doc_flow_edges',
        'label': '流转边',
        'key_fields': ('id',),
        'value_fields': (),
        'required': (),
    })
    findings = audit.audit_layered_delivery()
    assert 'CONFIG_PACKAGE_FORBIDDEN_TARGET' in _codes(findings)


def test_layered_delivery_detects_forbidden_package_component(monkeypatch):
    from meta.core import rule_package as rp

    monkeypatch.setattr(
        rp, 'PACKAGE_COMPONENT_TARGETS',
        tuple(rp.PACKAGE_COMPONENT_TARGETS) + ('doc_flow_rule',))
    findings = audit.audit_layered_delivery()
    assert 'CONFIG_PACKAGE_FORBIDDEN_COMPONENT' in _codes(findings)


def test_layered_delivery_detects_duplicate_layer_list_and_missing_adr(tmp_path):
    target = tmp_path / 'meta' / 'core' / 'extra_layers.py'
    target.parent.mkdir(parents=True)
    target.write_text(
        "DELIVERY_LAYERS = ('L0', 'L1')\n", encoding='utf-8')
    findings = audit.audit_layered_delivery(project_root=tmp_path)
    codes = _codes(findings)
    assert 'LAYER_LIST_DUPLICATED' in codes
    assert 'LAYERED_ADR_MISSING' in codes


def test_layered_delivery_detects_forbidden_literal_in_config_package_module(
        tmp_path):
    target = tmp_path / 'meta' / 'core' / 'customizing_package.py'
    target.parent.mkdir(parents=True)
    target.write_text(
        "TARGET_TABLE = 'doc_flow_edges'\n", encoding='utf-8')
    findings = audit.audit_layered_delivery(project_root=tmp_path)
    assert 'CONFIG_PACKAGE_FORBIDDEN_LITERAL' in _codes(findings)


def test_doc_ssot_detects_duplicated_component_and_disposition_lists(tmp_path):
    real_spec = audit._PROJECT_ROOT / audit._LAYERED_SPEC_REL
    spec_target = tmp_path / audit._LAYERED_SPEC_REL
    spec_target.parent.mkdir(parents=True)
    spec_target.write_text(
        real_spec.read_text(encoding='utf-8'), encoding='utf-8')
    consumer = (
        tmp_path
        / 'docs/adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md')
    consumer.parent.mkdir(parents=True)
    consumer.write_text(
        '- `type_dictionary` / `numbering` / `control_parameter` / '
        '`line_type_assignment` / `doc_conversion` / `attribute_dictionary` '
        '/ `rule_model`\n'
        '- `insert` / `update` / `skip` / `preserve` / `manual_merge` / '
        '`revert`\n',
        encoding='utf-8')
    findings = audit.audit_doc_ssot(project_root=tmp_path)
    codes = _codes(findings)
    assert 'SSOT_COMPONENT_LIST_DUPLICATED' in codes
    assert 'SSOT_DISPOSITION_DUPLICATED' in codes


def test_doc_ssot_detects_missing_spec(tmp_path):
    findings = audit.audit_doc_ssot(project_root=tmp_path)
    assert 'SSOT_SPEC_MISSING' in _codes(findings)


def test_doc_ssot_detects_component_owner_drift(monkeypatch):
    from meta.core import customizing_package as cp

    monkeypatch.setattr(
        cp, 'COMPONENT_KINDS', tuple(reversed(cp.COMPONENT_KINDS)))
    findings = audit.audit_doc_ssot()
    assert 'SSOT_COMPONENT_OWNER_DIVERGE' in _codes(findings)


def test_doc_ssot_detects_disposition_owner_drift(monkeypatch):
    from meta.core import upgrade_preview_contract as preview

    monkeypatch.setattr(
        preview, 'PREDICTED_DISPOSITIONS',
        tuple(reversed(preview.PREDICTED_DISPOSITIONS)))
    findings = audit.audit_doc_ssot()
    assert 'SSOT_DISPOSITION_OWNER_DIVERGE' in _codes(findings)


def test_doc_ssot_detects_extension_owner_drift(monkeypatch):
    from meta.core import extension_package_contract as ep

    monkeypatch.setattr(
        ep, 'EXTENSION_PACKAGE_TYPES',
        tuple(ep.EXTENSION_PACKAGE_TYPES) + ('ghost_vocab',))
    findings = audit.audit_doc_ssot()
    assert 'SSOT_EXTENSION_OWNER_DIVERGE' in _codes(findings)


def test_metadata_driven_detects_component_export_field_drift(monkeypatch):
    from meta.core import customizing_package as cp

    original = cp.component_registry()

    def _drifted():
        data = json.loads(json.dumps(original))
        first_kind = cp.COMPONENT_KINDS[0]
        first_schema = next(iter(data[first_kind]['entities']))
        data[first_kind]['entities'][first_schema]['export_fields'] = ['ghost']
        return data

    monkeypatch.setattr(cp, 'component_registry', _drifted)
    findings = audit.audit_metadata_driven()
    assert 'METADATA_COMPONENT_EXPORT_DRIFT' in _codes(findings)


def test_rule_targets_legacy_fields_derived_from_schema_metadata():
    from meta.core.rule_targets import RULE_TARGETS
    from meta.core.schema_metadata import derive_rule_target_fields

    for target in ('control_parameter_value', 'line_type_assignment',
                   'contract_clause_rule'):
        spec = RULE_TARGETS[target]
        derived = derive_rule_target_fields(spec['schema'])
        assert derived is not None
        for key in ('key_fields', 'value_fields', 'required'):
            assert tuple(spec[key]) == derived[key]
    assert RULE_TARGETS['contract_clause_rule']['value_fields'][4] == 'enabled'
    assert RULE_TARGETS['control_parameter_value']['required'] == (
        'control_parameter_id', 'value')


def test_metadata_driven_detects_rule_target_not_derived(monkeypatch):
    from meta.core.rule_targets import RULE_TARGETS

    original = dict(RULE_TARGETS['control_parameter_value'])
    tampered = dict(original, value_fields=('ghost',))
    monkeypatch.setitem(RULE_TARGETS, 'control_parameter_value', tampered)
    findings = audit.audit_metadata_driven()
    assert 'METADATA_RULE_TARGET_NOT_DERIVED' in _codes(findings)


def test_metadata_driven_detects_unknown_target_field(monkeypatch):
    from meta.core.rule_targets import RULE_TARGETS

    monkeypatch.setitem(RULE_TARGETS, 'tmp_target', {
        'source': 'tmp',
        'table': 'control_parameter_values',
        'label': '临时目标',
        'key_fields': ('ghost_field',),
        'value_fields': (),
        'required': (),
    })
    findings = audit.audit_metadata_driven()
    assert 'METADATA_RULE_TARGET_FIELD_UNKNOWN' in _codes(findings)


def test_metadata_driven_detects_provenance_owner_drift(monkeypatch):
    from meta.core import attribute_origin as ao

    monkeypatch.setattr(
        ao, 'PROVENANCE_FIELDS',
        tuple(ao.PROVENANCE_FIELDS) + ('ghost_prov',))
    findings = audit.audit_metadata_driven()
    assert 'METADATA_PROVENANCE_FIELD_MISSING' in _codes(findings)


def test_metadata_driven_detects_owner_enum_in_schema(monkeypatch):
    from meta.core import schema_metadata as sm

    original = sm.schema_enum_values

    def _fake_enum(schema_name, field_id):
        if schema_name == 'attribute_definition' and field_id == 'origin':
            return ('platform', 'extension', 'tenant')
        return original(schema_name, field_id)

    monkeypatch.setattr(sm, 'schema_enum_values', _fake_enum)
    findings = audit.audit_metadata_driven()
    assert 'METADATA_OWNER_ENUM_DUPLICATED' in _codes(findings)


def test_metadata_driven_detects_install_runtime_table_drift(monkeypatch):
    from meta.core import extension_package_contract as epc

    monkeypatch.setattr(
        epc, 'INSTALLATION_FIELDS',
        tuple(epc.INSTALLATION_FIELDS) + ('ghost_install_col',))
    findings = audit.audit_metadata_driven()
    assert 'METADATA_RUNTIME_TABLE_DRIFT' in _codes(findings)


def test_metadata_driven_detects_feature_flag_schema_owner_enum(monkeypatch):
    from meta.core import schema_metadata as sm

    original = sm.schema_enum_values

    def _fake_enum(schema_name, field_id):
        if schema_name == 'feature_flag_overrides' and field_id == 'state':
            return ('on', 'off')
        return original(schema_name, field_id)

    monkeypatch.setattr(sm, 'schema_enum_values', _fake_enum)
    findings = audit.audit_metadata_driven()
    assert 'METADATA_OWNER_ENUM_DUPLICATED' in _codes(findings)


def test_metadata_driven_detects_release_flag_default_open(monkeypatch):
    from meta.core import release_train_contract as rtc

    name = 'ENABLE_RELEASE_TRAIN_GATES'
    original = rtc.RELEASE_FEATURE_FLAGS[name]
    monkeypatch.setitem(
        rtc.RELEASE_FEATURE_FLAGS, name,
        dict(original, default=True))
    findings = audit.audit_metadata_driven()
    assert 'METADATA_RELEASE_FLAG_DEFAULT_NOT_CLOSED' in _codes(findings)


def test_metadata_driven_detects_package_ledger_contract_drift(monkeypatch):
    from tools.lib import package_delivery_contract as pdc

    monkeypatch.setattr(
        pdc, 'PACKAGE_LEDGER_REQUIRED_FIELDS',
        tuple(pdc.PACKAGE_LEDGER_REQUIRED_FIELDS) + ('ghost_field',))
    findings = audit.audit_metadata_driven()
    assert 'METADATA_PACKAGE_LEDGER_DRIFT' in _codes(findings)


def test_metadata_driven_detects_missing_component_adapter(monkeypatch):
    from meta.core import customizing_package as cp

    monkeypatch.setattr(
        cp, 'COMPONENT_KINDS',
        tuple(cp.COMPONENT_KINDS) + ('ghost_kind',))
    findings = audit.audit_metadata_driven()
    assert 'METADATA_COMPONENT_ADAPTER_MISSING' in _codes(findings)


def test_metadata_driven_detects_hardcoded_adapter_fields(tmp_path):
    target = (
        tmp_path / 'meta' / 'services' / 'rule_package_delivery_service.py')
    target.parent.mkdir(parents=True)
    target.write_text(
        'class RulePackageDeliveryService:\n'
        '    def _apply_type_dictionary_row(self, tenant_id, entity, row, **kw):\n'
        "        fields = ('code', 'name')\n"
        '        return len(fields)\n',
        encoding='utf-8')
    findings = audit.audit_metadata_driven(project_root=tmp_path)
    assert 'METADATA_ADAPTER_FIELDS_HARDCODED' in _codes(findings)


def test_audit_cli_new_checks_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, '_load_registry', lambda: None)
    monkeypatch.setattr(audit, 'collect_overlaps', lambda: [])
    monkeypatch.setattr(audit, '_decision_table_vectors', lambda: [])
    monkeypatch.setattr(audit, '_capability_matrix_artifact', lambda: [])
    monkeypatch.setattr(audit, '_counts_artifact', lambda: {
        'objects': 0, 'rules': 0,
        'missing_governance_fields': 0, 'unmapped_carriers': [],
    })
    out = tmp_path / 'audit.json'
    code = audit.main([
        '--checks', 'layered_delivery,doc_ssot,metadata_driven',
        '--out', str(out), '--strict',
    ])
    assert code == 0
    payload = json.loads(out.read_text(encoding='utf-8'))
    assert payload['checks'] == [
        'layered_delivery', 'doc_ssot', 'metadata_driven']
    assert payload['summary']['error_count'] == 0
    assert payload['summary']['warning_count'] == 0


def test_layer_acceptance_profiles_cover_all_layers():
    items = layer_acceptance.profiles()
    assert [item['layer'] for item in items] == [
        'L0', 'L1', 'L2', 'L3', 'L4', 'L5']
    l0 = items[0]
    assert any('test.py --file' in cmd for cmd in l0['commands'])
    assert any('rule_model_audit --strict' in cmd for cmd in l0['commands'])
    assert all(item['checklist'] for item in items)


def test_layer_acceptance_cli_json_and_run_guard(capsys):
    assert layer_acceptance.main(['--layer', 'L1', '--json']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]['layer'] == 'L1'
    assert payload[0]['commands']
    assert layer_acceptance.main(['--list', '--json']) == 0
    all_items = json.loads(capsys.readouterr().out)
    assert len(all_items) == 6
    with pytest.raises(SystemExit):
        layer_acceptance.main(['--run'])
