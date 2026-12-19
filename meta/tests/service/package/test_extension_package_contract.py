# -*- coding: utf-8 -*-
"""AI-L6 契约前置：扩展包复合 manifest/升级策略/子包拆分纯契约测试。"""
from __future__ import annotations

import copy

import pytest

from meta.core import customizing_package as cp
from meta.core import extension_package_contract as ep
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


def _component(kind='type_dictionary', name='types'):
    entity_schema = cp.component_spec(kind)['entities']
    schema_name = next(iter(entity_schema))
    return cp.seal_component(
        kind, name, {schema_name: [_row(kind, schema_name)]})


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


def _manifest(**overrides):
    kwargs = {
        'package_code': 'acme.industry.erp',
        'publisher': 'acme',
        'namespace': 'acme.industry',
        'package_type': 'industry',
        'version': '1.0.0',
        'platform_compat': '>=1.0.0 <2.0.0',
        'components': [_component()],
    }
    kwargs.update(overrides)
    return ep.build_extension_manifest(**kwargs)


def test_vocab_is_closed_and_reuses_owner_constants():
    assert ep.EXTENSION_PACKAGE_TYPES == ('industry', 'partner', 'solution')
    assert ep.UPGRADE_MODES == ('update', 'upgrade', 'stage')
    assert ep.DELIVERY_MODES == ('pull', 'push')
    assert ep.ARTIFACT_KINDS == (
        'customizing_baseline', 'code_extension', 'seed_template_ref')
    assert len(set(ep.EXTENSION_ERROR_CODES)) == len(ep.EXTENSION_ERROR_CODES)
    assert ep.DEFAULT_MANAGED_POLICY['access'] == 'editable'
    assert ep.DEFAULT_MANAGED_POLICY['override'] == 'overridable'
    assert ep.DEFAULT_MANAGED_POLICY['upgrade'] == 'upgradable'
    assert ep.default_upgrade_mode({'code_extension': []}) == 'update'
    assert ep.default_upgrade_mode(
        {'code_extension': [_code_extension()]}) == 'stage'
    schema = ep.extension_manifest_json_schema()
    for kind in cp.COMPONENT_KINDS:
        assert 'component_' + kind in schema['$defs']


def test_build_validate_manifest_and_deterministic_hash():
    manifest = _manifest(
        managed_properties=[{'component': 'type_dictionary'}],
    )
    assert manifest['package_type'] == 'industry'
    assert manifest['scope'] == '*'
    assert manifest['push_allowed'] is False
    assert manifest['upgrade_policy'] == {
        'mode': 'update',
        'delivery': 'pull',
        'preserve_tenant_overrides': True,
        'migration_plan': None,
    }
    assert manifest['override_policy'] == {
        'default': 'preserve',
        'revert_requires_approval': True,
        'delete_requires_approval': True,
    }
    assert manifest['managed_properties'][0]['access'] == 'editable'
    assert [item['kind'] for item in manifest['artifacts']] == [
        'customizing_baseline']
    artifact = manifest['artifacts'][0]
    assert artifact['sha256'] == ep.expected_artifact_sha256(
        'customizing_baseline', manifest)
    first = ep.extension_manifest_sha256(manifest)
    second = ep.extension_manifest_sha256(copy.deepcopy(manifest))
    assert len(first) == 64 and first == second
    rebuilt = _manifest(managed_properties=[{'component': 'type_dictionary'}])
    assert ep.extension_manifest_sha256(rebuilt) == first


def test_manifest_rejects_unknown_missing_and_bad_enums():
    base = _manifest()

    missing = copy.deepcopy(base)
    missing.pop('namespace')
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(missing)
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    unknown = copy.deepcopy(base)
    unknown['ghost'] = 1
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(unknown)
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    bad_type = copy.deepcopy(base)
    bad_type['package_type'] = 'internal'
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(bad_type)
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    bad_ns = copy.deepcopy(base)
    bad_ns['namespace'] = 'Acme-Industry'
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(bad_ns)
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    major = copy.deepcopy(base)
    major['package_format_version'] = '2.0'
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(major)
    assert exc_info.value.code == ep.EXTENSION_SCHEMA_MAJOR_UNSUPPORTED

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(base, platform_version='3.0.0')
    assert exc_info.value.code == ep.EXTENSION_PLATFORM_INCOMPATIBLE

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(depends_on=['acme.industry.erp'])
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(depends_on=['other.pkg', 'other.pkg'])
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest({
            **base, 'components': [], 'code_extension': [],
            'master_data_seed_refs': [], 'artifacts': [],
        })
    assert exc_info.value.code == ep.EXTENSION_PACKAGE_INVALID

    bad_component = copy.deepcopy(base)
    bad_component['components'][0]['payload']['type_definition'][0]['name'] = '改'
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(bad_component)
    assert exc_info.value.code == ep.EXTENSION_COMPONENT_INVALID


def test_subpackage_artifacts_fail_closed_on_missing_or_tamper():
    base = _manifest()

    missing = copy.deepcopy(base)
    missing['artifacts'] = []
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(missing)
    assert exc_info.value.code == ep.EXTENSION_ARTIFACT_MISSING

    tamper = copy.deepcopy(base)
    tamper['artifacts'][0]['sha256'] = 'c' * 64
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(tamper)
    assert exc_info.value.code == ep.EXTENSION_ARTIFACT_HASH_MISMATCH

    extra = copy.deepcopy(base)
    extra['artifacts'].append({
        'kind': 'seed_template_ref',
        'name': 'seed_template_ref.json',
        'sha256': 'd' * 64,
    })
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(extra)
    assert exc_info.value.code == ep.EXTENSION_ARTIFACT_INVALID

    duplicated = copy.deepcopy(base)
    duplicated['artifacts'].append(copy.deepcopy(base['artifacts'][0]))
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        ep.validate_extension_manifest(duplicated)
    assert exc_info.value.code == ep.EXTENSION_ARTIFACT_INVALID

    composite = _manifest(
        components=[_component()],
        code_extension=[_code_extension()],
        master_data_seed_refs=[_seed_ref()],
    )
    assert [item['kind'] for item in composite['artifacts']] == [
        'customizing_baseline', 'code_extension', 'seed_template_ref']


def test_seed_refs_reference_only_and_isolated_track():
    manifest = _manifest(master_data_seed_refs=[_seed_ref()])
    assert manifest['master_data_seed_refs'] == [_seed_ref()]
    assert manifest['master_data_seed_refs'][0]['seed_code'] == 'acme.items'
    assert ep.default_upgrade_mode(manifest) == 'update'

    inline = copy.deepcopy(_seed_ref())
    inline['rows'] = [{'code': 'A'}]
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(master_data_seed_refs=[inline])
    assert exc_info.value.code == ep.EXTENSION_SEED_REF_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(master_data_seed_refs=[_seed_ref(), _seed_ref()])
    assert exc_info.value.code == ep.EXTENSION_SEED_REF_INVALID

    plan = ep.plan_extension_package_apply(
        manifest, tenant_id=7)
    assert plan['dry_run'] is True
    assert plan['applied'] is False
    assert plan['write_count'] == 0
    assert plan['seed_track'] == 'independent_l4_seed'
    assert plan['seed_refs'] == [_seed_ref()]
    assert plan['touches_master_data_rows'] is False
    assert plan['config_plan']['write_count'] == 0
    assert len(plan['plan_hash']) == 64


def test_code_extension_requires_controlled_reference_and_stage_default():
    manifest = _manifest(code_extension=[_code_extension()])
    assert manifest['upgrade_policy']['mode'] == 'stage'
    assert manifest['code_extension'][0]['signature'] == ''
    assert 'code_extension' in [
        item['kind'] for item in manifest['artifacts']]

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(
            code_extension=[_code_extension()],
            upgrade_policy={'mode': 'update'},
        )
    assert exc_info.value.code == ep.EXTENSION_UPGRADE_POLICY_INVALID

    scripted = _code_extension(script='print(1)')
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(code_extension=[scripted])
    assert exc_info.value.code == ep.EXTENSION_CODE_EXTENSION_INVALID

    bad_checksum = _code_extension(checksum='xyz')
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(code_extension=[bad_checksum])
    assert exc_info.value.code == ep.EXTENSION_CODE_EXTENSION_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(
            code_extension=[_code_extension()],
            platform_version='3.0.0',
        )
    assert exc_info.value.code == ep.EXTENSION_PLATFORM_INCOMPATIBLE

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(code_extension=[_code_extension(), _code_extension()])
    assert exc_info.value.code == ep.EXTENSION_CODE_EXTENSION_INVALID


def test_upgrade_modes_push_policy_and_migration_plan():
    push_ok = _manifest(
        push_allowed=True,
        upgrade_policy={'delivery': 'push'},
        managed_properties=[{'component': 'type_dictionary', 'push': True}],
    )
    assert push_ok['upgrade_policy']['delivery'] == 'push'
    assert push_ok['upgrade_policy']['mode'] == 'update'

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(
            upgrade_policy={'delivery': 'push'},
            managed_properties=[
                {'component': 'type_dictionary', 'push': True}],
        )
    assert exc_info.value.code == ep.EXTENSION_PUSH_NOT_ALLOWED

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(
            push_allowed=True,
            upgrade_policy={'delivery': 'push'},
        )
    assert exc_info.value.code == ep.EXTENSION_PUSH_NOT_ALLOWED

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(
            code_extension=[_code_extension()],
            push_allowed=True,
            upgrade_policy={'delivery': 'push'},
        )
    assert exc_info.value.code == ep.EXTENSION_PUSH_NOT_ALLOWED

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(upgrade_policy={'mode': 'upgrade'})
    assert exc_info.value.code == ep.EXTENSION_MIGRATION_PLAN_REQUIRED

    upgrade_ok = _manifest(
        upgrade_policy={
            'mode': 'upgrade',
            'migration_plan': {'remove': ['control_parameter']},
        },
    )
    assert upgrade_ok['upgrade_policy']['mode'] == 'upgrade'
    assert upgrade_ok['upgrade_policy']['migration_plan'] == {
        'remove': ['control_parameter']}

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(upgrade_policy={'preserve_tenant_overrides': False})
    assert exc_info.value.code == ep.EXTENSION_UPGRADE_POLICY_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(upgrade_policy={'mode': 'rolling'})
    assert exc_info.value.code == ep.EXTENSION_UPGRADE_POLICY_INVALID


def test_override_policy_defaults_and_approval_required():
    manifest = _manifest(override_policy={'default': 'skip'})
    assert manifest['override_policy']['default'] == 'skip'
    assert manifest['override_policy']['revert_requires_approval'] is True

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(override_policy={'default': 'delete'})
    assert exc_info.value.code == ep.EXTENSION_OVERRIDE_POLICY_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(override_policy={'revert_requires_approval': False})
    assert exc_info.value.code == ep.EXTENSION_OVERRIDE_POLICY_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(override_policy={'delete_requires_approval': False})
    assert exc_info.value.code == ep.EXTENSION_OVERRIDE_POLICY_INVALID


def test_managed_properties_locking_only_structural_security_code():
    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(managed_properties=[
            {'component': 'type_dictionary', 'access': 'readonly'},
        ])
    assert exc_info.value.code == ep.EXTENSION_MANAGED_LOCK_FORBIDDEN

    locked = _manifest(managed_properties=[{
        'component': 'type_dictionary',
        'access': 'readonly',
        'category': 'security',
        'lock_reason': '平台安全基线',
    }])
    assert locked['managed_properties'][0]['category'] == 'security'
    assert locked['managed_properties'][0]['access'] == 'readonly'

    coded = _manifest(
        code_extension=[_code_extension()],
        managed_properties=[{
            'component': 'code_extension:acme_ext.wms_hook',
            'access': 'readonly',
            'lock_reason': '代码扩展不可编辑',
        }],
    )
    policy = coded['managed_properties'][0]
    assert policy['category'] == 'code'
    assert policy['access'] == 'readonly'

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(managed_properties=[{
            'component': 'code_extension:missing',
        }])
    assert exc_info.value.code == ep.EXTENSION_MANAGED_POLICY_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(managed_properties=[
            {'component': 'type_dictionary', 'access': 'open'},
        ])
    assert exc_info.value.code == ep.EXTENSION_MANAGED_POLICY_INVALID

    with pytest.raises(ep.ExtensionPackageError) as exc_info:
        _manifest(
            push_allowed=True,
            upgrade_policy={'delivery': 'push'},
            managed_properties=[{
                'component': 'type_dictionary',
                'category': 'security',
                'access': 'readonly',
                'lock_reason': '锁定',
                'push': True,
            }],
        )
    assert exc_info.value.code == ep.EXTENSION_MANAGED_POLICY_INVALID


def test_plan_apply_is_zero_write_and_delegates_config_plan():
    manifest = _manifest(
        components=[_component(), _component('numbering', 'numbers')],
    )
    assert [comp['kind'] for comp in manifest['components']] == [
        'type_dictionary', 'numbering']
    plan = ep.plan_extension_package_apply(
        manifest,
        tenant_id=7,
        existing_rows=None,
        base_rows=None,
        previous_version='0.9.0',
    )
    assert plan['dry_run'] is True
    assert plan['write_count'] == 0
    assert plan['requires_stage'] is False
    assert plan['delivery'] == 'pull'
    assert plan['config_plan']['dry_run'] is True
    assert plan['config_plan']['tenant_id'] == 7
    assert plan['config_plan']['previous_version'] == '0.9.0'
    assert len(plan['config_plan']['plan_hash']) == 64
    assert ep.plan_extension_package_apply(
        manifest, tenant_id=7, previous_version='0.9.0')['plan_hash'] == (
            plan['plan_hash'])

    code_plan = ep.plan_extension_package_apply(
        _manifest(code_extension=[_code_extension()]),
        tenant_id=7,
    )
    assert code_plan['mode'] == 'stage'
    assert code_plan['requires_stage'] is True
    assert code_plan['config_plan'] is not None


def test_decompose_splits_physical_subpackages():
    manifest = _manifest(
        components=[_component()],
        code_extension=[_code_extension()],
        master_data_seed_refs=[_seed_ref()],
    )
    parts = ep.decompose_extension_package(manifest)
    baseline = parts['customizing_baseline']
    assert baseline['package_code'] == 'acme.industry.erp'
    assert baseline['components'][0]['kind'] == 'type_dictionary'
    assert cp.manifest_sha256(baseline) == canonical_json_sha256(baseline)
    assert parts['code_extension'][0]['extension_id'] == (
        'acme_ext.wms_hook')
    assert parts['master_data_seed_refs'] == [_seed_ref()]
    assert parts['seed_track'] == 'independent_l4_seed'
    assert parts['extension_manifest_sha256'] == (
        ep.extension_manifest_sha256(manifest))


def test_lifecycle_transitions_and_version_monotonic():
    assert ep.validate_lifecycle_transition('draft', 'published') == (
        'published')
    assert ep.validate_lifecycle_transition(
        'published', 'deprecated') == 'deprecated'
    assert ep.validate_lifecycle_transition(
        'deprecated', 'retired') == 'retired'
    for current, target in (
            ('draft', 'retired'), ('published', 'draft'),
            ('deprecated', 'published'), ('retired', 'draft')):
        with pytest.raises(ep.ExtensionPackageError) as exc_info:
            ep.validate_lifecycle_transition(current, target)
        assert exc_info.value.code == (
            ep.EXTENSION_INVALID_LIFECYCLE_TRANSITION)

    assert ep.validate_version_bump(
        'acme.industry.erp', '1.0.0', '1.0.1') == '1.0.1'
    for new_version in ('1.0.0', '0.9.9'):
        with pytest.raises(ep.ExtensionPackageError) as exc_info:
            ep.validate_version_bump(
                'acme.industry.erp', '1.0.0', new_version)
        assert exc_info.value.code == ep.EXTENSION_VERSION_NOT_MONOTONIC


def test_json_schema_derived_from_owner_constants_and_stable():
    schema = ep.extension_manifest_json_schema()
    assert schema['$schema'] == (
        'https://json-schema.org/draft/2020-12/schema')
    assert schema['required'] == list(ep.EXTENSION_REQUIRED_FIELDS)
    props = schema['properties']
    assert props['package_type']['enum'] == list(
        ep.EXTENSION_PACKAGE_TYPES)
    assert props['upgrade_policy']['properties']['mode']['enum'] == list(
        ep.UPGRADE_MODES)
    assert props['override_policy']['properties']['default']['enum'] == (
        list(ep.OVERRIDE_DEFAULTS))
    assert props['artifacts']['items']['$ref'] == '#/$defs/artifact'
    assert schema['$defs']['artifact']['properties']['kind']['enum'] == (
        list(ep.ARTIFACT_KINDS))
    assert len(props['components']['items']['oneOf']) == len(
        cp.COMPONENT_KINDS)
    assert canonical_json_sha256(schema) == canonical_json_sha256(
        ep.extension_manifest_json_schema())
