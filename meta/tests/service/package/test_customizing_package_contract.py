# -*- coding: utf-8 -*-
"""CD-4 契约前置：Customizing Package owner registry/JSON Schema/zip/plan 纯契约测试。"""
from __future__ import annotations

import copy
import io
import json
import zipfile

import pytest

from meta.core import customizing_package as cp
from meta.core import upgrade_preview_contract as preview
from meta.core.layered_delivery_contract import CONFIG_PACKAGE_FORBIDDEN_TABLES
from tools.lib.release_manifest import canonical_json_sha256

pytestmark = pytest.mark.unit


def _row(kind, schema_name, suffix='1', **overrides):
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
    row.update(overrides)
    return row


def _component(kind, rows_by_schema, name=None, depends_on=()):
    return cp.seal_component(
        kind, name or ('comp_' + kind), rows_by_schema,
        depends_on=depends_on)


def _manifest(components, *, version='1.0.0', scope=None):
    return cp.build_package_manifest(
        package_code='acme.customizing',
        publisher='acme',
        version=version,
        scope='*' if scope is None else scope,
        components=components,
    )


def test_component_registry_is_owner_and_policies_closed():
    assert cp.COMPONENT_KINDS == (
        'type_dictionary', 'numbering', 'control_parameter',
        'line_type_assignment', 'doc_conversion', 'attribute_dictionary',
        'rule_model',
    )
    assert set(cp.COMPONENT_APPLY_ORDER) == set(cp.COMPONENT_KINDS)
    registry = cp.component_registry()
    assert tuple(registry) == cp.COMPONENT_KINDS
    for kind, spec in registry.items():
        assert spec['kind'] == kind
        assert spec['apply_policy'] in cp.APPLY_POLICIES
        assert spec['entities']
        assert spec['export_fields']
        assert spec['owner'].startswith('meta.')
        assert spec['validator'].startswith('meta.')
        assert set(spec['depends_on']) <= set(cp.COMPONENT_KINDS)
    for kind in cp.COMPONENT_KINDS:
        spec = registry[kind]
        entity_excluded = {
            field
            for entity in spec['entities'].values()
            for field in entity['excluded_fields']
        }
        assert set(spec['exclude_fields']) == entity_excluded
        assert not (set(spec['exclude_fields']) & set(spec['export_fields']))


def test_export_fields_and_keys_are_derived_from_schema_metadata():
    registry = cp.component_registry()
    forbidden = set(CONFIG_PACKAGE_FORBIDDEN_TABLES)
    for kind, spec in registry.items():
        for schema_name, entity in spec['entities'].items():
            assert entity['export_fields'] == cp.derive_export_fields(schema_name)
            assert entity['key_fields'] == cp.derive_key_fields(schema_name)
            assert entity['required_fields'] == cp.derive_required_fields(schema_name)
            assert not (set(entity['export_fields'])
                        & set(cp.EXPORT_SYSTEM_EXCLUDED_FIELDS))
            assert entity['table'] not in forbidden
            assert entity['key_fields']
    assert 'rule_id' in registry['doc_conversion']['entities'][
        'doc_flow_rule']['export_fields']


def test_generated_json_schema_derived_from_registry_and_stable():
    schema = cp.manifest_json_schema()
    assert schema['$schema'] == 'https://json-schema.org/draft/2020-12/schema'
    assert schema['required'] == list(cp.PACKAGE_MANIFEST_FIELDS)
    defs = schema['$defs']
    assert tuple(defs) == tuple('component_' + kind for kind in cp.COMPONENT_KINDS)
    registry = cp.component_registry()
    for kind in cp.COMPONENT_KINDS:
        payload_props = defs['component_' + kind]['properties']['payload']['properties']
        assert tuple(payload_props) == tuple(registry[kind]['entities'])
        for schema_name, entity in registry[kind]['entities'].items():
            row_schema = payload_props[schema_name]['items']
            assert tuple(row_schema['properties']) == entity['export_fields']
            assert row_schema['required'] == list(entity['required_fields'])
    assert canonical_json_sha256(schema) == canonical_json_sha256(
        cp.manifest_json_schema())


def test_manifest_seal_validate_strict_and_checksum_tamper():
    component = _component(
        'type_dictionary',
        {'type_definition': [_row('type_dictionary', 'type_definition')]},
    )
    manifest = _manifest([component])
    validated = cp.validate_manifest(manifest)
    assert validated['components'][0]['checksum'] == component['checksum']
    assert len(validated['components'][0]['checksum']) == 64

    bad_checksum = copy.deepcopy(manifest)
    bad_checksum['components'][0]['payload']['type_definition'][0]['name'] = '改'
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.validate_manifest(bad_checksum)
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH

    unknown_field = copy.deepcopy(manifest)
    unknown_field['extra'] = 1
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.validate_manifest(unknown_field)
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_INVALID

    unknown_kind = cp.seal_component
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        unknown_kind('ghost_kind', 'x', {'type_definition': []})
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_UNKNOWN

    major = copy.deepcopy(manifest)
    major['package_format_version'] = '2.0'
    major['components'][0]['checksum'] = canonical_json_sha256({
        'kind': major['components'][0]['kind'],
        'name': major['components'][0]['name'],
        'schema_version': major['components'][0]['schema_version'],
        'payload': major['components'][0]['payload'],
        'depends_on': major['components'][0]['depends_on'],
    })
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.validate_manifest(major)
    assert exc_info.value.code == cp.CUSTOMIZING_SCHEMA_MAJOR_UNSUPPORTED

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        _manifest([component], scope='')
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_INVALID


def test_dependency_order_missing_and_cycle_fail_closed():
    type_comp = _component(
        'type_dictionary',
        {'type_definition': [_row('type_dictionary', 'type_definition')]},
        name='types',
    )
    line_comp = _component(
        'line_type_assignment',
        {'line_type_assignment': [
            _row('line_type_assignment', 'line_type_assignment')]},
        name='lines',
    )
    manifest = _manifest([line_comp, type_comp])
    assert [item['kind'] for item in manifest['components']] == [
        'type_dictionary', 'line_type_assignment']

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        _manifest([line_comp])
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_DEP_MISSING

    cycle_type = _component(
        'type_dictionary',
        {'type_definition': [_row('type_dictionary', 'type_definition')]},
        name='types',
        depends_on=('line_type_assignment',),
    )
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        _manifest([cycle_type, line_comp])
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_DEP_CYCLE


def test_seed_isolation_and_payload_validation_fail_closed():
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.validate_manifest({
            'package_format_version': '1.0',
            'package_code': 'acme.seed',
            'publisher': 'acme',
            'version': '1.0.0',
            'scope': '*',
            'components': [{'kind': 'master_data_seed', 'name': 's'}],
        })
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_SEED_FORBIDDEN

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.validate_manifest({
            'package_format_version': '1.0',
            'package_code': 'acme.seed',
            'publisher': 'acme',
            'version': '1.0.0',
            'scope': '*',
            'components': [],
            'master_data_seed_refs': [{'seed_code': 'x'}],
        })
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_SEED_FORBIDDEN

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.seal_component(
            'type_dictionary', 'types',
            {'unknown_table': [{'code': 'A'}]})
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_PAYLOAD_INVALID

    row = _row('type_dictionary', 'type_definition')
    row['ghost_field'] = 'x'
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.seal_component(
            'type_dictionary', 'types',
            {'type_definition': [row]})
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_PAYLOAD_INVALID

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.seal_component('type_dictionary', 'types', {'type_definition': []})
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_PAYLOAD_INVALID


def test_nullable_business_key_dimensions_allowed_for_config_components():
    param_component = cp.seal_component(
        'control_parameter', 'params', {
            'control_parameter_value': [{
                'control_parameter_id': 1,
                'specificity_rank': 10,
                'value': '10',
                'status': 'active',
            }],
        })
    assert param_component['kind'] == 'control_parameter'
    line_component = cp.seal_component(
        'line_type_assignment', 'lines', {
            'line_type_assignment': [{
                'document_type_id': 1,
                'line_type_id': 2,
                'specificity_rank': 10,
                'status': 'active',
            }],
        })
    assert line_component['kind'] == 'line_type_assignment'
    header = _row('type_dictionary', 'type_definition')
    header.pop('code')
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.seal_component(
            'type_dictionary', 'types', {'type_definition': [header]})
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_PAYLOAD_INVALID


def test_zip_roundtrip_canonical_manifest_hash_and_tamper():
    component = _component(
        'type_dictionary',
        {'type_definition': [_row('type_dictionary', 'type_definition')]},
    )
    manifest = _manifest([component])
    first = cp.build_package_zip(manifest)
    second = cp.build_package_zip(manifest)
    assert first == second
    assert len(cp.package_sha256(manifest)) == 64
    assert len(cp.manifest_sha256(manifest)) == 64
    verified = cp.verify_package_zip(first)
    assert verified == cp.validate_manifest(manifest)

    with zipfile.ZipFile(io.BytesIO(first), 'r') as archive:
        manifest_bytes = archive.read(cp.MANIFEST_NAME)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(cp.MANIFEST_NAME, manifest_bytes)
        archive.writestr(cp.MANIFEST_SHA_NAME, '0' * 64 + '  manifest.json\n')
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.verify_package_zip(buffer.getvalue())
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_ZIP_INVALID

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.verify_package_zip(b'not-a-zip')
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_ZIP_INVALID


def test_scope_filter_cross_tenant_isolation():
    component = _component(
        'type_dictionary',
        {'type_definition': [_row('type_dictionary', 'type_definition')]},
    )
    manifest = _manifest([component], scope={'tenants': [1, 2]})
    assert cp.manifest_in_scope(manifest['scope'], 1) is True
    assert cp.manifest_in_scope(manifest['scope'], 3) is False
    assert cp.manifest_in_scope({'tenant_id': 2}, '2') is True
    assert cp.manifest_in_scope(['*'], 9) is True
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.plan_package_import(manifest, tenant_id=3)
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_SCOPE_DENIED


def test_plan_dry_run_zero_write_dispositions_and_revert_approval():
    schema = 'number_sequence'
    kind = 'numbering'
    key_field = cp.component_spec(kind)['entities'][schema]['key_fields'][0]
    incoming_new = _row(kind, schema, suffix='new', **{key_field: 'NEW'})
    base_update = _row(kind, schema, suffix='old', **{key_field: 'UPD'})
    incoming_update = _row(kind, schema, suffix='upd', **{key_field: 'UPD'})
    base_std = _row(kind, schema, suffix='base', **{key_field: 'STD'})
    base_both = _row(kind, schema, suffix='baseb', **{key_field: 'BOTH'})
    incoming_both = _row(kind, schema, suffix='inc', **{key_field: 'BOTH'})
    base_rev = _row(kind, schema, suffix='rev', **{key_field: 'REV'})
    component = _component(kind, {schema: [
        incoming_new, incoming_update, base_std, incoming_both, base_rev]})
    manifest = _manifest([component])

    existing_std = _row(kind, schema, suffix='tenant', **{key_field: 'STD'})
    existing_both = _row(kind, schema, suffix='tenantb', **{key_field: 'BOTH'})
    existing_extra = _row(
        kind, schema, suffix='extra', **{key_field: 'EXTRA'})
    existing_rev = _row(
        kind, schema, suffix='tenantrev', **{key_field: 'REV'})
    base = {kind: {schema: [
        base_update, base_std, base_both, base_rev]}}
    existing = {kind: {schema: [
        existing_std, copy.deepcopy(base_update), existing_both,
        existing_extra, existing_rev]}}
    existing_snapshot = copy.deepcopy(existing)

    plan = cp.plan_package_import(
        manifest, existing, base, tenant_id=1,
        revert_requests=[(kind, schema, ('REV',))],
        approved_reverts=[(kind, schema, ('REV',))])
    assert existing == existing_snapshot
    assert plan['dry_run'] is True
    assert plan['applied'] is False
    assert plan['write_count'] == 0
    assert plan['tenant_id'] == 1
    assert len(plan['plan_hash']) == 64
    assert plan == cp.plan_package_import(
        manifest, existing, base, tenant_id=1,
        revert_requests=[(kind, schema, ('REV',))],
        approved_reverts=[(kind, schema, ('REV',))])
    counts = plan['preview']['summary']['by_disposition']
    assert counts['insert'] == 1
    assert counts['update'] == 1
    assert counts['skip'] == 1
    assert counts['preserve'] == 1
    assert counts['manual_merge'] == 1
    assert counts['revert'] == 1
    assert preview.verify_preview_report(plan['preview']) is True

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.plan_package_import(
            manifest, existing, base, tenant_id=1,
            revert_requests=[(kind, schema, ('REV',))])
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED


def test_n_minus_one_apply_roundtrip_replay_and_rollback():
    schema = 'number_sequence'
    kind = 'numbering'
    key_field = cp.component_spec(kind)['entities'][schema]['key_fields'][0]
    old_row = _row(kind, schema, suffix='v1', **{key_field: 'A'})
    new_row = _row(kind, schema, suffix='v2', **{key_field: 'A'})
    tenant_row = _row(kind, schema, suffix='tenant', **{key_field: 'T'})
    manifest_v1 = _manifest(
        [_component(kind, {schema: [old_row]})], version='1.0.0', scope='*')
    manifest_v2 = _manifest(
        [_component(kind, {schema: [new_row]})], version='1.1.0', scope='*')
    current = {kind: {schema: [copy.deepcopy(old_row), copy.deepcopy(tenant_row)]}}
    snapshot = copy.deepcopy(current)

    applied_v1 = cp.simulate_package_apply_in_memory(
        manifest_v1, current, tenant_id=1)
    assert applied_v1['write_count'] >= 0
    assert applied_v1['snapshot'] == snapshot

    preview_plan = cp.plan_package_import(
        manifest_v1, current, {kind: {schema: [old_row]}}, tenant_id=1,
        previous_version='0.9.0')
    assert preview_plan['preview']['previous_version'] == '0.9.0'

    plan_v2 = cp.plan_package_import(
        manifest_v2, current, {kind: {schema: [old_row]}}, tenant_id=1,
        previous_version='1.0.0')
    dispositions = {
        (tuple(item['key'])): item['predicted_disposition']
        for item in plan_v2['preview']['items']
    }
    assert dispositions[(old_row[key_field],)] == 'update'
    assert dispositions[(tenant_row[key_field],)] == 'preserve'

    applied = cp.simulate_package_apply_in_memory(
        manifest_v2, current, base_rows={kind: {schema: [old_row]}},
        tenant_id=1, previous_version='1.0.0')
    assert applied['applied'] is True
    assert applied['snapshot'] == snapshot
    result_rows = applied['rows'][kind][schema]
    assert any(row.get(key_field) == 'T' for row in result_rows)
    assert any(row == new_row for row in result_rows)

    replay_plan = cp.plan_package_import(
        manifest_v2, applied['rows'], {kind: {schema: [old_row]}},
        tenant_id=1, previous_version='1.0.0')
    replay_counts = replay_plan['preview']['summary']['by_disposition']
    assert replay_counts['insert'] == 0
    assert replay_counts['update'] == 0
    assert replay_counts['preserve'] == 1
    replay = cp.simulate_package_apply_in_memory(
        manifest_v2, applied['rows'],
        base_rows={kind: {schema: [old_row]}}, tenant_id=1)
    assert replay['write_count'] == 0

    reviewed = preview.update_review_status(
        plan_v2['preview'], component=kind, entity=schema,
        key=[old_row[key_field]], status='reviewed')
    assert reviewed['items'][0]['review_status'] == 'reviewed'
    exported = json.loads(preview.preview_report_to_json(reviewed))
    assert exported['report_hash'] == reviewed['report_hash']

    assert applied['snapshot'] == snapshot


def test_seed_component_adapter_delegates_seed_contract_zero_write():
    schema = 'number_sequence'
    kind = 'numbering'
    key_field = cp.component_spec(kind)['entities'][schema]['key_fields'][0]
    incoming_new = _row(kind, schema, suffix='new', **{key_field: 'NEW'})
    incoming_same = _row(kind, schema, suffix='same', **{key_field: 'SAME'})
    incoming_changed = _row(kind, schema, suffix='newc', **{key_field: 'CHG'})
    existing_same = copy.deepcopy(incoming_same)
    existing_changed = _row(kind, schema, suffix='oldc', **{key_field: 'CHG'})
    component = _component(kind, {schema: [
        incoming_new, incoming_same, incoming_changed]})
    manifest = _manifest([component])

    plan = cp.plan_seed_component_import(
        manifest, component_kind=kind, tenant_id=1,
        existing_rows_by_schema={schema: [existing_same, existing_changed]})
    assert plan['dry_run'] is True
    assert plan['applied'] is False
    assert plan['write_count'] == 0
    assert plan['apply_policy'] == 'seed'
    assert len(plan['plan_hash']) == 64
    actions = {
        tuple(item['key']): item['action']
        for item in plan['seed_plans'][schema]['plan']
    }
    assert actions[('NEW',)] == 'insert'
    assert actions[('SAME',)] == 'skip'
    assert actions[('CHG',)] == 'preserve'
    assert plan['summary']['insert'] == 1
    assert plan['summary']['skip'] == 1
    assert plan['summary']['preserve'] == 1
    assert plan['summary']['errors'] == 0
    assert plan == cp.plan_seed_component_import(
        manifest, component_kind=kind, tenant_id=1,
        existing_rows_by_schema={schema: [existing_same, existing_changed]})

    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.plan_seed_component_import(
            manifest, component_kind='doc_conversion', tenant_id=1)
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_UNKNOWN

    type_comp = _component(
        'type_dictionary',
        {'type_definition': [_row('type_dictionary', 'type_definition')]},
        name='types')
    doc_comp = _component(
        'doc_conversion',
        {'doc_flow_rule': [_row('doc_conversion', 'doc_flow_rule')]},
        name='doc_rules')
    full_manifest = _manifest([type_comp, doc_comp])
    with pytest.raises(cp.CustomizingPackageError) as exc_info:
        cp.plan_seed_component_import(
            full_manifest, component_kind='doc_conversion', tenant_id=1)
    assert exc_info.value.code == cp.CUSTOMIZING_COMPONENT_NOT_SEED_POLICY
