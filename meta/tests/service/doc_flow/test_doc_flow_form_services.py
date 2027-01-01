# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 最小迁移夹具内联 doc_flow_rule DDL（AUTOINCREMENT）经 new_compat_conn 兼容层翻译到 PG。
"""[L25 S7-01 / S7-05] 规则 additive 字段 + 有序表单服务（set_value/set_expr/round_decimal）。"""
from __future__ import annotations

import pytest

from meta.core.doc_conversion_contract import (
    normalize_rule_declaration, rule_content_hash, validate_rule_definition,
)
from meta.core.doc_flow_derive_engine import DocFlowDeriveError
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table, upsert_rules
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType, MetaField, MetaObject
from meta.core.models_annotations import UIAnnotation
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit

SOURCE_BO = 's7_order_line'
TARGET_BO = 's7_inventory_txn'
BO_IDS = (SOURCE_BO, TARGET_BO)


def _field(fid, ftype, **kw):
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _metas():
    source = MetaObject(
        id=SOURCE_BO, name='S7 订单行', table_name='s7_order_lines',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('order_no', FieldType.STRING),
            _field('quantity', FieldType.FLOAT, required=True),
        ])
    target = MetaObject(
        id=TARGET_BO, name='S7 出库行', table_name='s7_inventory_txns',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('qty', FieldType.FLOAT),
            _field('unit_price', FieldType.FLOAT),
            _field('amount', FieldType.FLOAT),
            _field('note', FieldType.STRING),
            _field('locked', FieldType.STRING,
                   ui=UIAnnotation(readonly=True)),
        ])
    return source, target


@pytest.fixture(autouse=True)
def _fixture_tables_system_scope():
    """夹具临时表 s7_order_lines/s7_inventory_txns 不在租户分类表内，PG 严格守卫下走系统作用域。"""
    from meta.core import db_backends as _db
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() == _db.BACKEND_SQLITE:
        yield
        return
    from meta.core.tenant_context import system_scope
    with system_scope('test-doc-flow-form-services-fixture'):
        yield


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    from meta.core.datasource import _clear_data_source_cache_for_testing
    monkeypatch.setenv('SQLITE_DB_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('APP_DB_ROUTING', raising=False)
    monkeypatch.delenv('ENABLED_APPS', raising=False)
    _clear_data_source_cache_for_testing()
    yield
    from meta.core.models import registry
    for bo_id in BO_IDS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture
def env():
    app_ds, platform_ds = _tds.new_compat_conn(), _tds.new_compat_conn()
    from meta.core.models import registry
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import invalidate_cache

    metas = _metas()
    for meta in metas:
        registry.register(meta)
    invalidate_cache()
    sync_schema_from_meta(app_ds, list(metas))
    ensure_doc_flow_edge_tables(app_ds)
    ensure_doc_flow_rule_table(platform_ds)
    return app_ds, platform_ds


def _rule(platform_ds, rule_id='s7-rule', **overrides):
    rule = {
        'rule_id': rule_id, 'source_bo': SOURCE_BO, 'target_bo': TARGET_BO,
        'source_qty_field': 'quantity', 'target_qty_field': 'qty',
        'pool': 'billing',
    }
    rule.update(overrides)
    upsert_rules(platform_ds, [rule])
    return rule_id


def _source(app_ds, row_id=1, qty=10):
    app_ds.insert('s7_order_lines', {
        'id': row_id, 'order_no': 'SO-%d' % row_id, 'quantity': qty})


def _derive(app_ds, platform_ds, rule_id, source_id=1, qty=10):
    from meta.core.doc_flow_batch_engine import derive_batch
    return derive_batch(
        app_ds, platform_ds, rule_id,
        [{'source_id': source_id, 'source_item': '', 'quantity': qty}])


def test_s7_additive_fields_store_roundtrip_and_normalize(env):
    _, platform_ds = env
    payload = {
        'selection_conditions': {'select': 'source.quantity > 0',
                                 'append': ''},
        'sort_by': [{'field': 'order_no', 'direction': 'asc'}],
        'aggregation': {'amount': {'op': 'sum', 'source_field': 'amount'}},
        'form_services': [{'service': 'set_value',
                           'params': {'field': 'note', 'value': 'ok'}}],
        'base_version': 'v3',
        'base_hash': 'abc123',
    }
    _rule(platform_ds, 's7-fields', **payload)
    stored = _get_rule(platform_ds, 's7-fields')
    for key, value in payload.items():
        assert stored[key] == value
    normalized = normalize_rule_declaration({'rule_id': 'x'})
    assert normalized['selection_conditions'] == {}
    assert normalized['sort_by'] == []
    assert normalized['aggregation'] == {}
    assert normalized['form_services'] == []
    assert normalized['base_version'] == ''
    assert normalized['base_hash'] == ''
    assert rule_content_hash({'rule_id': 'x', 'sort_by': payload['sort_by']}) \
        != rule_content_hash({'rule_id': 'x'})
    # 未传新字段的旧规则仍可读写（兼容）
    assert stored['base_hash'] == 'abc123'


def _get_rule(ds, rule_id):
    from meta.core.rule_provider import get_doc_flow_rule
    return get_doc_flow_rule(ds, rule_id)


def test_v676_migration_verify_and_idempotent(tmp_path):
    from meta.migrations import v676__doc_flow_rule_s7_fields as v676
    conn = _tds.new_compat_conn('v676.db', tmp_path=tmp_path)
    conn.execute('CREATE TABLE doc_flow_rule (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT)')
    conn.commit()
    assert v676.migrate_conn(conn) is True
    assert v676.verify_conn(conn) is True
    assert v676.migrate_conn(conn) is True
    assert v676.verify_conn(conn) is True
    assert v676.rollback_conn(conn) is True


def test_form_services_ordered_execution_and_simulate(env, monkeypatch):
    from meta.services.doc_flow_service import DocFlowService

    app_ds, platform_ds = env
    _rule(platform_ds, form_services=[
        {'service': 'set_value',
         'params': {'field': 'unit_price', 'value': 3.4567}},
        {'service': 'set_expr',
         'params': {'field': 'amount',
                    'expr': 'target.qty * target.unit_price'}},
        {'service': 'round_decimal',
         'params': {'field': 'amount', 'digits': 2}},
        {'service': 'set_value', 'enabled': False,
         'params': {'field': 'note', 'value': 'SKIPPED'}},
    ])
    _source(app_ds, 1, 10)

    batch = _derive(app_ds, platform_ds, 's7-rule', 1, 10)
    assert batch.total_edges == 1
    res = batch.results[0]
    assert [f['service'] for f in res.forms] == [
        'set_value', 'set_expr', 'round_decimal', 'set_value']
    assert res.forms[0]['after'] == pytest.approx(3.4567)
    assert res.forms[1]['after'] == pytest.approx(34.567)
    assert res.forms[2]['after'] == pytest.approx(34.57)
    assert res.forms[3]['skipped'] is True
    from meta.core.meta_repository import MetaRepository
    row = MetaRepository(app_ds, TARGET_BO).query(
        'id = ?', (res.target_id,), limit=1)[0]
    assert row['qty'] == pytest.approx(10.0)
    assert row['unit_price'] == pytest.approx(3.4567)
    assert row['amount'] == pytest.approx(34.57)
    assert row['note'] is None

    # simulate：同一映射/表单服务管线，返回逐步骤前后变化且零写入
    monkeypatch.setattr(
        'meta.core.doc_conversion_contract.validate_rule_definition',
        lambda *a, **kw: [])
    service = DocFlowService(app_ds, platform_ds)
    before = len(MetaRepository(app_ds, TARGET_BO).query())
    sim = service.simulate({'rule_id': 's7-rule',
                            'sources': [{'source_id': 1, 'quantity': 10}]})
    assert sim['writes'] == 0
    preview = sim['previews'][0]
    assert preview['fields']['amount'] == pytest.approx(34.57)
    assert [s['service'] for s in preview['forms']] == [
        'set_value', 'set_expr', 'round_decimal', 'set_value']
    after = len(MetaRepository(app_ds, TARGET_BO).query())
    assert after == before


def test_form_services_failure_rolls_back(env):
    app_ds, platform_ds = env
    _source(app_ds, 1, 10)
    cases = (
        ('bad-field', [{'service': 'set_value',
                        'params': {'field': 'no_such', 'value': 1}}],
         'DOC_FLOW_FORM_SERVICE_FIELD'),
        ('bad-type', [{'service': 'set_value',
                       'params': {'field': 'qty', 'value': 'abc'}}],
         'DOC_FLOW_FORM_SERVICE_FIELD'),
        ('readonly', [{'service': 'set_value',
                       'params': {'field': 'locked', 'value': 'x'}}],
         'DOC_FLOW_FORM_SERVICE_FIELD'),
        ('expr-error', [{'service': 'set_expr',
                         'params': {'field': 'amount',
                                    'expr': 'target.qty / 0'}}],
         'DOC_FLOW_FORM_SERVICE_ERROR'),
        ('unknown', [{'service': 'tenant_script',
                      'params': {}}],
         'DOC_FLOW_FORM_SERVICE_UNKNOWN'),
    )
    from meta.core.meta_repository import MetaRepository
    for rule_id, services, expected in cases:
        _rule(platform_ds, rule_id, form_services=services)
        with pytest.raises(DocFlowDeriveError) as exc:
            _derive(app_ds, platform_ds, rule_id, 1, 10)
        assert exc.value.code == expected
        assert len(MetaRepository(app_ds, TARGET_BO).query()) == 0


def test_form_services_contract_validation():
    def _base(**overrides):
        rule = {
            'rule_id': 's7-form-contract',
            'source_bo': 'shipment_line',
            'target_bo': 'inventory_transaction',
            'source_qty_field': 'qty',
            'target_qty_field': 'qty',
            'pool': 'inventory_issue',
            'form_services': [{
                'service': 'set_value',
                'params': {'field': 'qty', 'value': 1},
            }],
        }
        rule.update(overrides)
        return rule

    assert validate_rule_definition(_base()) == []

    def _codes(rule):
        return {i['code'] for i in validate_rule_definition(rule)}

    assert 'DOC_FLOW_FORM_SERVICE_UNKNOWN' in _codes(_base(form_services=[
        {'service': 'run_script', 'params': {}}]))
    assert 'DOC_FLOW_FORM_SERVICE_PARAMS' in _codes(_base(form_services=[
        {'service': 'round_decimal',
         'params': {'field': 'qty', 'digits': 9}}]))
    assert 'DOC_FLOW_FORM_SERVICE_FIELD' in _codes(_base(form_services=[
        {'service': 'set_value',
         'params': {'field': 'no_such_field', 'value': 1}}]))
    assert 'DOC_FLOW_FORM_SERVICE_PARAMS' in _codes(_base(form_services=[
        {'service': 'set_expr',
         'params': {'field': 'qty', 'expr': 'os.system("x")'}}]))
    # 同字段 round_decimal 出现在 set_value 之前：顺序冲突拒绝
    assert 'DOC_FLOW_FORM_SERVICE_PARAMS' in _codes(_base(form_services=[
        {'service': 'round_decimal',
         'params': {'field': 'qty', 'digits': 2}},
        {'service': 'set_value',
         'params': {'field': 'qty', 'value': 1}},
    ]))
