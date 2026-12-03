# -*- coding: utf-8 -*-
"""抽取能力化：YAML 枚举 parity + DocumentProfile 加载校验。

口径（plan P1）：
- 附件抽取 YAML 的枚举 options 必须与 constants 一致（防双真源漂移）。
- document_profiles/*.yaml 是能力唯一真源；加载失败必须 fail-fast。
"""

from pathlib import Path

import pytest
import yaml

from meta.services.document_extraction import constants as C
from meta.services.document_extraction import profile as profile_mod
from meta.services.document_extraction.parsers import xml_cn
from meta.services.document_extraction.targets import (
    available,
    get_adapter,
    validate_profiles,
)

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = ROOT / 'meta' / 'schemas' / 'attachment_extraction.yaml'

# YAML 字段 id → constants 枚举元组
ENUM_FIELDS = {
    'doc_type': C.DOC_TYPES,
    'channel': C.CHANNELS,
    'doc_subtype': C.DOC_SUBTYPES,
    'jurisdiction': C.SUPPORTED_JURISDICTIONS,
    'disposition': C.DISPOSITIONS,
    'verify_status': C.VERIFY_STATUSES,
    'verify_channel': C.VERIFY_CHANNELS,
    'deduction_status': C.DEDUCTION_STATUSES,
    'status': C.STATUSES,
}

# 这两个字段当前是自由输入（不枚举展示），允许 YAML 无 options
FIELDS_WITHOUT_OPTIONS = {'doc_subtype', 'jurisdiction'}


def _schema_fields():
    with open(SCHEMA_PATH, 'r', encoding='utf-8') as fp:
        data = yaml.safe_load(fp)
    return {field['id']: field for field in data['fields']}


def test_yaml_enum_options_match_constants():
    fields = _schema_fields()
    missing = []
    for field_id, expected in ENUM_FIELDS.items():
        field = fields.get(field_id)
        assert field is not None, 'YAML 缺少字段 %s' % field_id
        options = (field.get('ui') or {}).get('options') or []
        if not options:
            missing.append(field_id)
            continue
        values = {item['value'] for item in options}
        assert values == set(expected), (
            '字段 %s 枚举漂移：YAML=%r constants=%r'
            % (field_id, sorted(values), sorted(expected)))
    assert set(missing) == FIELDS_WITHOUT_OPTIONS, (
        '未声明 options 的枚举字段发生变化：%r' % sorted(missing))


def test_vendor_invoice_profile_matches_constants():
    prof = profile_mod.get_profile(C.DOC_TYPE_VENDOR_INVOICE)
    assert prof.doc_type == C.DOC_TYPE_VENDOR_INVOICE
    assert set(prof.channels) == set(C.CHANNELS)
    assert set(prof.jurisdictions) <= set(C.SUPPORTED_JURISDICTIONS)
    assert set(prof.subtypes) == set(C.DOC_SUBTYPES)
    assert set(prof.attachment_categories) <= set(
        C.EXTRACTION_ATTACHMENT_CATEGORIES)
    assert set(prof.required_fields) <= set(C.HEADER_FIELD_KEYS)
    # invoice_subtype 由分类器派生，不来自票面标签解析
    assert set(prof.aliases_for('header')) == (
        set(C.HEADER_FIELD_KEYS) - {'invoice_subtype'})
    assert set(prof.aliases_for('line')) == set(C.LINE_FIELD_KEYS)


def test_xml_parser_reads_profile_aliases():
    prof = profile_mod.get_profile(C.DOC_TYPE_VENDOR_INVOICE)
    assert xml_cn.HEADER_ALIASES == prof.aliases_for('header')
    assert xml_cn.LINE_ALIASES == prof.aliases_for('line')
    assert xml_cn.REQUIRED_KEYS == prof.required_fields


def test_profiles_reference_registered_adapters():
    validate_profiles()
    assert 'vendor_invoice_draft' in available()
    prof = profile_mod.get_profile(C.DOC_TYPE_VENDOR_INVOICE)
    assert get_adapter(prof.draft_target.adapter).name == 'vendor_invoice_draft'
    with pytest.raises(ValueError):
        get_adapter('not_registered')


def test_profile_fails_fast_on_unknown_key(tmp_path):
    source = (ROOT / 'meta' / 'config' / 'document_profiles'
              / 'vendor_invoice.yaml')
    data = yaml.safe_load(source.read_text(encoding='utf-8'))
    data['unexpected_key'] = 1
    target = tmp_path / 'broken.yaml'
    target.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
    with pytest.raises(profile_mod.ProfileError):
        profile_mod.load_profile(str(target))


def test_profile_fails_fast_on_bad_value_type(tmp_path):
    source = (ROOT / 'meta' / 'config' / 'document_profiles'
              / 'vendor_invoice.yaml')
    data = yaml.safe_load(source.read_text(encoding='utf-8'))
    data['field_dictionary']['header']['gross_amount']['value_type'] = 'money'
    target = tmp_path / 'broken.yaml'
    target.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
    with pytest.raises(profile_mod.ProfileError):
        profile_mod.load_profile(str(target))