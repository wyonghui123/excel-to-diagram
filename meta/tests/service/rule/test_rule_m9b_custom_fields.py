# -*- coding: utf-8 -*-
"""M9b 自定义字段元数据 / 事实目录 / 引用保护 / bundle v2 契约单测。"""
from __future__ import annotations

import json

import pytest

from meta.core import rule_custom_fields as rcf
from meta.core import rule_fact_catalog as rfc
from meta.core import rule_model_bundle as rmb
from meta.core.decision_table_compiler import validate_table
from meta.core.rule_predicate import FACT_UNKNOWN as RULE_FACT_UNKNOWN
from meta.core.schema_metadata import schema_enum_values, schema_field_map
from meta.services.rule_custom_field_service import (
    RuleCustomFieldError,
    RuleCustomFieldService,
)
from meta.services.rule_fact_catalog_service import RuleFactCatalogService
from meta.tests.factories.rule_custom_field_factory import (
    init_rule_custom_field_db,
    insert_decision_table,
    make_sqlite_data_source,
)


def _seed_db(tmp_path):
    db_path = tmp_path / 'm9b.db'
    conn = init_rule_custom_field_db(db_path)
    ds = make_sqlite_data_source(db_path)
    return db_path, conn, ds


def test_m9b_schema_and_owner_contract():
    field_map = schema_field_map('rule_custom_field')
    db_columns = {
        str(item.get('db_column') or fid) for fid, item in field_map.items()}
    assert set(rcf.CUSTOM_FIELD_FIELDS) <= db_columns
    assert 'is_nullable' in field_map
    assert schema_enum_values('rule_custom_field', 'status') == ()
    assert schema_enum_values('rule_custom_field', 'data_type') == ()
    assert 'custom_field' in rfc.FACT_SOURCE_IDS
    assert set(rfc.EXTENSIBLE_FACT_SOURCES) == {'extension_provider'}
    assert set(rcf.supported_data_types()) >= {'string', 'number', 'boolean'}


def test_fact_catalog_custom_fields_and_provider():
    facts = rfc.object_facts(
        'sales_order',
        custom_fields=[
            {'object_id': 'sales_order', 'field_id': 'cf_cost',
             'label': '成本', 'data_type': 'number', 'status': 'active'},
            {'object_id': 'sales_order', 'field_id': 'cf_draft',
             'label': '草稿', 'data_type': 'string', 'status': 'draft'},
        ])
    by_id = {item['field_id']: item for item in facts['facts']}
    assert by_id['cf_cost']['source'] == 'custom_field'
    assert by_id['cf_cost']['data_type'] == 'number'
    assert 'ge' in by_id['cf_cost']['allowed_operators']
    assert 'cf_draft' not in by_id

    with pytest.raises(ValueError, match=rcf.RULE_CUSTOM_FIELD_TYPE_INVALID):
        rfc.object_facts('sales_order', custom_fields=[{
            'object_id': 'sales_order', 'field_id': 'cf_bad',
            'data_type': 'money', 'status': 'active'}])

    try:
        rfc.register_fact_provider(
            'extension_provider',
            lambda object_id: [{'field_id': 'ext_score', 'data_type': 'number',
                                'label': '扩展分'}])
        facts = rfc.object_facts('sales_order')
        by_id = {item['field_id']: item for item in facts['facts']}
        assert by_id['ext_score']['source'] == 'extension_provider'
        with pytest.raises(ValueError):
            rfc.register_fact_provider('custom_field', lambda object_id: [])
    finally:
        rfc.clear_fact_providers()


def test_custom_field_lifecycle_and_aliases(tmp_path):
    _, conn, ds = _seed_db(tmp_path)
    try:
        svc = RuleCustomFieldService(ds)
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.create_field({
                'object_id': 'sales_order', 'field_id': 'cost',
                'label': '成本', 'data_type': 'number'})
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_ID_INVALID

        with pytest.raises(RuleCustomFieldError) as exc:
            svc.create_field({
                'object_id': 'sales_order', 'field_id': 'cf_bad_type',
                'label': '坏类型', 'data_type': 'money'})
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_TYPE_INVALID

        created = svc.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_cost',
            'label': '成本', 'data_type': 'number'})
        assert created['status'] == 'draft'
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.create_field({
                'object_id': 'sales_order', 'field_id': 'cf_cost',
                'label': '重复', 'data_type': 'number'})
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_ID_REUSED

        svc.set_status('sales_order', 'cf_cost', 'active')
        # update 不传 status 时不回退状态
        updated = svc.update_field(
            'sales_order', 'cf_cost', {'label': '成本金额'})
        assert updated['status'] == 'active'
        assert updated['label'] == '成本金额'
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.update_field(
                'sales_order', 'cf_cost', {'data_type': 'string'})
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN

        renamed = svc.rename_field(
            'sales_order', 'cf_cost', 'cf_cost_amount')
        assert renamed['field_id'] == 'cf_cost_amount'
        assert 'cf_cost' in renamed['previous_ids']
        resolved = svc.resolve_field('sales_order', 'cf_cost')
        assert resolved['field_id'] == 'cf_cost_amount'
        assert resolved.get('matched_alias') == 'cf_cost'

        with pytest.raises(RuleCustomFieldError) as exc:
            svc.create_field({
                'object_id': 'sales_order', 'field_id': 'cf_cost',
                'label': '复用旧 id', 'data_type': 'number'})
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_ID_REUSED
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.create_field({
                'object_id': 'sales_order', 'field_id': 'cf_other',
                'label': '冲突别名', 'data_type': 'number',
                'previous_ids': ['cf_cost_amount']})
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_ALIAS_REUSED
    finally:
        conn.close()


def test_reference_scan_and_in_use_guard(tmp_path):
    _, conn, ds = _seed_db(tmp_path)
    try:
        svc = RuleCustomFieldService(ds)
        svc.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_cost',
            'label': '成本', 'data_type': 'number', 'status': 'active'})
        insert_decision_table(
            conn, table_id=1, code='m9b_cost_check',
            entries=[{
                'condition': {'field': 'cf_cost', 'op': 'ge', 'value': 10},
                'output': {'severity': 'error', 'message': 'too high',
                           'disposition': 'block', 'code': 'COST_HIGH'},
            }])
        refs = svc.scan_references('sales_order', 'cf_cost')
        assert [item['code'] for item in refs] == ['m9b_cost_check']
        assert 'cf_cost' in refs[0]['fields']

        svc.set_status('sales_order', 'cf_cost', 'inactive')
        # 停用仅退出新规则选择，历史读取仍可按 field_id 解析
        historical = svc.resolve_field('sales_order', 'cf_cost')
        assert historical['status'] == 'inactive'
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.delete_field('sales_order', 'cf_cost')
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_IN_USE
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.validate_rule_references('sales_order', ['cf_cost'])
        assert exc.value.code == rcf.RULE_CUSTOM_FIELD_INCOMPATIBLE
        with pytest.raises(RuleCustomFieldError) as exc:
            svc.validate_rule_references('sales_order', ['cf_missing'])
        assert exc.value.code == RULE_FACT_UNKNOWN

        svc2 = RuleCustomFieldService(ds)
        svc2.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_unused',
            'label': '未引用', 'data_type': 'string', 'status': 'inactive'})
        assert svc2.delete_field('sales_order', 'cf_unused') is True
    finally:
        conn.close()


def test_custom_field_write_invalidates_rule_caches(tmp_path, monkeypatch):
    _, conn, ds = _seed_db(tmp_path)
    calls = []
    try:
        from meta.core import decision_table_compiler
        monkeypatch.setattr(
            decision_table_compiler, 'invalidate_decision_table_cache',
            lambda *args, **kwargs: calls.append('table'))
        svc = RuleCustomFieldService(ds)
        svc.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_cache_check',
            'label': '缓存', 'data_type': 'string', 'status': 'active'})
        assert 'table' in calls
    finally:
        conn.close()


def test_fact_catalog_service_reads_active_db_fields(tmp_path):
    _, conn, ds = _seed_db(tmp_path)
    try:
        svc = RuleCustomFieldService(ds)
        svc.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_cost',
            'label': '成本', 'data_type': 'number', 'status': 'active'})
        svc.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_draft',
            'label': '草稿', 'data_type': 'string', 'status': 'draft'})
        catalog = RuleFactCatalogService(ds, include_decisions=False)
        facts = catalog.get_object_facts('sales_order')
        by_id = {item['field_id']: item for item in facts['facts']}
        assert by_id['cf_cost']['source'] == 'custom_field'
        assert by_id['cf_cost']['label'] == '成本'
        assert 'cf_draft' not in by_id
    finally:
        conn.close()


def test_compiler_accepts_custom_fields_only_when_registered():
    table = {
        'code': 'm9b_table', 'name': '成本校验', 'object_id': 'sales_order',
        'decision_type': 'validation', 'hit_policy': 'first',
        'status': 'draft', 'version': 'v1',
    }
    entry = {
        'seq': 1,
        'condition_json': json.dumps(
            {'field': 'cf_cost', 'op': 'ge', 'value': 10}),
        'output_json': json.dumps({
            'severity': 'error', 'message': 'too high',
            'disposition': 'block', 'code': 'COST_HIGH'}),
    }
    active = [{'object_id': 'sales_order', 'field_id': 'cf_cost',
               'label': '成本', 'data_type': 'number', 'status': 'active'}]
    ok = validate_table(table, [entry], custom_fields=active)
    assert ok['errors'] == []
    missing = validate_table(table, [entry])
    assert any('RULE_FACT_UNKNOWN' in item for item in missing['errors'])


def _bundle_with_custom_field():
    table = {
        'code': 'm9b_bundle_table', 'name': '成本校验',
        'object_id': 'sales_order', 'decision_type': 'validation',
        'hit_policy': 'first', 'version': 'v1',
        'entries': [{
            'seq': 1,
            'condition': {'field': 'cf_cost', 'op': 'ge', 'value': 10},
            'output': {'severity': 'error', 'message': 'too high',
                       'disposition': 'block', 'code': 'COST_HIGH'},
            'is_enabled': True,
        }],
    }
    return {
        'bundle_version': 2, 'kind': rmb.BUNDLE_KIND,
        'tables': [table], 'definitions': [], 'variants': [],
        'required_custom_fields': [{
            'object_id': 'sales_order', 'field_id': 'cf_cost',
            'data_type': 'number'}],
    }


def test_bundle_v2_derives_validates_and_rejects_drift(tmp_path):
    _, conn, ds = _seed_db(tmp_path)
    try:
        svc = RuleCustomFieldService(ds)
        svc.create_field({
            'object_id': 'sales_order', 'field_id': 'cf_cost',
            'label': '成本', 'data_type': 'number', 'status': 'active'})
        bundle = _bundle_with_custom_field()
        derived = rmb._derive_required_custom_fields(bundle, ds)
        assert derived == [{
            'object_id': 'sales_order', 'field_id': 'cf_cost',
            'data_type': 'number'}]
        report = rmb.validate_bundle(bundle, data_source=ds)
        assert report['errors'] == []

        wrong_type = _bundle_with_custom_field()
        wrong_type['required_custom_fields'][0]['data_type'] = 'string'
        report = rmb.validate_bundle(wrong_type, data_source=ds)
        assert any(rcf.RULE_CUSTOM_FIELD_INCOMPATIBLE in item
                   for item in report['errors'])

        missing = _bundle_with_custom_field()
        missing['tables'][0]['entries'][0]['condition']['field'] = 'cf_missing'
        missing['required_custom_fields'][0]['field_id'] = 'cf_missing'
        report = rmb.validate_bundle(missing, data_source=ds)
        assert any(rcf.RULE_CUSTOM_FIELD_MISSING in item
                   for item in report['errors'])

        drift = _bundle_with_custom_field()
        drift['required_custom_fields'] = []
        report = rmb.validate_bundle(drift, data_source=ds)
        assert any('required_custom_fields 与规则实际引用不一致' in item
                   for item in report['errors'])

        inactive = RuleCustomFieldService(ds)
        inactive.set_status('sales_order', 'cf_cost', 'inactive')
        report = rmb.validate_bundle(bundle, data_source=ds)
        assert any(rcf.RULE_CUSTOM_FIELD_INCOMPATIBLE in item
                   for item in report['errors'])
    finally:
        conn.close()

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
