# -*- coding: utf-8 -*-
"""B3 单据画像与取号规则守卫（spec-domain-rule-config-completion-2026-12-15 §5）。

覆盖：
  1. 7 个 document.number_field 对象已声明 document.numbering / seeds.numbering，
     且 allocate_for 能按声明格式取号；
  2. 7 个明确不取号对象保持 document.number_field 为空；
  3. 5 个重复声明对象已删除顶层 numbering，lint_numbering 0 violation、baseline 空；
  4. 顶层 numbering 与 seeds.numbering 的 date_field / 序列前缀一致；
  5. 16 个业务单据补齐 document 画像，且引用字段真实存在；
  6. 4 个日志/投影对象不补 document 画像。
"""

import re
from pathlib import Path

import yaml

from meta.core.models import registry
from meta.core.tenant_context import tenant_scope
from meta.core.yaml_loader import parse_meta_object
from meta.migrations.v580__numbering_sequences_b3 import NUMBER_SEQUENCES
from meta.services.document_number_service import (
    CUSTOM_NUMBERING_REGISTRY,
    DocumentNumberService,
    _read_numbering,
    resolve_document_numbering,
)
from meta.migrations.v583__numbering_sequences_b11 import NUMBER_SEQUENCES as WAVE_SEQUENCES
from meta.tests.document_number_doubles import build_numbering_ds
from meta.tools.lint_metamodel import NUMBERING_OVERLAP_BASELINE, lint_numbering

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'

BOUND_OBJECTS = (
    'engineering_change', 'fulfillment_order', 'payslip', 'requisition',
    'service_request', 'supplier_form_response', 'work_order',
)

NO_NUMBERING_OBJECTS = (
    'change_request', 'grir_accrual_run', 'inventory_lock', 'rebate_accrual',
    'rebate_accrual_calendar', 'rebate_settlement_calendar', 'rebate_settlement_run',
)

DEDUP_OBJECTS = (
    'consignment_consumption', 'consignment_settlement',
    'customer_consignment_consumption', 'freight_order', 'transfer_shipment',
)

CONSISTENT_OBJECTS = (
    'candidate', 'customer_consignment_consumption', 'inventory_issue',
    'job_application', 'kb_article', 'offer', 'purchase_order',
    'recruiting_requisition', 'sales_order', 'sales_quotation', 'transfer_order',
)

DOCUMENT_OBJECTS = (
    'delivery', 'signature_request', 'transport_appointment', 'transport_handover',
    'wave', 'warehouse_task', 'production_task', 'asset_task',
    'equipment_installation', 'work_plan_forecast', 'supplier_response',
    'task_group', 'task_exception', 'demand_allocation', 'inventory_reservation',
    'project_structure_baseline',
)

LOG_OBJECTS = (
    'hu_transaction', 'kb_article', 'measurement_record', 'workflow_run',
)

ALLOCATION_CASES = (
    ('engineering_change', {'change_no': None, 'created_at': '2026-12-15 10:00:00'},
     r'^EC-202612-\d{4}$'),
    ('fulfillment_order', {'fulfillment_no': None, 'planned_date': '2026-12-15'},
     r'^FO-202612-\d{3}$'),
    ('payslip', {'period_code': None, 'period_start': '2026-12-01 00:00:00'},
     r'^PS-202612-\d{6}$'),
    ('requisition', {'requisition_no': None, 'created_at': '2026-12-15 10:00:00'},
     r'^RQ-20261215-\d{6}$'),
    ('service_request', {'request_no': None, 'created_at': '2026-12-15 10:00:00'},
     r'^SR-20261215-\d{6}$'),
    ('supplier_form_response', {'response_no': None, 'created_at': '2026-12-15 10:00:00'},
     r'^SFR-202612-\d{6}$'),
    ('work_order', {'work_order_no': None, 'opened_at': '2026-12-15 10:00:00'},
     r'^WO-202612-\d{4}$'),
)


def _raw(object_id):
    path = SCHEMA_DIR / ('%s.yaml' % object_id)
    with path.open(encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def test_bound_objects_declare_document_numbering():
    for object_id in BOUND_OBJECTS:
        data = _raw(object_id)
        document = data.get('document') or {}
        assert document.get('number_field'), object_id
        numbering = document.get('numbering') or {}
        for key in ('code', 'pattern', 'date_field', 'fallback_sequence_code'):
            assert numbering.get(key), '%s 缺 document.numbering.%s' % (object_id, key)
        assert numbering['fallback_sequence_code'] == numbering['code'], object_id

        seeds = (data.get('seeds') or {}).get('numbering') or {}
        for key in ('code', 'pattern', 'date_field'):
            assert seeds.get(key) == numbering.get(key), \
                '%s seeds.numbering.%s 与 document.numbering 不一致' % (object_id, key)


def test_bound_objects_allocate_through_facade():
    ds = build_numbering_ds(NUMBER_SEQUENCES)
    saved = dict(registry._objects)
    try:
        for object_id, _payload, _pattern in ALLOCATION_CASES:
            registry._objects[object_id] = parse_meta_object(
                _raw(object_id), str(SCHEMA_DIR / ('%s.yaml' % object_id)))
        service = DocumentNumberService(ds)
        with tenant_scope(1):
            for object_id, payload, pattern in ALLOCATION_CASES:
                config = resolve_document_numbering(object_id)
                assert config and config.get('fallback_sequence_code'), object_id
                number = service.allocate_for(object_id, payload, required=True)
                assert number and re.match(pattern, number), (object_id, number, pattern)
    finally:
        registry._objects.clear()
        registry._objects.update(saved)
        ds.conn.close()


def test_non_numbering_objects_keep_number_field_empty():
    for object_id in NO_NUMBERING_OBJECTS:
        document = _raw(object_id).get('document') or {}
        assert not document.get('number_field'), object_id
        assert not document.get('numbering'), object_id


def test_duplicate_top_level_numbering_removed():
    docs = []
    for object_id in DEDUP_OBJECTS:
        data = _raw(object_id)
        assert not data.get('numbering'), '%s 仍有顶层 numbering' % object_id
        assert ((data.get('document') or {}).get('numbering')), object_id
        docs.append(('%s.yaml' % object_id, data))
    violations, _scanned = lint_numbering(docs)
    assert violations == [], violations
    assert NUMBERING_OVERLAP_BASELINE == {}


def test_top_numbering_matches_seeds_numbering():
    for object_id in CONSISTENT_OBJECTS:
        data = _raw(object_id)
        document = data.get('document') or {}
        top = data.get('numbering') or document.get('numbering') or {}
        seeds = (data.get('seeds') or {}).get('numbering') or {}
        assert seeds, object_id
        date_field = top.get('date_field') or document.get('business_date_field')
        if date_field and seeds.get('date_field'):
            assert seeds['date_field'] == date_field, \
                '%s date_field 不一致: %s != %s' % (
                    object_id, seeds.get('date_field'), date_field)
        prefix = top.get('fallback_sequence_code') or top.get('code')
        if prefix:
            pattern = seeds.get('pattern') or ''
            assert pattern.startswith(prefix + '-'), \
                '%s 序列前缀不一致: %s vs %s' % (object_id, pattern, prefix)


def test_business_documents_have_document_profile():
    for object_id in DOCUMENT_OBJECTS:
        data = _raw(object_id)
        document = data.get('document')
        assert isinstance(document, dict) and document, object_id
        field_ids = {f.get('id') for f in (data.get('fields') or []) if isinstance(f, dict)}
        for key in ('number_field', 'business_date_field', 'state_field',
                    'version_field', 'posting_state'):
            value = document.get(key)
            if value:
                assert value in field_ids, '%s document.%s=%s 字段不存在' % (
                    object_id, key, value)
        assert document.get('business_date_field'), object_id
        if document.get('numbering'):
            assert document.get('number_field'), \
                '%s 有 document.numbering 但缺 number_field' % object_id


def test_log_projection_objects_have_no_document_profile():
    for object_id in LOG_OBJECTS:
        assert _raw(object_id).get('document') is None, object_id


# ---- B11：取号单源（spec p2 §5） ----

MIGRATED_NUMBERING_OBJECTS = (
    'contract', 'inspection', 'inspection_plan', 'inventory_issue',
    'purchase_contract', 'purchase_order', 'receipt', 'sales_contract',
    'sales_order', 'sales_quotation', 'transfer_order', 'inventory_reservation',
)

CUSTOM_OBJECTS = (
    'delivery', 'signature_request', 'supplier_response', 'task_group',
    'transport_appointment',
)


def test_b11_top_level_numbering_migrated_into_document():
    for object_id in MIGRATED_NUMBERING_OBJECTS:
        data = _raw(object_id)
        assert 'numbering' not in data, '%s 仍残留顶层 numbering' % object_id
        document = data.get('document') or {}
        assert document.get('number_field'), object_id
        numbering = document.get('numbering')
        assert isinstance(numbering, dict) and numbering, \
            '%s 缺 document.numbering' % object_id
        config = resolve_document_numbering(object_id)
        assert config and config.get('no_field') == document['number_field'], object_id
        assert config.get('date_field') == (
            numbering.get('date_field') or document.get('business_date_field') or ''), object_id


def test_b11_inventory_reservation_numbering_converged():
    data = _raw('inventory_reservation')
    assert 'numbering' not in data
    numbering = data['document']['numbering']
    assert numbering.get('code') == 'RSV'
    assert numbering.get('fallback_sequence_code') == 'RSV'
    assert numbering.get('pattern', '').startswith('RSV-')


def test_b11_custom_numbering_objects_registered():
    for object_id in CUSTOM_OBJECTS:
        assert object_id in CUSTOM_NUMBERING_REGISTRY, object_id
        assert CUSTOM_NUMBERING_REGISTRY[object_id]
        document = _raw(object_id).get('document') or {}
        assert document.get('number_field'), object_id
        # 登记对象不允许再声明 document.numbering（自定义口径，不走门面）
        assert not document.get('numbering'), object_id
    # promotion 的活动编码为人工码，已移除 number_field
    assert not (_raw('promotions').get('document') or {}).get('number_field')


def test_b11_wave_allocates_through_facade():
    ds = build_numbering_ds(NUMBER_SEQUENCES + WAVE_SEQUENCES)
    saved = dict(registry._objects)
    try:
        registry._objects['wave'] = parse_meta_object(
            _raw('wave'), str(SCHEMA_DIR / 'wave.yaml'))
        config = resolve_document_numbering('wave')
        assert config.get('fallback_sequence_code') == 'WAVE_NO'
        service = DocumentNumberService(ds)
        with tenant_scope(1):
            number = service.allocate_for(
                'wave', {'wave_no': None, 'created_at': '2026-12-15 10:00:00'},
                required=True)
        assert re.match(r'^WV-20261215-\d{6}$', number), number
    finally:
        registry._objects.clear()
        registry._objects.update(saved)


def test_b11_read_numbering_uses_document_profile():
    saved = dict(registry._objects)
    try:
        for object_id in ('transfer_shipment', 'sales_order', 'inventory_reservation'):
            registry._objects[object_id] = parse_meta_object(
                _raw(object_id), str(SCHEMA_DIR / ('%s.yaml' % object_id)))
        for object_id in ('transfer_shipment', 'sales_order', 'inventory_reservation'):
            config = _read_numbering(object_id)
            assert config and config.get('no_field'), object_id
    finally:
        registry._objects.clear()
        registry._objects.update(saved)
