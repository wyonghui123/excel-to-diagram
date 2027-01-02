# -*- coding: utf-8 -*-
"""通用 L0 原语单测：核验码 / 二维码 / payload_schema / 水印 / 盖章端口。

对应规格：spec-hcm-self-service-portal-p1-2026-12-10.md §5.2–§5.4 / §6.1（T3）。
"""
import pytest

from meta.core.tenant_context import tenant_scope

pytestmark = pytest.mark.unit

from meta.core import document_qr
from meta.core import document_verify_code as codes
from meta.core import payload_schema


@pytest.fixture(autouse=True)
def _tenant_context():
    with tenant_scope(1):
        yield


# ------------------------------------------------------------------ 核验码

def test_verify_code_charset_and_length():
    code = codes.new_code()
    assert len(code) == 16
    assert set(code) <= set(codes.ALPHABET)
    assert not set(code) & set('ILOU'), 'Crockford 应排除易混字符 I/L/O/U'


def test_verify_code_normalize_confusables():
    assert codes.normalize(' abcd-efgh ijkl mnop ') == 'ABCDEFGH1JK1MN0P'
    assert codes.normalize('i1l0o') == '11100'


def test_verify_code_is_valid():
    generated = codes.new_code()
    assert codes.is_valid(generated.lower())
    assert codes.is_valid('{0}-{1}'.format(generated[:8], generated[8:]))
    assert not codes.is_valid('U' * 16)
    assert not codes.is_valid('')


# ------------------------------------------------------------------ 二维码

def test_qr_svg_inline_without_external_refs():
    svg = document_qr.svg_for_url('https://example.com/documents/verify/ABCDEFGH12345678')
    assert svg.startswith('<svg')
    assert svg.rstrip().endswith('</svg>')
    assert '<?xml' not in svg
    for marker in ('xlink:href', '<image', 'src='):
        assert marker not in svg


def test_qr_empty_url_returns_empty():
    assert document_qr.svg_for_url('') == ''
    assert document_qr.svg_for_url(None) == ''


# ------------------------------------------------------------------ 表单 schema

_SCHEMA = {
    'version': 1,
    'fields': [
        {'key': 'purpose', 'label': '用途', 'type': 'enum', 'required': True,
         'enum_type': 'cert_purpose', 'allow_other': True,
         'other_key': 'purpose_note'},
        {'key': 'purpose_note', 'label': '用途说明', 'type': 'string',
         'max_length': 8, 'required_when': {'field': 'purpose', 'eq': 'other'}},
        {'key': 'recipient', 'label': '接收单位', 'type': 'string', 'max_length': 8},
        {'key': 'language', 'label': '语言', 'type': 'enum',
         'enum': ['zh', 'en'], 'default': 'zh'},
        {'key': 'holding_id', 'label': '资质', 'type': 'ref'},
    ],
}


def _resolver(enum_type):
    return {'housing_fund', 'visa', 'other'} if enum_type == 'cert_purpose' else []


def test_payload_schema_normalizes_sorts_and_drops_unknown():
    normalized, errors = payload_schema.validate(
        {'language': 'en', 'unknown_key': 'x', 'purpose': 'housing_fund'},
        _SCHEMA, enum_resolver=_resolver)
    assert errors == []
    assert list(normalized) == ['language', 'purpose']
    assert normalized == {'language': 'en', 'purpose': 'housing_fund'}


def test_payload_schema_applies_default_and_required():
    normalized, errors = payload_schema.validate(
        {'purpose': 'visa'}, _SCHEMA, enum_resolver=_resolver)
    assert errors == []
    assert normalized['language'] == 'zh'

    _, errors = payload_schema.validate({}, _SCHEMA, enum_resolver=_resolver)
    assert [(item['field'], item['code']) for item in errors] == [('purpose', 'required')]


def test_payload_schema_required_when_and_enum_domain():
    _, errors = payload_schema.validate(
        {'purpose': 'other'}, _SCHEMA, enum_resolver=_resolver)
    assert [(item['field'], item['code']) for item in errors] == [
        ('purpose_note', 'required')]

    _, errors = payload_schema.validate(
        {'purpose': 'unknown_purpose'}, _SCHEMA, enum_resolver=_resolver)
    assert [(item['field'], item['code']) for item in errors] == [('purpose', 'enum')]


def test_payload_schema_max_length_pattern_and_ref():
    _, errors = payload_schema.validate(
        {'purpose': 'visa', 'purpose_note': '', 'recipient': 'x' * 9},
        _SCHEMA, enum_resolver=_resolver)
    assert [(item['field'], item['code']) for item in errors] == [
        ('recipient', 'max_length')]

    normalized, errors = payload_schema.validate(
        {'purpose': 'visa', 'holding_id': '12'}, _SCHEMA, enum_resolver=_resolver)
    assert errors == [] and normalized['holding_id'] == 12

    _, errors = payload_schema.validate(
        {'purpose': 'visa', 'holding_id': 'abc'}, _SCHEMA, enum_resolver=_resolver)
    assert [(item['field'], item['code']) for item in errors] == [
        ('holding_id', 'invalid_ref')]

    pattern_schema = {'fields': [{
        'key': 'evidence_ref', 'type': 'string',
        'pattern': r'^(?:attachments|tenants/\d+/attachments)/'
                   r'\d{4}/\d{2}/[0-9a-f]{2}/[0-9a-f]{64}$'}]}
    good = 'attachments/2026/12/ab/' + 'a' * 64
    assert payload_schema.validate({'evidence_ref': good}, pattern_schema) == (
        {'evidence_ref': good}, [])
    _, errors = payload_schema.validate(
        {'evidence_ref': 'attachments/2026/12/ab/deadbeef'}, pattern_schema)
    assert [(item['field'], item['code']) for item in errors] == [
        ('evidence_ref', 'pattern')]


def test_payload_schema_rejects_non_object():
    assert payload_schema.validate(['x'], _SCHEMA)[0] == {}
    assert payload_schema.validate('x', _SCHEMA)[1][0]['code'] == 'invalid_payload'


# ------------------------------------------------------------------ 水印 / 盖章

def test_build_document_custom_tiled_watermark():
    from meta.services import print_renderer as renderer

    html = renderer.build_document('<p>x</p>',
                                   watermark_custom='张三 · 2026-12-10 · 租房')
    assert 'print-watermark-tiled' in html
    assert 'aria-hidden="true"' in html
    assert '张三 · 2026-12-10 · 租房' in html
    assert 'print-watermark"' not in html


def test_build_document_legacy_watermark_unchanged():
    from meta.services import print_renderer as renderer

    html = renderer.build_document('<p>x</p>', watermark='PREVIEW')
    assert '<div class="print-watermark">PREVIEW</div>' in html
    assert '<div class="print-watermark-tiled"' not in html


def test_seal_provider_defaults_to_none(tmp_path, monkeypatch):
    from meta.services import document_seal
    from meta.tests.shared.mocks import MemDataSource
    from meta.tests.test_db_support import new_compat_conn

    conn = new_compat_conn('seal.db', tmp_path=tmp_path)
    ds = MemDataSource(conn)
    provider = document_seal.get_seal_provider(ds)
    assert isinstance(provider, document_seal.SealProvider)
    payload = b'<html></html>'
    assert provider.apply(payload, document_no='EC-1', issuer_org_id=1) == payload

    monkeypatch.setattr(document_seal, 'read_parameter', lambda *a, **k: 'docusign')
    assert document_seal.get_seal_provider(object()).name == 'none'