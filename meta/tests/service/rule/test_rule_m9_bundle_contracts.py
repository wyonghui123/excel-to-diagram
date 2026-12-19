# -*- coding: utf-8 -*-
"""M9-0 共享契约测试：owner 骨架 + BUNDLE_SPECS + bundle v1/v2 兼容矩阵。"""
import pytest

from meta.core import rule_custom_fields as rcf
from meta.core import rule_customization as rc
from meta.core import rule_model_bundle as rmb
from meta.core import rule_package as rp
from meta.core.rule_targets import RULE_TARGETS

pytestmark = pytest.mark.unit


# ── rule_customization owner ────────────────────────────────────────────

def test_customization_axis_owner_derived_views_and_uniqueness():
    assert rc.CUSTOMIZATION_AXES == tuple(spec.axis for spec in rc.AXIS_SPECS)
    assert rc.SPECIFICITY_ORDER == ('org_id', 'document_type', 'role_code')
    assert len(set(rc.CUSTOMIZATION_AXES)) == len(rc.CUSTOMIZATION_AXES)
    assert rc.scope_column_for('org_id') == 'scope_org_id'
    assert rc.axis_for_scope_column('scope_role_code') == 'role_code'
    assert rc.axis_for_scope_column('code') is None
    facts = {item['field_id']: item for item in rc.context_fact_specs()}
    assert set(facts) == {
        'context.org_id', 'context.document_type', 'context.role_code',
        'context.effective_at'}
    assert facts['context.effective_at']['data_type'] == 'datetime'
    assert facts['context.effective_at']['axis'] is None
    assert rc.VARIANT_TARGET_TYPES == ('decision_table', 'decision_definition')
    assert rc.RULE_CUSTOMIZATION_ERROR_CODES


def test_matches_scope_and_specificity_key():
    ctx = rc.CustomizationContext.from_context(
        {'org_id': 10, 'document_type': 'sales_order', 'role_code': 'buyer'})
    assert ctx.org_id == '10' and ctx.document_type == 'sales_order'
    assert rc.matches_scope({'scope_org_id': None}, ctx) is True
    assert rc.matches_scope({'scope_org_id': '10'}, ctx) is True
    assert rc.matches_scope({'scope_org_id': '20'}, ctx) is False
    assert rc.matches_scope(
        {'scope_org_id': '10', 'scope_role_code': 'buyer'}, ctx) is True
    assert rc.matches_scope(
        {'scope_org_id': '10', 'scope_role_code': 'admin'}, ctx) is False

    # 特异性：org > document_type > role_code
    assert rc.specificity_key({
        'scope_org_id': '10', 'scope_document_type': 'so',
        'scope_role_code': 'buyer'}) == (1, 1, 1)
    assert rc.specificity_key({'scope_org_id': '10'}) == (1, 0, 0)
    assert rc.specificity_key({}) == (0, 0, 0)
    assert rc.specificity_key({'scope_document_type': 'so'}) > \
        rc.specificity_key({'scope_role_code': 'buyer'})


def test_customization_context_rejects_invalid_types_with_owner_code():
    with pytest.raises(ValueError) as error:
        rc.CustomizationContext.from_context({'org_id': {'bad': 1}})
    assert rc.RULE_CUSTOMIZATION_CONTEXT_INVALID in str(error.value)
    with pytest.raises(ValueError) as error:
        rc.CustomizationContext.from_context({'effective_at': 'not-a-date'})
    assert rc.RULE_CUSTOMIZATION_CONTEXT_INVALID in str(error.value)


# ── rule_custom_fields / rule_package owner ────────────────────────────

def test_custom_field_owner_contract():
    assert rcf.CUSTOM_FIELD_STATUSES == ('draft', 'active', 'inactive')
    assert set(rcf.BUNDLE_REQUIRED_FIELDS) <= set(rcf.CUSTOM_FIELD_FIELDS)
    assert rcf.is_valid_field_id('cf_cost_center')
    assert not rcf.is_valid_field_id('context.org_id')
    assert not rcf.is_valid_field_id('decisions.x')
    assert not rcf.is_valid_field_id('cost_center')
    assert not rcf.is_valid_field_id('cf_' + 'a' * 70)


def test_rule_package_owner_contract():
    assert rp.PACKAGE_LAYERS == ('base', 'partner', 'tenant')
    assert rp.PACKAGE_STATUSES == (
        'staged', 'installed', 'disabled', 'rolled_back')
    assert rp.is_valid_package_code('partner.crm_sales.1')
    assert not rp.is_valid_package_code('Bad Code!')
    assert rp.parse_version('1.2.3') == (1, 2, 3)
    assert rp.parse_version_constraint('1.2.3') == ('==', (1, 2, 3))
    assert rp.parse_version_constraint('>=1.2.3') == ('>=', (1, 2, 3))
    assert rp.version_satisfies('1.2.3', '1.2.3') is True
    assert rp.version_satisfies('1.2.4', '>=1.2.3') is True
    assert rp.version_satisfies('1.2.2', '>=1.2.3') is False
    with pytest.raises(ValueError):
        rp.parse_version_constraint('~1.2.3')
    assert set(rp.PACKAGE_REQUIRES_FIELDS) <= (
        set(rp.PACKAGE_MANIFEST_FIELDS) | {'version_constraint'})


# ── BUNDLE_SPECS / v1-v2 兼容矩阵 ──────────────────────────────────────

def test_bundle_specs_top_fields_and_owner_derivation():
    assert rmb.BUNDLE_SPECS[1]['top_fields'] == (
        'bundle_version', 'kind', 'tables', 'definitions')
    assert rmb.BUNDLE_SPECS[2]['top_fields'] == (
        'bundle_version', 'kind', 'tables', 'definitions',
        'variants', 'required_custom_fields', 'package')
    sections = {spec.field: spec for spec in rmb.BUNDLE_SPECS[2]['sections']}
    assert sections['required_custom_fields'].item_fields == \
        tuple(rcf.BUNDLE_REQUIRED_FIELDS)
    assert sections['package'].item_fields == tuple(rp.PACKAGE_MANIFEST_FIELDS)
    assert sections['variants'].source == 'RULE_TARGETS:decision_variant'
    assert set(rmb.RULE_MODEL_BUNDLE_ERROR_CODES) == {
        rmb.RULE_MODEL_BUNDLE_INVALID,
        rmb.RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION,
        rmb.RULE_MODEL_BUNDLE_KEY_INVALID,
    }


def test_v1_rejects_v2_fields_and_unsupported_version():
    base = {
        'bundle_version': 1, 'kind': rmb.BUNDLE_KIND,
        'tables': [], 'definitions': []}
    assert rmb.validate_bundle(base)['errors'] == []
    report = rmb.validate_bundle(dict(base, variants=[]))
    assert any(rmb.RULE_MODEL_BUNDLE_INVALID in item
               for item in report['errors'])
    report = rmb.validate_bundle(dict(base, bundle_version=3))
    assert any(rmb.RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION in item
               for item in report['errors'])


def test_v2_empty_bundle_validates_and_package_import_is_fail_closed():
    bundle = {
        'bundle_version': 2, 'kind': rmb.BUNDLE_KIND,
        'tables': [], 'definitions': [],
        'variants': [], 'required_custom_fields': []}
    report = rmb.validate_bundle(bundle)
    assert report['errors'] == []

    class _StubService:
        ds = None

    # M9b-2：required_custom_fields 必须由规则实际引用派生，禁止人工声明漂移
    non_empty = dict(bundle, required_custom_fields=[{
        'object_id': 'demo', 'field_id': 'cf_cost', 'data_type': 'string'}])
    non_empty_report = rmb.validate_bundle(non_empty)
    assert any('required_custom_fields 与规则实际引用不一致' in item
               for item in non_empty_report['errors'])
    result = rmb.import_bundle(_StubService(), non_empty)
    assert result['status'] == 'invalid'
    assert any(rmb.RULE_MODEL_BUNDLE_INVALID in item
               for item in result['errors'])

    # M9c 仍 Deferred：package 非空导入继续 fail-closed
    packaged = dict(bundle, package={
        'publisher': 'partner', 'package_id': 'crm_pack',
        'version': '1.0.0', 'layer': 'partner',
        'display_name': 'CRM Pack', 'description': '', 'requires': []})
    package_result = rmb.import_bundle(_StubService(), packaged)
    assert package_result['status'] == 'invalid'
    assert any('package 导入尚未启用' in item
               for item in package_result['errors'])


def test_v2_custom_fields_and_package_validation():
    bundle = {
        'bundle_version': 2, 'kind': rmb.BUNDLE_KIND,
        'tables': [], 'definitions': [],
        'required_custom_fields': [],
        'package': {
            'publisher': 'partner', 'package_id': 'crm_pack',
            'version': '1.0.0', 'layer': 'partner',
            'display_name': 'CRM Pack', 'description': '',
            'requires': [{
                'publisher': 'platform', 'package_id': 'base_pack',
                'version_constraint': '>=1.0.0'}]},
    }
    assert rmb.validate_bundle(bundle)['errors'] == []

    bad = {
        'bundle_version': 2, 'kind': rmb.BUNDLE_KIND,
        'tables': [], 'definitions': [],
        'required_custom_fields': [
            {'object_id': 'demo', 'field_id': 'cf_cost',
             'data_type': 'number', 'extra': 1},
            {'object_id': 'demo', 'field_id': ''}],
        'package': {
            'publisher': 'partner', 'package_id': 'crm_pack',
            'version': '1.0', 'layer': 'unknown', 'extra': True,
            'requires': [{'publisher': 'platform', 'package_id': 'base',
                          'version_constraint': '~1.0.0', 'extra': 1}]},
    }
    joined = '\n'.join(rmb.validate_bundle(bad)['errors'])
    assert 'required_custom_fields[0] 含未知字段' in joined
    assert 'required_custom_fields[1] 缺少字段' in joined
    assert 'package 含未知字段' in joined
    assert 'package.layer 非法' in joined
    assert '非法版本号' in joined
    assert '非法版本约束' in joined
    assert 'package.requires[0] 含未知字段' in joined


def test_v2_variants_fields_derive_from_decision_variant_target(monkeypatch):
    # M9a-2：decision_variant target 已注册，bundle 字段实时派生自 RULE_TARGETS
    assert rmb.bundle_section_item_fields('variants') == (
        tuple(RULE_TARGETS['decision_variant']['key_fields'])
        + tuple(RULE_TARGETS['decision_variant']['value_fields']))
    bundle = {
        'bundle_version': 2, 'kind': rmb.BUNDLE_KIND,
        'tables': [], 'definitions': [],
        'variants': [{'code': 'v1', 'target_type': 'decision_table'}],
    }
    report = rmb.validate_bundle(bundle)
    assert report['errors']
    monkeypatch.delitem(RULE_TARGETS, 'decision_variant')
    missing = rmb.validate_bundle(bundle)
    assert any('decision_variant' in item for item in missing['errors'])

    monkeypatch.setitem(RULE_TARGETS, 'decision_variant', {
        'key_fields': ('code',),
        'value_fields': ('name', 'target_type', 'base_key', 'variant_key'),
    })
    assert rmb.bundle_section_item_fields('variants') == (
        'code', 'name', 'target_type', 'base_key', 'variant_key')
    bad = rmb.validate_bundle({
        'bundle_version': 2, 'kind': rmb.BUNDLE_KIND,
        'tables': [], 'definitions': [],
        'variants': [{'code': 'Bad Code', 'no_such': 1}],
    })
    joined = '\n'.join(bad['errors'])
    assert '含未知字段' in joined
    assert rmb.RULE_MODEL_BUNDLE_KEY_INVALID in joined
