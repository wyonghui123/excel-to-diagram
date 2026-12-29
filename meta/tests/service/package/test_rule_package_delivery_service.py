# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用 raw SQL 断言账本/组件行实际写入结果与未写入语义。
"""CD-4 运行时：package_deployments 账本 + 包导入 plan/apply 服务测试。"""
from __future__ import annotations

import base64

import pytest

from meta.core import customizing_package as cp
from meta.core import extension_package_contract as extension
from meta.core import upgrade_preview_contract as preview
from meta.services import rule_package_delivery_service as service_module
from meta.services.rule_package_delivery_service import (
    PACKAGE_APPROVAL_REQUIRED,
    PACKAGE_CODE_EXTENSION_STAGE_PENDING,
    PACKAGE_COMPONENT_ADAPTER_MISSING,
    PACKAGE_COMPONENT_VALIDATION_FAILED,
    PACKAGE_EXPORT_EMPTY_COMPONENT,
    PACKAGE_EXPORT_KIND_UNSUPPORTED,
    PACKAGE_LEDGER_REPLAY_CONFLICT,
    PACKAGE_LEDGER_STATUS_INVALID,
    PackageDeliveryError,
    RulePackageDeliveryService,
)

pytestmark = pytest.mark.unit


def _type_row(code='SO_STD', name='标准销售订单', **overrides):
    row = {
        'code': code,
        'name': name,
        'scope_bo': 'sales_order',
        'level': 'header',
        'direction': 0,
        'is_default': False,
        'delivery_relevant': True,
        'status': 'active',
        'document_category': 'standard',
    }
    row.update(overrides)
    return row


def _doc_rule(rule_id='cd4_shipment_to_issue', **overrides):
    rule = {
        'rule_id': rule_id,
        'source_bo': 'shipment_line',
        'target_bo': 'inventory_transaction',
        'direction': 'push',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'source_doc_type': '',
        'target_doc_type': '',
        'source_line_type': '',
        'target_line_type': '',
        'pool': 'inventory_issue',
        'condition': 'qty > 0',
        'field_map': {},
        'copied_fields': [],
        'transform': {},
        'lookup_ref': {},
        'split_key': [],
        'merge_key': [],
        'merge_strategy': 'sum',
        'target_line_bo': '',
        'head_fk_field': '',
        'display_fields': [],
        'selection_conditions': {},
        'sort_by': [],
        'aggregation': {},
        'form_services': [],
        'edge_kind': 'normal',
        'reversal_anchor': 'auto',
        'idem_key_fields': [],
        'origin_ref_fields': {},
        'return_base_field': '',
        'status': 'active',
    }
    rule.update(overrides)
    return rule


def _numbering_row(code='SEQ_SO', name='销售订单号',
                   pattern='SO-{DATE:yyyymmdd}-{SEQ:4}', **overrides):
    row = {
        'code': code,
        'name': name,
        'pattern': pattern,
        'scope_fields': [],
        'date_field': 'order_date',
        'start_value': 1,
        'on_exhaust': 'error',
        'status': 'active',
    }
    row.update(overrides)
    return row


def _control_parameter_row(**overrides):
    row = {
        'control_parameter_id': 1,
        'specificity_rank': 10,
        'value': '10',
        'status': 'active',
        'description': '测试控制参数',
    }
    row.update(overrides)
    return row


def _single_component_manifest(package_code, kind, entity, rows,
                               *, version='1.0.0'):
    return cp.build_package_manifest(
        package_code=package_code, publisher='acme', version=version,
        scope='*',
        components=[
            cp.seal_component(kind, kind, {entity: rows}),
        ])


def _cp_manifest(rows, doc_rules=None, *, version='1.0.0', scope='*'):
    components = [
        cp.seal_component(
            'type_dictionary', 'types', {'type_definition': rows}),
    ]
    if doc_rules:
        components.append(cp.seal_component(
            'doc_conversion', 'docs', {'doc_flow_rule': doc_rules}))
    return cp.build_package_manifest(
        package_code='acme.cd4', publisher='acme', version=version,
        scope=scope, components=components)


def _extension_manifest(rows, *, version='1.0.0', code_extension=()):
    return extension.build_extension_manifest(
        package_code='acme.industry.erp',
        publisher='acme',
        namespace='acme.industry',
        package_type='industry',
        version=version,
        platform_compat='>=1.0.0 <2.0.0',
        scope='*',
        components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': rows}),
        ],
        code_extension=list(code_extension),
        master_data_seed_refs=[{
            'seed_code': 'acme.items',
            'version': '1.0.0',
            'hash': 'a' * 64,
            'scope': '*',
        }],
    )


def _count(db, sql, params=()):
    return db.conn.execute(sql, params).fetchone()[0]


def test_plan_import_is_zero_write_and_scope_denied(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _cp_manifest(
        [_type_row()], [_doc_rule()], scope=['101'])
    plan = svc.plan_import(manifest, tenant_id=101, env='staging')
    assert plan['dry_run'] is True
    assert plan['applied'] is False
    assert plan['write_count'] == 0
    assert plan['action'] == 'package-install'
    assert plan['approval_env'] == 'APPROVED_PACKAGE_INSTALL'
    assert len(plan['plan_hash']) == 64
    assert len(plan['package_sha256']) == 64
    assert plan['seed_track'] is None
    assert plan['touches_master_data_rows'] is False
    assert plan['disposition_counts'] == {'insert': 2}

    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 101') == 0
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(manifest, tenant_id=102)
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_SCOPE_DENIED


def test_apply_import_requires_approval_then_applies_and_ledgers(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _cp_manifest([_type_row()], [_doc_rule()])
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            manifest, tenant_id=101, env='staging', approval_env={})
    assert exc_info.value.code == PACKAGE_APPROVAL_REQUIRED
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 0
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0

    result = svc.apply_import(
        manifest, tenant_id=101, env='staging', operator='tester',
        user_id='u1', user_name='测试员',
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert result['applied'] is True
    assert result['idempotent'] is False
    assert result['write_count'] == 2
    assert {
        item['component']: item['result']
        for item in result['component_results']
    } == {'type_dictionary': 'applied', 'doc_conversion': 'applied'}
    ledger = result['ledger']
    assert ledger['status'] == 'applied'
    assert ledger['tenant_id'] == 101
    assert ledger['env'] == 'staging'
    assert ledger['package_type'] == 'customizing'
    assert ledger['approval'] == 'APPROVED_PACKAGE_INSTALL'
    assert ledger['operator'] == 'tester'
    assert len(ledger['components']) == 2

    rows = db.conn.execute(
        "SELECT name FROM type_definitions WHERE tenant_id = 101 "
        "AND code = 'SO_STD'").fetchall()
    assert [row[0] for row in rows] == ['标准销售订单']
    rules = db.conn.execute(
        "SELECT rule_id FROM doc_flow_rule WHERE tenant_id = 101 "
        "AND rule_id = 'cd4_shipment_to_issue'").fetchall()
    assert [row[0] for row in rules] == ['cd4_shipment_to_issue']

    replay = svc.apply_import(
        manifest, tenant_id=101, env='staging', user_id='u1',
        user_name='测试员',
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert replay['idempotent'] is True
    assert replay['applied'] is False
    assert replay['write_count'] == 0
    assert replay['ledger']['id'] == ledger['id']
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 1

    listed = svc.list_deployments(tenant_id=101, env='staging')
    assert len(listed) == 1 and listed[0]['id'] == ledger['id']
    assert svc.get_deployment(ledger['id'])['plan_hash'] == ledger['plan_hash']
    updated = svc.update_status(
        ledger['id'], 'reverted', user_id='u1', user_name='测试员')
    assert updated['status'] == 'reverted'
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.update_status(ledger['id'], 'ghost')
    assert exc_info.value.code == PACKAGE_LEDGER_STATUS_INVALID

    conflict = {
        'package_code': ledger['package_code'],
        'package_type': ledger['package_type'],
        'version': ledger['version'],
        'package_sha256': ledger['package_sha256'],
        'plan_hash': 'f' * 64,
        'tenant_id': 101,
        'env': 'staging',
        'status': 'pending',
        'components': [],
    }
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.record_deployment(conflict)
    assert exc_info.value.code == PACKAGE_LEDGER_REPLAY_CONFLICT


def test_apply_upgrade_preserves_tenant_override_and_updates_base(db):
    svc = RulePackageDeliveryService(db.ds)
    v1_rows = [
        _type_row('SO_STD', 'Base v1'),
        _type_row('SO_KEEP', 'Keep v1'),
    ]
    v1 = _cp_manifest(v1_rows, version='1.0.0')
    svc.apply_import(
        v1, tenant_id=101, approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    db.conn.execute(
        "UPDATE type_definitions SET name = ? "
        "WHERE tenant_id = ? AND code = ?",
        ('Tenant定制', 101, 'SO_STD'))
    db.conn.commit()

    v101_rows = [
        _type_row('SO_STD', 'Base v2'),
        _type_row('SO_KEEP', 'Keep v2'),
        _type_row('SO_NEW', 'New v2'),
    ]
    base_rows = {'type_dictionary': {'type_definition': list(v1_rows)}}
    v101 = _cp_manifest(v101_rows, version='1.0.1')
    plan = svc.plan_import(
        v101, tenant_id=101, previous_version='1.0.0',
        base_rows=base_rows)
    assert plan['action'] == 'package-upgrade'
    assert plan['approval_env'] == 'APPROVED_PACKAGE_UPGRADE'
    assert plan['disposition_counts'] == {
        'manual_merge': 1, 'update': 1, 'insert': 1}

    result = svc.apply_import(
        v101, tenant_id=101, previous_version='1.0.0',
        base_rows=base_rows,
        approval_env={'APPROVED_PACKAGE_UPGRADE': '1'})
    assert result['applied'] is True
    assert result['write_count'] == 2
    assert result['ledger']['status'] == 'applied'
    assert result['ledger']['previous_version'] == '1.0.0'

    def _names():
        rows = db.conn.execute(
            "SELECT code, name FROM type_definitions "
            "WHERE tenant_id = 101 ORDER BY code").fetchall()
        return {row[0]: row[1] for row in rows}

    assert _names() == {
        'SO_KEEP': 'Keep v2',
        'SO_NEW': 'New v2',
        'SO_STD': 'Tenant定制',
    }


def test_apply_explicit_approved_revert_overwrites_tenant_override(db):
    svc = RulePackageDeliveryService(db.ds)
    v1_rows = [_type_row('SO_STD', 'Base v1')]
    svc.apply_import(
        _cp_manifest(v1_rows, version='1.0.0'), tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    db.conn.execute(
        "UPDATE type_definitions SET name = ? "
        "WHERE tenant_id = ? AND code = ?",
        ('Tenant定制', 101, 'SO_STD'))
    db.conn.commit()

    v101_rows = [_type_row('SO_STD', 'Base v2')]
    v101 = _cp_manifest(v101_rows, version='1.0.1')
    base_rows = {'type_dictionary': {'type_definition': list(v1_rows)}}
    key_fields = tuple(
        cp.component_spec('type_dictionary')[
            'entities']['type_definition']['key_fields'])
    key = list(preview.row_key(v1_rows[0], key_fields))
    request = [('type_dictionary', 'type_definition', key)]

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(
            v101, tenant_id=101, previous_version='1.0.0',
            base_rows=base_rows, revert_requests=request)
    assert exc_info.value.code == cp.CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED

    plan = svc.plan_import(
        v101, tenant_id=101, previous_version='1.0.0',
        base_rows=base_rows, revert_requests=request,
        approved_reverts=request)
    assert plan['disposition_counts'] == {'revert': 1}
    result = svc.apply_import(
        v101, tenant_id=101, previous_version='1.0.0',
        base_rows=base_rows, revert_requests=request,
        approved_reverts=request,
        approval_env={'APPROVED_PACKAGE_UPGRADE': '1'})
    assert result['applied'] is True
    assert result['write_count'] == 1
    rows = db.conn.execute(
        "SELECT name FROM type_definitions WHERE tenant_id = 101 "
        "AND code = 'SO_STD'").fetchall()
    assert [row[0] for row in rows] == ['Base v2']


def test_extension_package_plan_seed_track_and_code_stage_fail_closed(db):
    svc = RulePackageDeliveryService(db.ds)
    code_extension = [{
        'extension_id': 'acme_ext.wms_hook',
        'version': '1.0.0',
        'checksum': 'b' * 64,
        'platform_compat': '>=1.0.0 <2.0.0',
    }]
    ext_with_code = _extension_manifest(
        [_type_row()], code_extension=code_extension)
    plan = svc.plan_import(ext_with_code, tenant_id=101)
    assert plan['package_type'] == 'industry'
    assert plan['requires_stage'] is True
    assert plan['seed_track'] == 'independent_l4_seed'
    assert len(plan['seed_refs']) == 1
    assert plan['disposition_counts'] == {'insert': 1}
    assert plan['touches_master_data_rows'] is False
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            ext_with_code, tenant_id=101,
            approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert exc_info.value.code == PACKAGE_CODE_EXTENSION_STAGE_PENDING
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 0

    ext_config_only = _extension_manifest(
        [_type_row()], version='1.0.1')
    result = svc.apply_import(
        ext_config_only, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert result['applied'] is True
    assert result['ledger']['package_type'] == 'industry'
    assert result['seed_track'] == 'independent_l4_seed'
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 1


def test_export_package_round_trips_tenant_rows(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _cp_manifest([_type_row()], [_doc_rule()])
    svc.apply_import(
        manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})

    exported = svc.export_package(
        package_code='acme.cd4.export', publisher='acme', version='1.0.0',
        scope='*', tenant_id=101)
    assert exported['package_code'] == 'acme.cd4.export'
    assert exported['tenant_id'] == 101
    assert len(exported['zip_sha256']) == 64
    assert len(exported['manifest_sha256']) == 64
    assert exported['touches_master_data_rows'] is False
    assert exported['seed_track'] is None
    assert {
        (item['kind'], item['entity'], item['rows'])
        for item in exported['components']
    } == {
        ('type_dictionary', 'type_definition', 1),
        ('doc_conversion', 'doc_flow_rule', 1),
    }

    zip_bytes = base64.b64decode(exported['zip_base64'])
    verified = cp.verify_package_zip(zip_bytes)
    assert verified['package_code'] == 'acme.cd4.export'
    by_kind = {component['kind']: component
               for component in verified['components']}
    assert set(by_kind) == {'type_dictionary', 'doc_conversion'}
    type_row = by_kind['type_dictionary']['payload']['type_definition'][0]
    assert type_row['code'] == 'SO_STD'
    assert type_row['name'] == '标准销售订单'
    rule_row = by_kind['doc_conversion']['payload']['doc_flow_rule'][0]
    assert rule_row['rule_id'] == 'cd4_shipment_to_issue'
    assert isinstance(rule_row['field_map'], dict)

    plan = svc.plan_import(verified, tenant_id=103)
    assert plan['disposition_counts'] == {'insert': 2}
    applied = svc.apply_import(
        verified, tenant_id=103,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert applied['applied'] is True
    assert applied['write_count'] == 2
    assert _count(
        db,
        "SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 103 "
        "AND code = 'SO_STD'") == 1
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 103 "
        "AND rule_id = 'cd4_shipment_to_issue'") == 1

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.export_package(
            package_code='acme.cd4.empty', publisher='acme', version='1.0.0',
            scope='*', tenant_id=102,
            component_kinds=['type_dictionary'])
    assert exc_info.value.code == PACKAGE_EXPORT_EMPTY_COMPONENT

    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.export_package(
            package_code='acme.cd4.bad', publisher='acme', version='1.0.0',
            scope='*', tenant_id=101,
            component_kinds=['ghost_component'])
    assert exc_info.value.code == PACKAGE_EXPORT_KIND_UNSUPPORTED


def test_numbering_adapter_and_export_round_trip(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = _single_component_manifest(
        'acme.cd4.num', 'numbering', 'number_sequence',
        [_numbering_row()])
    plan = svc.plan_import(manifest, tenant_id=101)
    assert plan['disposition_counts'] == {'insert': 1}
    applied = svc.apply_import(
        manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert applied['applied'] is True
    assert applied['write_count'] == 1
    assert applied['ledger']['status'] == 'applied'
    rows = db.conn.execute(
        "SELECT code, name, pattern, scope_fields FROM number_sequences "
        "WHERE tenant_id = 101 AND code = 'SEQ_SO'").fetchall()
    assert len(rows) == 1
    assert rows[0][0] == 'SEQ_SO'
    assert rows[0][1] == '销售订单号'
    assert rows[0][2] == 'SO-{DATE:yyyymmdd}-{SEQ:4}'
    assert rows[0][3] == '[]'

    exported = svc.export_package(
        package_code='acme.cd4.num.export', publisher='acme', version='1.0.0',
        scope='*', tenant_id=101, component_kinds=['numbering'])
    assert exported['components'] == [
        {'kind': 'numbering', 'entity': 'number_sequence', 'rows': 1}]
    verified = cp.verify_package_zip(
        base64.b64decode(exported['zip_base64']))
    round_trip = svc.plan_import(verified, tenant_id=103)
    assert round_trip['disposition_counts'] == {'insert': 1}
    round_applied = svc.apply_import(
        verified, tenant_id=103,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert round_applied['write_count'] == 1
    assert _count(
        db,
        "SELECT COUNT(*) FROM number_sequences WHERE tenant_id = 103 "
        "AND code = 'SEQ_SO'") == 1

    bad_manifest = _single_component_manifest(
        'acme.cd4.numbad', 'numbering', 'number_sequence',
        [_numbering_row(code='SEQ_BAD', pattern='BAD-NO-SEQ')])
    bad = svc.apply_import(
        bad_manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert bad['ledger']['status'] == 'failed'
    assert bad['write_count'] == 0
    assert bad['component_results'][0]['code'] == (
        PACKAGE_COMPONENT_VALIDATION_FAILED)
    assert _count(
        db,
        "SELECT COUNT(*) FROM number_sequences WHERE tenant_id = 101 "
        "AND code = 'SEQ_BAD'") == 0


def test_control_parameter_and_line_type_assignment_adapters(db):
    svc = RulePackageDeliveryService(db.ds)
    param_id = 90001
    db.conn.execute(
        "INSERT INTO control_parameter_defs "
        "(id, code, name, domain, value_type, status, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (param_id, 'CD4_TEST_PARAM', '测试参数', 'sales', 'string',
         'active', 101))
    db.conn.commit()

    cp_manifest = _single_component_manifest(
        'acme.cd4.cp', 'control_parameter', 'control_parameter_value',
        [_control_parameter_row(control_parameter_id=param_id)])
    cp_applied = svc.apply_import(
        cp_manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert cp_applied['applied'] is True
    assert cp_applied['write_count'] == 1
    assert cp_applied['ledger']['status'] == 'applied'
    cp_rows = db.conn.execute(
        "SELECT value, status FROM control_parameter_values "
        "WHERE tenant_id = 101 AND control_parameter_id = ?",
        (param_id,)).fetchall()
    assert [(row[0], row[1]) for row in cp_rows] == [('10', 'active')]

    type_rows = [
        _type_row('SO_DOC', '销售单据'),
        _type_row('SO_LINE', '销售行', level='line',
                  document_category='', line_category='material'),
    ]
    type_applied = svc.apply_import(
        _cp_manifest(type_rows, version='1.0.0'), tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert type_applied['write_count'] == 2
    assert type_applied['ledger']['status'] == 'applied'
    type_ids = {
        row[0]: row[1]
        for row in db.conn.execute(
            "SELECT code, id FROM type_definitions WHERE tenant_id = 101 "
            "AND code IN ('SO_DOC', 'SO_LINE')").fetchall()
    }
    assert set(type_ids) == {'SO_DOC', 'SO_LINE'}
    lta_manifest = cp.build_package_manifest(
        package_code='acme.cd4.lta', publisher='acme', version='1.0.0',
        scope='*',
        components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': type_rows}),
            cp.seal_component(
                'line_type_assignment', 'line_type_assignment', {
                    'line_type_assignment': [{
                        'document_type_id': type_ids['SO_DOC'],
                        'line_type_id': type_ids['SO_LINE'],
                        'specificity_rank': 10,
                        'status': 'active',
                    }],
                }),
        ])
    lta_applied = svc.apply_import(
        lta_manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert lta_applied['applied'] is True
    assert lta_applied['write_count'] == 1
    assert lta_applied['ledger']['status'] == 'applied'
    lta_rows = db.conn.execute(
        "SELECT document_type_id, line_type_id, status "
        "FROM line_type_assignments WHERE tenant_id = 101").fetchall()
    assert [(row[0], row[1], row[2]) for row in lta_rows] == [(
        type_ids['SO_DOC'], type_ids['SO_LINE'], 'active')]


def test_unsupported_component_fails_closed_before_writes(db, monkeypatch):
    svc = RulePackageDeliveryService(db.ds)
    monkeypatch.setattr(
        service_module, 'SUPPORTED_COMPONENTS', ('type_dictionary',))
    numbering_entities = cp.component_spec('rule_model')['entities']
    entity_name = sorted(numbering_entities)[0]
    entity = numbering_entities[entity_name]
    fields = set(entity['required_fields']) | set(entity['key_fields'])
    row = {}
    for field in sorted(fields):
        field_type = entity['field_types'].get(field, 'string')
        if field_type == 'integer':
            row[field] = 1
        elif field_type == 'number':
            row[field] = 1.0
        elif field_type == 'boolean':
            row[field] = True
        elif isinstance(field_type, list):
            row[field] = '{}'
        else:
            row[field] = '%s_1' % field
    manifest = cp.build_package_manifest(
        package_code='acme.cd4', publisher='acme', version='2.0.0',
        scope='*',
        components=[
            cp.seal_component(
                'type_dictionary', 'types',
                {'type_definition': [_type_row()]}),
            cp.seal_component(
                'rule_model', 'models', {entity_name: [row]}),
        ])
    plan = svc.plan_import(manifest, tenant_id=101)
    assert plan['disposition_counts'] == {'insert': 2}
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.apply_import(
            manifest, tenant_id=101,
            approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert exc_info.value.code == PACKAGE_COMPONENT_ADAPTER_MISSING
    assert _count(
        db, 'SELECT COUNT(*) FROM type_definitions WHERE tenant_id = 101') == 0
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0


def _attribute_definition_row(code='CD4_ATTR', **overrides):
    row = {
        'code': code,
        'name': '测试属性',
        'data_type': 'string',
        'usage_class': 'descriptive',
        'value_domain_type': 'none',
        'multi_value_flag': False,
        'is_configurable': False,
        'status': 'active',
        'revision': 1,
        'description': 'CD-6 适配器测试',
    }
    row.update(overrides)
    return row


def _attribute_component(definition_rows, scope_rows=None, group_rows=None):
    payload = {'attribute_definition': list(definition_rows)}
    if scope_rows is not None:
        payload['attribute_scope'] = list(scope_rows)
    if group_rows is not None:
        payload['item_group_attributes'] = list(group_rows)
    return cp.seal_component(
        'attribute_dictionary', 'attributes', payload)


def test_attribute_dictionary_adapter_insert_update_validate_and_export(db):
    svc = RulePackageDeliveryService(db.ds)
    first = cp.build_package_manifest(
        package_code='acme.cd6.attr', publisher='acme', version='1.0.0',
        scope='*', components=[
            _attribute_component([_attribute_definition_row()])])
    applied = svc.apply_import(
        first, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert applied['applied'] is True
    assert applied['write_count'] == 1
    attribute_id = db.conn.execute(
        "SELECT id FROM attribute_definitions WHERE tenant_id = 101 "
        "AND code = 'CD4_ATTR'").fetchone()[0]

    group_id = 90001
    db.conn.execute(
        'INSERT INTO item_groups '
        '(id, code, name, status, default_charge_basis, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (group_id, 'CD4_GRP', '测试物料组', 'active', 'INVENTORY', 101))
    db.conn.commit()

    scope_row = {
        'attribute_id': attribute_id,
        'scope_type': 'object',
        'scope_ref': 'contract_obligation',
        'required_flag': False,
        'seq': 10,
        'status': 'active',
        'description': '单据范围',
    }
    group_row = {
        'item_group_id': group_id,
        'attribute_code': 'CD4_ATTR',
        'is_required': True,
        'display_order': 10,
    }
    second = cp.build_package_manifest(
        package_code='acme.cd6.attr', publisher='acme', version='1.0.1',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(name='测试属性-更新')],
            [scope_row], [group_row])])
    base_rows = {'attribute_dictionary': {
        'attribute_definition': [_attribute_definition_row()]}}
    plan = svc.plan_import(second, tenant_id=101, base_rows=base_rows)
    assert plan['disposition_counts'] == {'update': 1, 'insert': 2}
    updated = svc.apply_import(
        second, tenant_id=101, base_rows=base_rows,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert updated['applied'] is True
    assert updated['write_count'] == 3
    assert db.conn.execute(
        "SELECT name FROM attribute_definitions "
        "WHERE tenant_id = 101 AND code = 'CD4_ATTR'").fetchone()[0] == (
            '测试属性-更新')
    assert _count(
        db,
        "SELECT COUNT(*) FROM attribute_scopes WHERE tenant_id = 101 "
        "AND attribute_id = ? AND scope_type = 'object' "
        "AND scope_ref = 'contract_obligation'", (attribute_id,)) == 1
    assert _count(
        db,
        "SELECT COUNT(*) FROM item_group_attributes WHERE tenant_id = 101 "
        "AND item_group_id = ? AND attribute_code = 'CD4_ATTR'",
        (group_id,)) == 1

    bad_scope = dict(scope_row, scope_type='bogus')
    bad = cp.build_package_manifest(
        package_code='acme.cd6.attr', publisher='acme', version='1.0.2',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(name='测试属性-更新')],
            [bad_scope])])
    failed = svc.apply_import(
        bad, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert failed['ledger']['status'] == 'failed'
    assert failed['write_count'] == 0
    assert failed['component_results'][0]['code'] == (
        PACKAGE_COMPONENT_VALIDATION_FAILED)

    exported = svc.export_package(
        package_code='acme.cd6.attr.export', publisher='acme',
        version='1.0.0', scope='*', tenant_id=101,
        component_kinds=['attribute_dictionary'])
    assert {
        (item['entity'], item['rows']) for item in exported['components']
    } == {
        ('attribute_definition', 1),
        ('attribute_scope', 1),
        ('item_group_attributes', 1),
    }
    verified = cp.verify_package_zip(
        base64.b64decode(exported['zip_base64']))
    re_plan = svc.plan_import(verified, tenant_id=101)
    assert re_plan['disposition_counts'] == {'skip': 3}


def test_cd6_attribute_provenance_override_preserve_and_tenant_isolation(db):
    from meta.core.tenant_context import tenant_scope
    from meta.services.attribute_scope_service import AttributeScopeService
    from meta.services.item_group_attribute_service import (
        ItemGroupAttributeService)

    svc = RulePackageDeliveryService(db.ds)
    approval = {'APPROVED_PACKAGE_INSTALL': '1'}
    v1 = cp.build_package_manifest(
        package_code='acme.cd6.layered', publisher='acme', version='1.0.0',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6_PAINT', name='平台基线')])])
    svc.apply_import(v1, tenant_id=101, approval_env=approval)
    baseline_id, origin, pkg_code, pkg_version = db.conn.execute(
        "SELECT id, origin, source_package_code, source_package_version "
        "FROM attribute_definitions WHERE tenant_id = 101 "
        "AND code = 'CD6_PAINT'").fetchone()
    assert (origin, pkg_code, pkg_version) == (
        'extension', 'acme.cd6.layered', '1.0.0')

    # 租户覆盖行与基线同 code 并存（origin=tenant）
    db.conn.execute(
        'INSERT INTO attribute_definitions '
        '(tenant_id, code, name, data_type, usage_class, value_domain_type, '
        'multi_value_flag, is_configurable, status, revision, origin, '
        'source_package_code, source_package_version) '
        "VALUES (101, 'CD6_PAINT', '租户覆盖', 'string', 'descriptive', "
        "'none', 0, 0, 'active', 1, 'tenant', '', '')")
    db.conn.commit()
    override_id = db.conn.execute(
        "SELECT id FROM attribute_definitions WHERE tenant_id = 101 "
        "AND code = 'CD6_PAINT' AND origin = 'tenant'").fetchone()[0]
    assert override_id != baseline_id

    group_id = 90002
    db.conn.execute(
        'INSERT INTO item_groups '
        '(id, code, name, status, default_charge_basis, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (group_id, 'CD6_GRP', 'CD-6 物料组', 'active', 'INVENTORY', 101))
    db.conn.commit()

    scope_row = {
        'attribute_id': baseline_id,
        'scope_type': 'item_group',
        'scope_ref': 'CD6_GRP',
        'required_flag': True,
        'seq': 10,
        'status': 'active',
    }
    group_row = {
        'item_group_id': group_id,
        'attribute_code': 'CD6_PAINT',
        'is_required': True,
        'display_order': 10,
    }
    v2 = cp.build_package_manifest(
        package_code='acme.cd6.layered', publisher='acme', version='1.0.1',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6_PAINT', name='基线 v2')],
            [scope_row], [group_row])])
    base_v1 = {'attribute_dictionary': {
        'attribute_definition': [
            _attribute_definition_row(code='CD6_PAINT', name='平台基线')]}}
    plan_v2 = svc.plan_import(
        v2, tenant_id=101, previous_version='1.0.0', base_rows=base_v1)
    applied_v2 = svc.apply_import(
        v2, tenant_id=101, previous_version='1.0.0', base_rows=base_v1,
        approval_env={'APPROVED_PACKAGE_UPGRADE': '1'})
    assert applied_v2['applied'] is True
    assert plan_v2['disposition_counts'] == {'update': 1, 'insert': 2}
    assert applied_v2['write_count'] == 3

    assert db.conn.execute(
        "SELECT name FROM attribute_definitions WHERE id = ?",
        (baseline_id,)).fetchone()[0] == '基线 v2'
    assert db.conn.execute(
        'SELECT source_package_version FROM attribute_definitions '
        'WHERE id = ?', (baseline_id,)).fetchone()[0] == '1.0.1'
    assert tuple(db.conn.execute(
        'SELECT name, origin FROM attribute_definitions WHERE id = ?',
        (override_id,)).fetchone()) == ('租户覆盖', 'tenant')
    assert _count(
        db, 'SELECT COUNT(*) FROM attribute_definitions WHERE '
            "tenant_id = 101 AND code = 'CD6_PAINT'") == 2

    scope_meta = db.conn.execute(
        'SELECT origin, source_package_code, source_package_version '
        'FROM attribute_scopes WHERE tenant_id = 101 AND attribute_id = ? '
        "AND scope_type = 'item_group' AND scope_ref = 'CD6_GRP'",
        (baseline_id,)).fetchone()
    assert tuple(scope_meta) == ('extension', 'acme.cd6.layered', '1.0.1')
    resolved = AttributeScopeService(db.ds).resolve(
        101, 'contract_obligation', 'CD6_GRP')
    assert list(resolved) == [override_id]
    assert resolved[override_id]['required'] is True

    group_baseline = db.conn.execute(
        'SELECT id, origin, source_package_code, source_package_version '
        'FROM item_group_attributes WHERE tenant_id = 101 '
        'AND item_group_id = ? AND attribute_code = ?', (
            group_id, 'CD6_PAINT')).fetchone()
    assert tuple(group_baseline[1:]) == (
        'extension', 'acme.cd6.layered', '1.0.1')
    with tenant_scope(101):
        ItemGroupAttributeService(db.ds).upsert({
            'item_group_id': group_id,
            'attribute_code': 'CD6_PAINT',
            'is_required': False,
        }, tenant_id=101)
        assert _count(
            db, 'SELECT COUNT(*) FROM item_group_attributes '
                'WHERE tenant_id = 101 AND item_group_id = ? '
                "AND attribute_code = 'CD6_PAINT'", (group_id,)) == 2
        effective = ItemGroupAttributeService(db.ds).list_for_group(group_id)
        assert len(effective) == 1
        assert effective[0]['origin'] == 'tenant'

    # 基线升级只更新基线行，保留租户覆盖与同一租户其它行
    scope_v2_101 = _count(
        db, 'SELECT COUNT(*) FROM attribute_scopes WHERE tenant_id = 101')
    v3 = cp.build_package_manifest(
        package_code='acme.cd6.layered', publisher='acme', version='1.0.2',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6_PAINT', name='基线 v3')],
            [scope_row],
            [dict(group_row, display_order=30)])])
    base_v2 = {'attribute_dictionary': {
        'attribute_definition': [
            _attribute_definition_row(code='CD6_PAINT', name='基线 v2')],
        'item_group_attributes': [dict(group_row)],
    }}
    applied_v3 = svc.apply_import(
        v3, tenant_id=101, previous_version='1.0.1', base_rows=base_v2,
        approval_env={'APPROVED_PACKAGE_UPGRADE': '1'})
    assert applied_v3['applied'] is True
    # 基线定义 + 物料组模板更新；未变化的 scope 行 skip
    assert applied_v3['write_count'] == 2
    assert db.conn.execute(
        'SELECT name FROM attribute_definitions WHERE id = ?',
        (baseline_id,)).fetchone()[0] == '基线 v3'
    assert db.conn.execute(
        'SELECT name FROM attribute_definitions WHERE id = ?',
        (override_id,)).fetchone()[0] == '租户覆盖'
    assert _count(
        db, 'SELECT COUNT(*) FROM attribute_scopes WHERE tenant_id = 101'
    ) == scope_v2_101

    # 跨租户隔离：同包（定义+范围）导入 102 只写 102，
    # scope 引用重映射到 102 的物化基线定义
    db.conn.execute(
        'INSERT INTO item_groups '
        '(id, code, name, status, default_charge_basis, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (90003, 'CD6_GRP', 'CD-6 物料组(102)', 'active', 'INVENTORY', 102))
    db.conn.commit()
    v2_scope_only = cp.build_package_manifest(
        package_code='acme.cd6.layered', publisher='acme', version='1.0.1',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6_PAINT', name='基线 v2')],
            [scope_row])])
    applied_102 = svc.apply_import(
        v2_scope_only, tenant_id=102, approval_env=approval)
    assert applied_102['applied'] is True
    assert applied_102['write_count'] == 2
    def_102 = db.conn.execute(
        "SELECT id, origin, source_package_code FROM attribute_definitions "
        "WHERE tenant_id = 102 AND code = 'CD6_PAINT'").fetchone()
    assert def_102[0] != baseline_id
    assert tuple(def_102[1:]) == ('extension', 'acme.cd6.layered')
    scope_102 = db.conn.execute(
        'SELECT attribute_id FROM attribute_scopes WHERE tenant_id = 102 '
        "AND scope_type = 'item_group' AND scope_ref = 'CD6_GRP'").fetchone()
    assert scope_102[0] == def_102[0]
    assert _count(
        db, 'SELECT COUNT(*) FROM attribute_definitions WHERE '
            "tenant_id = 101 AND code = 'CD6_PAINT'") == 2
    assert _count(
        db, 'SELECT COUNT(*) FROM attribute_scopes WHERE tenant_id = 101') \
        == scope_v2_101

    # 导出只含本租户生效层（租户覆盖优先），且 provenance 不入包
    exported = svc.export_package(
        package_code='acme.cd6.layered.export', publisher='acme',
        version='1.0.0', scope='*', tenant_id=101,
        component_kinds=['attribute_dictionary'])
    verified = cp.verify_package_zip(
        base64.b64decode(exported['zip_base64']))
    component = next(
        item for item in verified['components']
        if item['kind'] == 'attribute_dictionary')
    definitions = component['payload']['attribute_definition']
    assert len(definitions) == 1
    assert definitions[0]['name'] == '租户覆盖'
    assert 'origin' not in definitions[0]
    assert 'source_package_code' not in definitions[0]
    assert 'source_package_version' not in definitions[0]


def test_cd6b_cross_instance_roundtrip_uses_stable_codes(
        db, platform_migrated_seed, tmp_path):
    """CD-6b：库 A 导出的属性字典（scope/物料组模板）导入库 B 按稳定编码重映射。"""
    from meta.tests import test_db_support as tds

    approval = {'APPROVED_PACKAGE_INSTALL': '1'}
    svc_a = RulePackageDeliveryService(db.ds)
    group_id_a = 91001
    db.conn.execute(
        'INSERT INTO item_groups '
        '(id, code, name, status, default_charge_basis, tenant_id) '
        "VALUES (?, 'CD6B_GRP', 'CD-6b 类目A', 'active', 'INVENTORY', 101)",
        (group_id_a,))
    db.conn.commit()

    manifest = cp.build_package_manifest(
        package_code='acme.cd6b.src', publisher='acme', version='1.0.0',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6B_COLOR', name='颜色')],
            [{
                'attribute_code': 'CD6B_COLOR',
                'attribute_id': 424242,
                'scope_type': 'item_group',
                'scope_ref': 'CD6B_GRP',
                'required_flag': True,
                'seq': 10,
                'status': 'active',
            }],
            [{
                'item_group_code': 'CD6B_GRP',
                'item_group_id': 424242,
                'attribute_code': 'CD6B_COLOR',
                'is_required': True,
                'display_order': 10,
            }])])
    applied_a = svc_a.apply_import(
        manifest, tenant_id=101, approval_env=approval)
    assert applied_a['applied'] is True
    assert applied_a['write_count'] == 3

    def_a = db.conn.execute(
        "SELECT id FROM attribute_definitions WHERE tenant_id = 101 "
        "AND code = 'CD6B_COLOR'").fetchone()[0]
    scope_a = db.conn.execute(
        "SELECT attribute_id, attribute_code FROM attribute_scopes "
        "WHERE tenant_id = 101 AND scope_type = 'item_group' "
        "AND scope_ref = 'CD6B_GRP'").fetchone()
    assert tuple(scope_a) == (def_a, 'CD6B_COLOR')
    group_a = db.conn.execute(
        "SELECT item_group_id, item_group_code FROM item_group_attributes "
        "WHERE tenant_id = 101 AND attribute_code = 'CD6B_COLOR'").fetchone()
    assert tuple(group_a) == (group_id_a, 'CD6B_GRP')

    exported = svc_a.export_package(
        package_code='acme.cd6b.src.export', publisher='acme',
        version='1.0.0', scope='*', tenant_id=101,
        component_kinds=['attribute_dictionary'])
    verified = cp.verify_package_zip(
        base64.b64decode(exported['zip_base64']))
    payload = next(
        item for item in verified['components']
        if item['kind'] == 'attribute_dictionary')['payload']
    scope_export = payload['attribute_scope'][0]
    assert scope_export['attribute_code'] == 'CD6B_COLOR'
    assert scope_export['attribute_id'] == def_a
    assert 'origin' not in scope_export
    assert 'source_package_code' not in scope_export
    group_export = payload['item_group_attributes'][0]
    assert group_export['item_group_code'] == 'CD6B_GRP'
    assert group_export['item_group_id'] == group_id_a

    target_dir = tmp_path / 'cd6b_b'
    target_dir.mkdir(parents=True, exist_ok=True)
    target = tds.clone_case_env(platform_migrated_seed, target_dir)
    try:
        group_id_b = 92002
        # 推进库 B 的定义自增序列，确保跨实例重映射后数值 id 与库 A 不同
        target.conn.execute(
            'INSERT INTO attribute_definitions '
            '(id, tenant_id, code, name, data_type, usage_class, '
            'value_domain_type, multi_value_flag, is_configurable, status, '
            'revision, origin, source_package_code, source_package_version) '
            "VALUES (500, 101, 'CD6B_B_SEQ', '占位', 'string', "
            "'descriptive', 'none', 0, 0, 'inactive', 1, 'tenant', '', '')")
        target.conn.execute(
            'DELETE FROM attribute_definitions WHERE id = 500')
        target.conn.execute(
            'INSERT INTO item_groups '
            '(id, code, name, status, default_charge_basis, tenant_id) '
            "VALUES (?, 'CD6B_GRP', 'CD-6b 类目B', 'active', 'INVENTORY', 101)",
            (group_id_b,))
        target.conn.commit()
        svc_b = RulePackageDeliveryService(target.ds)
        plan_b = svc_b.plan_import(verified, tenant_id=101)
        assert plan_b['disposition_counts'] == {'insert': 3}
        assert all(
            item.get('note') != 'legacy_reference'
            for item in plan_b['config_plan']['preview']['items'])

        applied_b = svc_b.apply_import(
            verified, tenant_id=101, approval_env=approval)
        assert applied_b['applied'] is True
        assert applied_b['write_count'] == 3
        def_b = target.conn.execute(
            "SELECT id FROM attribute_definitions WHERE tenant_id = 101 "
            "AND code = 'CD6B_COLOR'").fetchone()[0]
        assert def_b != def_a
        scope_b = target.conn.execute(
            "SELECT attribute_id, attribute_code FROM attribute_scopes "
            "WHERE tenant_id = 101 AND scope_type = 'item_group' "
            "AND scope_ref = 'CD6B_GRP'").fetchone()
        assert tuple(scope_b) == (def_b, 'CD6B_COLOR')
        group_b = target.conn.execute(
            "SELECT item_group_id, item_group_code "
            "FROM item_group_attributes "
            "WHERE tenant_id = 101 AND attribute_code = 'CD6B_COLOR'").fetchone()
        assert tuple(group_b) == (group_id_b, 'CD6B_GRP')

        # 重复导入：跨实例 id 不同但稳定编码键一致，全部 skip
        again = svc_b.plan_import(verified, tenant_id=101)
        assert again['disposition_counts'] == {'skip': 3}
    finally:
        target.close()


def test_cd6b_unknown_code_fails_closed_with_zero_writes(db):
    """CD-6b：未知属性编码 / 未知物料组编码 fail-closed 且组件事务零写入。"""
    svc = RulePackageDeliveryService(db.ds)
    approval = {'APPROVED_PACKAGE_INSTALL': '1'}

    bad_scope = cp.build_package_manifest(
        package_code='acme.cd6b.bad.scope', publisher='acme', version='1.0.0',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6B_OK1', name='合法定义')],
            [{
                'attribute_code': 'CD6B_MISSING',
                'attribute_id': 888888,
                'scope_type': 'object',
                'scope_ref': 'party',
                'required_flag': False,
                'seq': 10,
                'status': 'active',
            }])])
    failed_scope = svc.apply_import(
        bad_scope, tenant_id=101, approval_env=approval)
    assert failed_scope['ledger']['status'] == 'failed'
    assert failed_scope['write_count'] == 0
    assert failed_scope['component_results'][0]['code'] == (
        PACKAGE_COMPONENT_VALIDATION_FAILED)
    assert _count(
        db, "SELECT COUNT(*) FROM attribute_definitions "
            "WHERE tenant_id = 101 AND code = 'CD6B_OK1'") == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM attribute_scopes WHERE tenant_id = 101') == 0

    bad_group = cp.build_package_manifest(
        package_code='acme.cd6b.bad.group', publisher='acme', version='1.0.0',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6B_OK2', name='合法定义2')],
            None,
            [{
                'item_group_code': 'CD6B_NO_SUCH_GROUP',
                'item_group_id': 999999,
                'attribute_code': 'CD6B_OK2',
                'is_required': True,
                'display_order': 10,
            }])])
    failed_group = svc.apply_import(
        bad_group, tenant_id=101, approval_env=approval)
    assert failed_group['ledger']['status'] == 'failed'
    assert failed_group['write_count'] == 0
    assert failed_group['component_results'][0]['code'] == (
        PACKAGE_COMPONENT_VALIDATION_FAILED)
    assert _count(
        db, "SELECT COUNT(*) FROM attribute_definitions "
            "WHERE tenant_id = 101 AND code = 'CD6B_OK2'") == 0
    assert _count(
        db, 'SELECT COUNT(*) FROM item_group_attributes '
            'WHERE tenant_id = 101') == 0


def test_cd6b_legacy_payload_falls_back_to_ids_with_hint(db):
    """CD-6b：旧包缺稳定编码字段时按 attribute_id/item_group_id 兼容并提示 legacy_reference。"""
    svc = RulePackageDeliveryService(db.ds)
    approval = {'APPROVED_PACKAGE_INSTALL': '1'}
    v1 = cp.build_package_manifest(
        package_code='acme.cd6b.legacy', publisher='acme', version='1.0.0',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6B_LEGACY', name='基线')])])
    svc.apply_import(v1, tenant_id=101, approval_env=approval)
    def_id = db.conn.execute(
        "SELECT id FROM attribute_definitions WHERE tenant_id = 101 "
        "AND code = 'CD6B_LEGACY'").fetchone()[0]
    group_id = 93001
    db.conn.execute(
        'INSERT INTO item_groups '
        '(id, code, name, status, default_charge_basis, tenant_id) '
        "VALUES (?, 'CD6B_LEG', 'CD-6b 旧包类目', 'active', 'INVENTORY', 101)",
        (group_id,))
    db.conn.commit()

    legacy_scope = {
        'attribute_id': def_id,
        'scope_type': 'object',
        'scope_ref': 'party',
        'required_flag': True,
        'seq': 10,
        'status': 'active',
    }
    legacy_group = {
        'item_group_id': group_id,
        'attribute_code': 'CD6B_LEGACY',
        'is_required': True,
        'display_order': 10,
    }
    v2 = cp.build_package_manifest(
        package_code='acme.cd6b.legacy', publisher='acme', version='1.0.1',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6B_LEGACY', name='基线')],
            [legacy_scope], [legacy_group])])
    plan_v2 = svc.plan_import(v2, tenant_id=101)
    legacy_items = [
        item for item in plan_v2['config_plan']['preview']['items']
        if item['entity'] in ('attribute_scope', 'item_group_attributes')]
    assert len(legacy_items) == 2
    assert all(
        item.get('note') == 'legacy_reference' for item in legacy_items)

    applied_v2 = svc.apply_import(
        v2, tenant_id=101, approval_env=approval)
    assert applied_v2['applied'] is True
    assert applied_v2['write_count'] == 2
    assert db.conn.execute(
        "SELECT attribute_code FROM attribute_scopes WHERE tenant_id = 101 "
        "AND attribute_id = ? AND scope_type = 'object' AND scope_ref = 'party'",
        (def_id,)).fetchone()[0] == 'CD6B_LEGACY'
    assert db.conn.execute(
        "SELECT item_group_code FROM item_group_attributes "
        "WHERE tenant_id = 101 AND item_group_id = ? "
        "AND attribute_code = 'CD6B_LEGACY'", (group_id,)).fetchone()[0] == (
            'CD6B_LEG')

    # 旧格式重复导入：通过旧键匹配既有行，全部 skip 且仍带 legacy_reference 提示
    v3 = cp.build_package_manifest(
        package_code='acme.cd6b.legacy', publisher='acme', version='1.0.2',
        scope='*', components=[_attribute_component(
            [_attribute_definition_row(code='CD6B_LEGACY', name='基线')],
            [legacy_scope], [legacy_group])])
    plan_v3 = svc.plan_import(v3, tenant_id=101)
    assert plan_v3['disposition_counts'] == {'skip': 3}
    legacy_items_v3 = [
        item for item in plan_v3['config_plan']['preview']['items']
        if item['entity'] in ('attribute_scope', 'item_group_attributes')]
    assert len(legacy_items_v3) == 2
    assert all(
        item.get('note') == 'legacy_reference' for item in legacy_items_v3)
    applied_v3 = svc.apply_import(
        v3, tenant_id=101, approval_env=approval)
    assert applied_v3['applied'] is True
    assert applied_v3['write_count'] == 0


def _decision_table_row(code='cd4_limit_table', **overrides):
    row = {
        'code': code,
        'name': 'CD4 费用限额表',
        'object_id': 'contract_obligation',
        'decision_type': 'validation',
        'hit_policy': 'first',
        'status': 'active',
        'version': 'v1',
        'description': 'CD-5 适配器测试',
    }
    row.update(overrides)
    return row


def _decision_entries(table_id, count=2):
    rows = [
        {
            'table_id': table_id,
            'seq': 1,
            'condition_json': {
                'field': 'amount', 'op': '>=', 'value': 100},
            'output_json': {
                'severity': 'error', 'message': '超过限额',
                'disposition': 'block', 'code': 'LIMIT_V1'},
            'is_enabled': True,
        },
    ]
    if count > 1:
        rows.append({
            'table_id': table_id,
            'seq': 2,
            'condition_json': {
                'field': 'amount', 'op': '<', 'value': 100},
            'output_json': {
                'severity': 'info', 'message': '限额内', 'code': 'LIMIT_V0'},
            'is_enabled': True,
        })
    return rows


def test_rule_model_adapter_aggregates_entries_and_round_trips(db):
    svc = RulePackageDeliveryService(db.ds)
    first = cp.build_package_manifest(
        package_code='acme.cd5.model', publisher='acme', version='1.0.0',
        scope='*', components=[
            cp.seal_component(
                'rule_model', 'models', {
                    'decision_table': [_decision_table_row()],
                    'decision_table_entry': _decision_entries(999999),
                    'decision_definition': [{
                        'key': 'cd4.expense_limit',
                        'name': '费用限额命名决策',
                        'source_kind': 'decision_table',
                        'source_table_code': 'cd4_limit_table',
                        'status': 'active',
                        'version': 'v1',
                        'description': '命名决策测试',
                    }],
                    'rule_custom_field': [{
                        'object_id': 'sales_order',
                        'field_id': 'cf_cd4_flag',
                        'label': 'CD4 自定义标志',
                        'description': '自定义字段测试',
                        'data_type': 'string',
                        'is_nullable': True,
                        'status': 'active',
                        'previous_ids': [],
                    }],
                }),
        ])
    plan = svc.plan_import(first, tenant_id=101)
    assert plan['disposition_counts'] == {'insert': 5}
    applied = svc.apply_import(
        first, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert applied['applied'] is True
    assert applied['component_results'][0]['result'] == 'applied'
    table_id = db.conn.execute(
        "SELECT id FROM decision_tables WHERE tenant_id = 101 "
        "AND code = 'cd4_limit_table' AND status = 'active'").fetchone()[0]
    assert _count(
        db,
        'SELECT COUNT(*) FROM decision_table_entries WHERE table_id = ? '
        'AND tenant_id = 101', (table_id,)) == 2
    assert db.conn.execute(
        "SELECT depends_on_key FROM decision_dependencies "
        "WHERE decision_id = (SELECT id FROM decision_definitions "
        "WHERE tenant_id = 101 AND key = 'cd4.expense_limit' "
        "AND status = 'active')").fetchall() == []
    assert _count(
        db,
        "SELECT COUNT(*) FROM rule_custom_fields WHERE tenant_id = 101 "
        "AND object_id = 'sales_order' AND field_id = 'cf_cd4_flag' "
        "AND status = 'active'") == 1

    exported = svc.export_package(
        package_code='acme.cd5.model.export', publisher='acme',
        version='1.0.0', scope='*', tenant_id=101,
        component_kinds=['rule_model'])
    counts = {(item['entity'], item['rows'])
              for item in exported['components']}
    assert counts == {
        ('decision_table', 1),
        ('decision_table_entry', 2),
        ('decision_definition', 1),
        ('rule_custom_field', 1),
    }
    verified = cp.verify_package_zip(
        base64.b64decode(exported['zip_base64']))
    round_trip = svc.apply_import(
        verified, tenant_id=103,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert round_trip['applied'] is True
    new_table_id = db.conn.execute(
        "SELECT id FROM decision_tables WHERE tenant_id = 103 "
        "AND code = 'cd4_limit_table' AND status = 'active'").fetchone()[0]
    assert new_table_id != table_id
    assert _count(
        db,
        'SELECT COUNT(*) FROM decision_table_entries WHERE table_id = ? '
        'AND tenant_id = 103', (new_table_id,)) == 2
    assert _count(
        db,
        "SELECT COUNT(*) FROM decision_definitions WHERE tenant_id = 103 "
        "AND key = 'cd4.expense_limit' AND status = 'active'") == 1
    assert _count(
        db,
        "SELECT COUNT(*) FROM rule_custom_fields WHERE tenant_id = 103 "
        "AND object_id = 'sales_order' AND field_id = 'cf_cd4_flag' "
        "AND status = 'active'") == 1

    bad_table = cp.build_package_manifest(
        package_code='acme.cd5.model', publisher='acme', version='1.0.1',
        scope='*', components=[
            cp.seal_component(
                'rule_model', 'models', {
                    'decision_table': [_decision_table_row(
                        code='cd4_bad_table', decision_type='unknown')],
                    'decision_table_entry': _decision_entries(888888, 1),
                }),
        ])
    failed = svc.apply_import(
        bad_table, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert failed['ledger']['status'] == 'failed'
    assert failed['component_results'][0]['code'] == (
        PACKAGE_COMPONENT_VALIDATION_FAILED)
    assert _count(
        db,
        "SELECT COUNT(*) FROM decision_tables WHERE tenant_id = 101 "
        "AND code = 'cd4_bad_table'") == 0


def test_rule_model_variant_adapter_publishes_after_targets(db):
    svc = RulePackageDeliveryService(db.ds)
    base = cp.build_package_manifest(
        package_code='acme.cd5.base', publisher='acme', version='1.0.0',
        scope='*', components=[
            cp.seal_component(
                'rule_model', 'models', {
                    'decision_table': [_decision_table_row('cd4_base_table')],
                    'decision_table_entry': _decision_entries(777777, 1),
                })])
    svc.apply_import(
        base, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    variant_manifest = cp.build_package_manifest(
        package_code='acme.cd5.variant', publisher='acme', version='1.0.0',
        scope='*', components=[
            cp.seal_component(
                'rule_model', 'models', {
                    'decision_table': [_decision_table_row(
                        'cd4_variant_table')],
                    'decision_table_entry': _decision_entries(666666, 1),
                    'decision_variant': [{
                        'code': 'cd4_variant_org',
                        'name': '组织变体',
                        'target_type': 'decision_table',
                        'base_key': 'cd4_base_table',
                        'variant_key': 'cd4_variant_table',
                        'scope_org_id': '10',
                        'priority': 0,
                        'status': 'active',
                        'version': 'v1',
                    }],
                })])
    result = svc.apply_import(
        variant_manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert result['applied'] is True
    assert _count(
        db,
        "SELECT COUNT(*) FROM decision_variants WHERE tenant_id = 101 "
        "AND code = 'cd4_variant_org' AND status = 'active'") == 1


def _doc_lookup_row(code='doc_type_map', source='SO', target='PUSH',
                    **overrides):
    row = {
        'lookup_code': code,
        'source_value': source,
        'target_value': target,
        'description': '',
        'is_active': 1,
    }
    row.update(overrides)
    return row


def test_doc_lookup_rule_component_applies_lookup_before_rule_and_round_trips(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = cp.build_package_manifest(
        package_code='acme.cd4.lookup', publisher='acme', version='1.0.0',
        scope='*', components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': [_type_row()]}),
            cp.seal_component(
                'doc_conversion', 'docs', {
                    'doc_flow_lookup': [
                        _doc_lookup_row(),
                        _doc_lookup_row(source='BOX', target='', is_active=0),
                    ],
                    'doc_flow_rule': [_doc_rule(
                        lookup_ref={'source_doc_type': 'doc_type_map'})],
                }),
        ])
    plan = svc.plan_import(manifest, tenant_id=101)
    items = plan['config_plan']['preview']['items']
    # preview 按 (component, entity, key) 稳定排序；doc_conversion 内 lookup 先于 rule
    assert [item['entity'] for item in items] == [
        'doc_flow_lookup', 'doc_flow_lookup', 'doc_flow_rule',
        'type_definition']
    assert plan['disposition_counts'] == {'insert': 4}

    applied = svc.apply_import(
        manifest, tenant_id=101,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert applied['applied'] is True
    # lookup 先于 rule 写入，rule 的 lookup_ref 校验能命中同事务新码表
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_lookup WHERE tenant_id = 101 "
        "AND lookup_code = 'doc_type_map' AND source_value = 'SO' "
        "AND target_value = 'PUSH'") == 1
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 101 "
        "AND rule_id = 'cd4_shipment_to_issue'") == 1
    # 不会跨租户传播：其他租户无该码表行
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_lookup WHERE tenant_id = 102") == 0

    exported = svc.export_package(
        package_code='acme.cd4.lookup.export', publisher='acme',
        version='1.0.0', scope='*', tenant_id=101)
    assert {
        (item['entity'], item['rows']) for item in exported['components']
    } == {('type_definition', 1), ('doc_flow_lookup', 2),
          ('doc_flow_rule', 1)}
    verified = cp.verify_package_zip(base64.b64decode(exported['zip_base64']))
    by_kind = {component['kind']: component
               for component in verified['components']}
    payload = by_kind['doc_conversion']['payload']
    assert list(payload.keys()) == ['doc_flow_lookup', 'doc_flow_rule']
    assert payload['doc_flow_lookup'][0]['lookup_code'] == 'doc_type_map'

    replayed = svc.apply_import(
        verified, tenant_id=104,
        approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
    assert replayed['applied'] is True
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_lookup WHERE tenant_id = 104 "
        "AND lookup_code = 'doc_type_map' AND target_value = 'PUSH'") == 1
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 104 "
        "AND rule_id = 'cd4_shipment_to_issue'") == 1
    # 租户屏蔽行（is_active=0）随包往返保留
    masked_row = db.conn.execute(
        "SELECT is_active FROM doc_flow_lookup WHERE tenant_id = 104 "
        "AND lookup_code = 'doc_type_map' AND source_value = 'BOX'").fetchone()
    assert masked_row is not None
    assert not masked_row[0]


def test_doc_rule_referencing_missing_lookup_rejected_at_plan(db):
    svc = RulePackageDeliveryService(db.ds)
    manifest = cp.build_package_manifest(
        package_code='acme.cd4.lookup.bad', publisher='acme', version='1.0.0',
        scope='*', components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': [_type_row()]}),
            cp.seal_component(
                'doc_conversion', 'docs', {
                    'doc_flow_rule': [_doc_rule(
                        lookup_ref={'source_doc_type': 'missing_map'})],
                }),
        ])
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(manifest, tenant_id=101)
    assert exc_info.value.code == PACKAGE_COMPONENT_VALIDATION_FAILED
    assert 'missing_map' in exc_info.value.message
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 101") == 0
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0


def test_doc_rule_hook_reference_fail_closed_and_registered_ok(db):
    """[L25 S5-03] 包只携带 hook ID：缺注册项 plan fail-closed；已注册可 apply。"""
    from meta.core.doc_flow_runtime_hooks import (
        register_runtime_hook, unregister_runtime_hook,
    )

    svc = RulePackageDeliveryService(db.ds)
    missing_manifest = cp.build_package_manifest(
        package_code='acme.cd4.hook.bad', publisher='acme', version='1.0.0',
        scope='*', components=[
            cp.seal_component(
                'type_dictionary', 'types', {'type_definition': [_type_row()]}),
            cp.seal_component(
                'doc_conversion', 'docs', {
                    'doc_flow_rule': [_doc_rule(
                        rule_id='cd4_hook_missing',
                        check_hook='s5.pkg.missing.hook')],
                }),
        ])
    with pytest.raises(PackageDeliveryError) as exc_info:
        svc.plan_import(missing_manifest, tenant_id=101)
    assert exc_info.value.code == PACKAGE_COMPONENT_VALIDATION_FAILED
    assert 's5.pkg.missing.hook' in exc_info.value.message
    assert _count(
        db,
        "SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 101") == 0
    assert _count(db, 'SELECT COUNT(*) FROM package_deployments') == 0

    ext_id = 's5.pkg.check.ok'
    register_runtime_hook(
        ext_id, stage='check',
        fn=lambda ctx: {'allowed': True, 'issues': []})
    try:
        ok_manifest = cp.build_package_manifest(
            package_code='acme.cd4.hook.ok', publisher='acme', version='1.0.0',
            scope='*', components=[
                cp.seal_component(
                    'type_dictionary', 'types',
                    {'type_definition': [_type_row()]}),
                cp.seal_component(
                    'doc_conversion', 'docs', {
                        'doc_flow_rule': [_doc_rule(
                            rule_id='cd4_hook_ok', check_hook=ext_id)],
                    }),
            ])
        plan = svc.plan_import(ok_manifest, tenant_id=101)
        assert plan['disposition_counts'] == {'insert': 2}
        applied = svc.apply_import(
            ok_manifest, tenant_id=101,
            approval_env={'APPROVED_PACKAGE_INSTALL': '1'})
        assert applied['applied'] is True
        assert _count(
            db,
            "SELECT COUNT(*) FROM doc_flow_rule WHERE tenant_id = 101 "
            "AND rule_id = 'cd4_hook_ok' AND check_hook = '%s'" % ext_id) == 1
    finally:
        unregister_runtime_hook(ext_id)


# --- P2 PG 兼容（批 52）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
