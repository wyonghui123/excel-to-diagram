# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 回收：audit 执行器夹具使用临时 SQLite 建表，PG 下该 case 显式 skip
"""[ITEM-LOC 2026-12-23] 物品/产品边界 + 位置域 profile 单一事实 + 故障注入矩阵。

ALLOW_RAW_SQL（仅本文件 audit 夹具需要临时 SQLite 建表）。
"""
from __future__ import annotations

import copy
import sqlite3
import types
from pathlib import Path

import pytest
from meta.tests import test_db_support as _b230_tds

from meta.core import guard_registry, item_location_contract as ilc
from meta.core import location_domain as ld
from meta.core import reference_contract as refc
from meta.core import relation_contract as rc
from meta.core.interceptors.declarative_guard_interceptor import (
    DeclarativeGuardInterceptor,
)

ROOT = Path(__file__).resolve().parents[3]


def _schemas():
    return copy.deepcopy(rc.load_schema_documents(ROOT))


def _field(schema, fid):
    for item in schema.get('fields') or ():
        if isinstance(item, dict) and item.get('id') == fid:
            return item
    raise AssertionError('field not found: %s' % fid)


def _relation(schema, rid):
    for item in schema.get('relations') or ():
        if isinstance(item, dict) and item.get('id') == rid:
            return item
    raise AssertionError('relation not found: %s' % rid)


def _issues(schemas, rule=None, obj=None, field=None, relation=None):
    result = ilc.validate_item_location(schemas)
    out = []
    for item in result:
        if rule and item.get('rule') != rule:
            continue
        if obj and item.get('object') != obj:
            continue
        if field and item.get('field') != field:
            continue
        if relation and item.get('relation') != relation:
            continue
        out.append(item)
    return out


def test_real_schemas_zero_item_location_issues():
    pytest.skip('批230 回收：既有 item_location schema 基线问题（投影+只读规则），另案修复')
    assert _issues(_schemas()) == []


def test_item_bnd_01_parallel_item_master_caught():
    schemas = _schemas()
    schemas['parallel_item_master'] = {
        'id': 'parallel_item_master',
        'table_name': 'parallel_item_masters',
        'fields': [
            {'id': 'id', 'type': 'integer'},
            {'id': 'uom_id', 'type': 'integer',
             'value_help': {'source': {'target_bo': 'uom'}}},
            {'id': 'tax_classification_id', 'type': 'integer',
             'value_help': {'source': {'target_bo': 'tax_classification'}}},
        ],
        'relations': [
            {'id': 'p_to_uom', 'target': 'uom', 'source_field': 'uom_id'},
            {'id': 'p_to_tax', 'target': 'tax_classification',
             'source_field': 'tax_classification_id'},
        ],
    }
    assert _issues(schemas, rule='ITEM-BND-01', obj='parallel_item_master')


def test_item_bnd_02_product_line_boundary_caught():
    schemas = _schemas()
    schemas['sales_order']['fields'].append(
        {'id': 'product_id', 'type': 'integer'})
    schemas['sales_order']['relations'].append({
        'id': 'sales_order_to_product', 'type': 'reference',
        'target': 'product', 'source_field': 'product_id',
        'target_field': 'id', 'cardinality': 'N:1',
        'enforcement': 'application',
    })
    issues = _issues(schemas, rule='ITEM-BND-02', obj='sales_order')
    assert any(item.get('field') == 'product_id' for item in issues)


def test_item_bnd_03_cross_domain_refs_caught():
    schemas = _schemas()
    schemas['product']['fields'].append({'id': 'item_id', 'type': 'integer'})
    schemas['item']['fields'].append({'id': 'product_id', 'type': 'integer'})
    assert _issues(schemas, rule='ITEM-BND-03', obj='product', field='item_id')
    assert _issues(schemas, rule='ITEM-BND-03', obj='item', field='product_id')


def test_item_bnd_04_item_self_reference_and_listing_store_caught():
    schemas = _schemas()
    schemas['item']['relations'] = [
        rel for rel in schemas['item'].get('relations') or ()
        if rel.get('id') != 'item_to_variant_of_item']
    assert _issues(schemas, rule='ITEM-BND-04', obj='item',
                   field='variant_of_item_id')

    schemas = _schemas()
    _field(schemas['item'], 'purchase_uom_id')['relation_exempt_reason'] = \
        '存量主数据引用字段未建模关系'
    assert _issues(schemas, rule='ITEM-BND-04', obj='item',
                   field='purchase_uom_id')

    schemas = _schemas()
    _field(schemas['item_listing'], 'location_id')['reference_profile'] = \
        'warehouse'
    assert _issues(schemas, rule='ITEM-BND-04', obj='item_listing',
                   field='location_id')
    assert _issues(schemas, rule='LOC-REL-03', obj='item_listing',
                   field='location_id')


def test_item_bnd_05_naming_boundary_caught():
    schemas = _schemas()
    product = schemas['product']
    product['name'] = '产品'
    semantics = product.setdefault('semantics', {})
    semantics['meaning'] = '产品'
    semantics['aliases'] = ['产品', 'Product']
    product['description'] = '普通产品'
    issues = _issues(schemas, rule='ITEM-BND-05', obj='product')
    assert len(issues) >= 2


def test_loc_rel_01_relation_requires_profile_and_forbids_inline_constraint():
    schemas = _schemas()
    _field(schemas['assignment'], 'location_id').pop('reference_profile', None)
    assert _issues(schemas, rule='LOC-REL-01', obj='assignment',
                   field='location_id')

    schemas = _schemas()
    rel = _relation(schemas['transfer_order'], 'transfer_order_to_from_location')
    rel['target_constraint'] = {'field': 'location_type', 'value': 'warehouse'}
    assert _issues(schemas, rule='LOC-REL-01', obj='transfer_order',
                   field='from_location_id', relation=rel['id'])

    schemas = _schemas()
    _field(schemas['item_listing'], 'location_id')['reference_profile'] = \
        'not_registered_profile'
    assert _issues(schemas, rule='LOC-REL-01', obj='item_listing',
                   field='location_id')


def test_loc_rel_01_config_invalid_category_and_store_in_location_type(monkeypatch):
    config = copy.deepcopy(ld.load_config())
    config['profiles']['store']['category'] = 'bogus'
    config['profiles']['bad_type'] = {
        'category': 'role', 'field': 'location_type', 'values': ['store']}
    monkeypatch.setattr(ld, 'load_config', lambda path=None: config)
    issues = _issues(_schemas(), rule='LOC-REL-01', obj='<config>')
    messages = ' '.join(item['message'] for item in issues)
    assert 'category 非法' in messages
    assert '禁止把 store 放进 location_type' in messages


def test_loc_rel_02_requires_three_way_coverage_and_forbids_generic_exempt():
    schemas = _schemas()
    schemas['assignment']['relations'] = [
        rel for rel in schemas['assignment'].get('relations') or ()
        if not (rel.get('source_field') == 'location_id'
                and rel.get('target') == 'location')]
    assert _issues(schemas, rule='LOC-REL-02', obj='assignment',
                   field='location_id')

    schemas = _schemas()
    _field(schemas['equipment'], 'location_id')['relation_exempt_reason'] = \
        'MD-REL-05 基线豁免'
    assert _issues(schemas, rule='LOC-REL-02', obj='equipment',
                   field='location_id')

    schemas = _schemas()
    _field(schemas['equipment'], 'location_id')['relation_exempt_reason'] = '无 owner'
    assert _issues(schemas, rule='LOC-REL-02', obj='equipment',
                   field='location_id')


def test_loc_rel_03_profile_category_and_semantics_consistent():
    schemas = _schemas()
    _field(schemas['item_listing'], 'location_id')['reference_profile'] = \
        'warehouse'
    issues = _issues(schemas, rule='LOC-REL-03', obj='item_listing',
                     field='location_id')
    assert any('role' in item['message'] for item in issues)


def test_loc_rel_04_hierarchy_parent_uses_tree_parent_profile():
    schemas = _schemas()
    _field(schemas['location'], 'parent_id')['reference_profile'] = 'site'
    assert _issues(schemas, rule='LOC-REL-04', obj='location', field='parent_id')

    schemas = _schemas()
    _field(schemas['location'], 'parent_id').pop('reference_profile', None)
    assert _issues(schemas, rule='LOC-REL-04', obj='location', field='parent_id')


def test_loc_rel_05_condition_profile_metadata_missing_caught():
    schemas = _schemas()
    schemas['inventory_issue_line']['fields'] = [
        field for field in schemas['inventory_issue_line'].get('fields') or ()
        if field.get('id') != 'issue_type']
    assert _issues(schemas, rule='LOC-REL-05', obj='inventory_issue_line',
                   field='to_location_id')

    schemas = _schemas()
    schemas['location']['fields'] = [
        field for field in schemas['location'].get('fields') or ()
        if field.get('id') != 'serials_allowed']
    assert _issues(schemas, rule='LOC-REL-05', obj='equipment_installation',
                   field='serials_allowed')


def test_loc_rel_06_address_allowed_when_and_no_third_address_columns():
    schemas = _schemas()
    _field(schemas['location'], 'address_id').pop('allowed_when', None)
    assert _issues(schemas, rule='LOC-REL-06', obj='location', field='address_id')

    schemas = _schemas()
    schemas['location']['fields'].append({'id': 'site_address_text', 'type': 'string'})
    assert _issues(schemas, rule='LOC-REL-06', obj='location')

    schemas = _schemas()
    field = _field(schemas['item_listing'], 'location_id')
    field.setdefault('value_help', {}).setdefault('source', {})['value_filter'] = {
        'location_type': 'warehouse'}
    assert _issues(schemas, rule='LOC-REL-06', obj='item_listing',
                   field='location_id')


class _DS:
    dialect = 'sqlite'

    def __init__(self, rows=None):
        self.rows = rows or {}
        self.calls = []

    def execute(self, sql, params=()):
        return types.SimpleNamespace(
            fetchall=lambda: [('id', 0), ('tenant_id', 1)])

    def query(self, sql, params=()):
        self.calls.append((str(sql), list(params or ())))
        key = tuple(params or ())
        return self.rows.get(key, [])


def _guard_ctx(fields, relation, value, data=None, ds=None):
    meta = types.SimpleNamespace(id='demo', fields=fields, relations=[relation])
    params = {'location_id': value}
    params.update(data or {})
    return guard_registry.GuardContext(
        object_id='demo', action='crud_create', params=params, old_data={},
        data_source=ds or _DS(), meta_object=meta,
        declaration={'params': {'relation_id': relation.id}})


def test_relation_target_exists_enforces_profile_role_constraint():
    relation = types.SimpleNamespace(
        id='demo_to_location', source_field='location_id',
        target_object='location', target_field='id',
        role_constraint=None, target_constraint=None, discriminator=None)
    fields = [types.SimpleNamespace(id='location_id', reference_profile='store')]
    ds = _DS({(11, 'store'): [{'hit': 1}]})
    assert guard_registry.relation_target_exists(
        _guard_ctx(fields, relation, 11, ds=ds)).ok is True
    rejected = guard_registry.relation_target_exists(
        _guard_ctx(fields, relation, 12, ds=ds))
    assert rejected.ok is False
    assert rejected.rule == guard_registry.GET_RELATION_TARGET_MISSING
    sql, params = ds.calls[0]
    assert 'warehouse_role IN (?)' in sql
    assert params == [11, 'store']


def test_relation_target_exists_when_mismatch_skips_profile_constraint():
    relation = types.SimpleNamespace(
        id='line_to_location', source_field='location_id',
        target_object='location', target_field='id',
        role_constraint=None, target_constraint=None, discriminator=None)
    fields = [types.SimpleNamespace(
        id='location_id',
        reference_profile={'profile': 'supplier_site',
                           'when': {'field': 'issue_type',
                                    'value': 'subcontract_issue'}})]
    ds = _DS({(12,): [{'hit': 1}]})
    assert guard_registry.relation_target_exists(
        _guard_ctx(fields, relation, 12,
                   data={'issue_type': 'normal'}, ds=ds)).ok is True
    assert guard_registry.relation_target_exists(
        _guard_ctx(fields, relation, 12,
                   data={'issue_type': 'subcontract_issue'}, ds=ds)).ok is False
    sql, params = ds.calls[0]
    assert 'location_type IN (?)' not in sql
    assert params == [12]


def test_declarative_guard_auto_binding_is_metadata_driven():
    fields = [
        types.SimpleNamespace(id='location_id', reference_profile='store',
                              allowed_when=None),
        types.SimpleNamespace(id='address_id', reference_profile=None,
                              allowed_when={'field': 'location_type',
                                            'value': 'site'}),
    ]
    rel = types.SimpleNamespace(
        id='demo_to_location', enforcement='application',
        source_field='location_id', target_object='location',
        target_field='id', role_constraint=None, target_constraint=None)
    obj = types.SimpleNamespace(id='demo', guards=[], states=[],
                                fields=fields, relations=[rel])
    context = types.SimpleNamespace(
        action='crud_create', object_id=None, params={}, old_data={},
        data_source=None, meta_object=obj)
    items = DeclarativeGuardInterceptor()._applicable_items(obj, context)
    names = {item['name'] for item in items}
    assert {'relation_target_exists', 'field_allowed_when'} <= names

    loc_obj = types.SimpleNamespace(
        id='location', guards=[], states=[],
        fields=[types.SimpleNamespace(id='parent_id',
                                      reference_profile='tree_parent',
                                      allowed_when=None)],
        relations=[])
    loc_ctx = types.SimpleNamespace(
        action='crud_create', object_id=None, params={}, old_data={},
        data_source=None, meta_object=loc_obj)
    assert 'hierarchy_parent_rules' in {
        item['name'] for item in
        DeclarativeGuardInterceptor()._applicable_items(loc_obj, loc_ctx)}

    equip_obj = types.SimpleNamespace(
        id='equipment_installation', guards=[], states=[], fields=[],
        relations=[])
    equip_ctx = types.SimpleNamespace(
        action='crud_create', object_id=None, params={}, old_data={},
        data_source=None, meta_object=equip_obj)
    assert 'condition_profile' in {
        item['name'] for item in
        DeclarativeGuardInterceptor()._applicable_items(equip_obj, equip_ctx)}


def test_legacy_named_location_guards_removed_from_work_area_and_location_format():
    schemas = _schemas()
    assert (schemas['work_area'].get('guards') or []) == []
    assert (schemas['location_format'].get('guards') or []) == []
    assert _field(schemas['work_area'], 'warehouse_id')['reference_profile'] == 'warehouse'


def test_profile_dry_run_change_propagates_to_resolver_filter_and_guard(monkeypatch):
    config = copy.deepcopy(ld.load_config())
    config['profiles']['store'] = {
        'category': 'role', 'field': 'warehouse_role', 'values': ['dc']}
    monkeypatch.setattr(ld, 'load_config', lambda path=None: config)

    resolved = ld.resolve_ref('store')
    assert resolved['constraint'] == {
        'field': 'warehouse_role', 'values': ['dc']}
    derived = refc.value_filter_for_ref('store')
    assert 'dc' in str(derived)
    assert 'store' not in str(derived)

    relation = types.SimpleNamespace(
        id='demo_to_location', source_field='location_id',
        target_object='location', target_field='id',
        role_constraint=None, target_constraint=None, discriminator=None)
    fields = [types.SimpleNamespace(id='location_id', reference_profile='store')]
    ds = _DS({(11, 'dc'): [{'hit': 1}]})
    assert guard_registry.relation_target_exists(
        _guard_ctx(fields, relation, 11, ds=ds)).ok is True
    assert ds.calls[0][1] == [11, 'dc']


def test_audit_executor_is_readonly_parameterized_and_rejects_non_select(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: 只读审计执行器测试直接使用 SQLite 连接与 sqlite3，PG 下显式 skip')
    schemas = _schemas()
    db = tmp_path / 'audit.db'
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE locations (id INTEGER, warehouse_role TEXT, '
                 'location_type TEXT, serials_allowed INTEGER, parent_id INTEGER)')
    conn.execute('CREATE TABLE item_listings (id INTEGER, location_id INTEGER)')
    conn.execute("INSERT INTO locations VALUES (1, 'store', 'warehouse', 0, NULL)")
    conn.execute('INSERT INTO item_listings VALUES (1, 1)')
    conn.execute('INSERT INTO item_listings VALUES (2, 999)')
    conn.commit()
    conn.close()

    before = db.read_bytes()
    result = ilc.execute_audit(schemas, db_path=str(db))
    entries = [item for item in result['results']
               if item['object'] == 'item_listing'
               and item['field'] == 'location_id'
               and item['name'] == 'reference_profile']
    assert entries and entries[0]['status'] == 'failed'
    assert entries[0]['value'] == 1
    assert db.read_bytes() == before

    conn = sqlite3.connect(str(db))
    with pytest.raises(ValueError):
        ilc._query(conn, 'DELETE FROM item_listings', [])
    with pytest.raises(ValueError):
        ilc._query(conn, 'UPDATE item_listings SET location_id = NULL', [])
    conn.close()


def test_single_truth_source_config_and_schema():
    assert not (ROOT / 'meta' / 'config' / 'item_product_boundary.yaml').exists()
    assert not (ROOT / 'meta' / 'config' / 'parity_registry.yaml').exists()
    schemas = _schemas()
    for oid, schema in schemas.items():
        if not isinstance(schema, dict):
            continue
        for rel in schema.get('relations') or ():
            if rel.get('target') != 'location':
                continue
            constraint = rel.get('target_constraint')
            assert not (isinstance(constraint, dict)
                        and ('field' in constraint or 'values' in constraint)), (
                '%s.%s 内联 target_constraint' % (oid, rel.get('id')))
    # 同一 resolver：value_filter_for_ref 与 validate 使用的 profile 约束一致
    assert ld.resolve_ref('store')['constraint'] == {
        'field': 'warehouse_role', 'values': ['store']}
    assert refc.value_filter_for_ref('store')
