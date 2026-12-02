# -*- coding: utf-8 -*-
"""T0-1：文档抽取常量冻结 + 数据类型契约。"""

import pytest

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.types import (
    ParsedField,
    ParseResult,
    PrecheckResult,
)


def _assert_unique(name, values):
    assert len(values) == len(set(values)), '%s 存在重复值: %r' % (name, values)


def test_enum_values_unique():
    for name in (
        'DOC_TYPES', 'CHANNELS', 'STATUSES', 'DISPOSITIONS', 'VERIFY_STATUSES',
        'VERIFY_CHANNELS', 'DEDUCTION_STATUSES', 'VALUE_TYPES', 'DOC_SUBTYPES',
        'SUPPORTED_JURISDICTIONS', 'SUPPORTED_DOCUMENT_STANDARDS',
        'ERROR_CODES', 'RETRYABLE_ERROR_CODES', 'HEADER_FIELD_KEYS',
        'LINE_FIELD_KEYS',
    ):
        _assert_unique(name, getattr(C, name))


def test_enum_sets_match_yaml_contract():
    assert set(C.STATUSES) == {
        'queued', 'running', 'succeeded', 'failed', 'cancelled', 'skipped'}
    assert set(C.DISPOSITIONS) == {
        'pending', 'ap_draft', 'expense', 'excluded', 'unsupported'}
    assert set(C.VERIFY_STATUSES) == {
        'unverified', 'verified', 'mismatch', 'voided', 'error'}
    assert set(C.DEDUCTION_STATUSES) == {
        'none', 'pre_selected', 'selected', 'not_deductible'}
    assert set(C.CHANNELS) == {'xml', 'ofd', 'pdf_text', 'ocr'}
    assert set(C.VALUE_TYPES) == {'string', 'number', 'date', 'code'}


def test_active_statuses_match_dedup_index():
    """uq_extraction_dedup 的 WHERE 条件必须是这三个状态。"""
    assert C.ACTIVE_STATUSES == ('queued', 'running', 'succeeded')
    assert set(C.ACTIVE_STATUSES) <= set(C.STATUSES)
    assert set(C.FINAL_STATUSES) | set(C.ACTIVE_STATUSES) == set(C.STATUSES)


def test_error_codes_and_retry_policy():
    assert set(C.RETRYABLE_ERROR_CODES) <= set(C.ERROR_CODES)
    assert set(C.RETRYABLE_ERROR_CODES) == {
        'extraction_timeout', 'extraction_engine_crash'}
    assert C.ERROR_RED_INVOICE_MANUAL_FLOW in C.ERROR_CODES
    assert C.MAX_ATTEMPTS == 3


def test_field_keys_disjoint_and_complete():
    assert set(C.HEADER_FIELD_KEYS).isdisjoint(C.LINE_FIELD_KEYS)
    assert set(C.FIELD_KEYS) == set(C.HEADER_FIELD_KEYS) | set(C.LINE_FIELD_KEYS)
    # 置信度权重涉及的头字段必须都在字段字典内
    assert set(C.CONFIDENCE_WEIGHTS) <= set(C.HEADER_FIELD_KEYS)
    for key in ('supplier_invoice_no', 'supplier_tax_no', 'gross_amount',
                'invoice_date', 'currency'):
        assert key in C.HEADER_FIELD_KEYS


def test_confidence_weights_sum_to_one():
    assert pytest.approx(sum(C.CONFIDENCE_WEIGHTS.values())) == 1.0
    assert C.CONFIDENCE_HIGH > C.CONFIDENCE_REVIEW > 0
    assert set(C.CONFIDENCE_BY_CHANNEL) == set(C.CHANNELS)


def test_type_code_mapping():
    assert (C.DOCUMENT_CATEGORY_TO_TYPE_CODE[C.DOCUMENT_CATEGORY_INVOICE]
            == 'VENDOR_INVOICE')
    assert (C.DOCUMENT_CATEGORY_TO_TYPE_CODE[C.DOCUMENT_CATEGORY_CREDIT_MEMO]
            == 'VENDOR_CREDIT_MEMO')
    assert set(C.TYPE_CODE_DIRECTION) == set(
        C.DOCUMENT_CATEGORY_TO_TYPE_CODE.values())
    assert C.TYPE_CODE_DIRECTION['VENDOR_INVOICE'] == 1
    assert C.TYPE_CODE_DIRECTION['VENDOR_CREDIT_MEMO'] == -1


def test_p1_whitelist_only_cn_vat_invoices():
    assert C.SUPPORTED_DOC_SUBTYPES == C.DOC_SUBTYPES
    assert C.SUPPORTED_JURISDICTIONS == ('CN',)
    assert set(C.SUPPORTED_DOCUMENT_STANDARDS) == {'CN_DIGITAL', 'CN_PAPER'}


def test_parsed_field_defaults():
    f = ParsedField(key='gross_amount', value='113.00',
                    value_type=C.VALUE_TYPE_NUMBER, confidence=0.95)
    assert f.line_no == 0
    assert f.is_inferred is False
    assert f.bbox is None
    data = f.to_dict()
    assert data['key'] == 'gross_amount'
    assert data['value_type'] == 'number'


def test_parse_result_serializes_fields():
    result = ParseResult(
        channel=C.CHANNEL_XML,
        engine='xml_cn',
        engine_version='1.0',
        fields=[ParsedField(key='currency', value='CNY')],
        warnings=['fields_missing:remarks'],
        page_count=1,
    )
    data = result.to_dict()
    assert data['doc_type'] == 'vendor_invoice'
    assert data['jurisdiction'] == 'CN'
    assert data['fields'][0]['key'] == 'currency'
    assert data['warnings'] == ['fields_missing:remarks']


def test_precheck_result_to_dict():
    result = PrecheckResult(ok=False, code=C.ERROR_RED_INVOICE_MANUAL_FLOW,
                            message='红字票请走原红字流程',
                            details={'doc_subtype': 'digital_special'})
    data = result.to_dict()
    assert data['ok'] is False
    assert data['code'] == 'red_invoice_manual_flow'
    assert data['details']['doc_subtype'] == 'digital_special'