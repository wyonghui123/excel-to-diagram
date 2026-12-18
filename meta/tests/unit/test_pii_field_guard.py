# -*- coding: utf-8 -*-
"""PII 写路径守卫 + 读面掩码测试。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §4 / §5 / AC1-AC3
"""
import os
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core.models import registry  # noqa: E402
from meta.core.pii_field_guard import PiiFieldGuard, PiiGuardError  # noqa: E402
from meta.core import pii_crypto  # noqa: E402
from meta.core.field_masking_service import mask_record  # noqa: E402


def _load_registry():
    if not registry.all():
        from meta.core.yaml_loader import get_yaml_schema_dir
        registry.reload(get_yaml_schema_dir())
    return registry


@pytest.fixture(scope='module')
def reg():
    return _load_registry()


@pytest.fixture()
def guard():
    return PiiFieldGuard()


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


# ────────────────────────────────────────
# 写路径：create
# ────────────────────────────────────────
def test_create_identification_computes_triplet(reg, guard):
    meta = reg.get('person_identification')
    params = {'person_id': 1, 'id_type': 'national_id',
              'id_number': '110101 1990-01-01 1234'}
    data = guard.prepare_create(meta, params, {'person_id': 1})

    assert data['id_number_encrypted'].startswith('enc:v1:')
    assert data['id_number_hash'] == pii_crypto.hash_field(
        '110101199001011234', field_type='national_id')
    assert data['id_number_last4'] == '1234'
    # 虚拟明文字段不落库
    assert 'id_number' not in data or data.get('id_number') != params['id_number']
    plain = pii_crypto.decrypt_field(
        data['id_number_encrypted'], tenant_id=1,
        table=meta.table_name, column='id_number_encrypted', level='L3')
    assert plain == '110101 1990-01-01 1234'


def test_create_bank_account_and_iban(reg, guard):
    meta = reg.get('person_bank_account')
    params = {'person_id': 1, 'account_no': '6222 0212-3456 7890',
              'iban_plain': 'GB82 WEST 1234 5698 7654 32'}
    data = guard.prepare_create(meta, params, {'person_id': 1})

    assert data['account_no_encrypted'].startswith('enc:v1:')
    assert data['account_no_hash'] == pii_crypto.hash_field(
        '6222021234567890', field_type='bank_account')
    assert data['account_no_last4'] == '7890'
    # iban 明文输入 → 密文落原 iban 列
    assert data['iban'].startswith('enc:v1:')
    assert data['iban_last4'] == '5432'
    assert pii_crypto.decrypt_field(
        data['iban'], tenant_id=1, table=meta.table_name,
        column='iban', level='L3') == 'GB82 WEST 1234 5698 7654 32'


def test_create_missing_plaintext_rejected(reg, guard):
    meta = reg.get('person_identification')
    with pytest.raises(PiiGuardError) as exc:
        guard.prepare_create(meta, {'person_id': 1}, {'person_id': 1})
    assert exc.value.code == 'PII_REQUIRED'
    assert exc.value.status_code == 400


def test_client_cannot_write_server_computed_columns(reg, guard):
    meta = reg.get('person_identification')
    for key in ('id_number_encrypted', 'id_number_hash', 'id_number_last4'):
        params = {'person_id': 1, 'id_number': '110101199001011234', key: 'forged'}
        with pytest.raises(PiiGuardError) as exc:
            guard.prepare_create(meta, params, dict(params))
        assert exc.value.code == 'PII_SERVER_COMPUTED', key
        assert exc.value.status_code == 400


# ────────────────────────────────────────
# 写路径：update
# ────────────────────────────────────────
def test_update_without_plaintext_keeps_ciphertext(reg, guard):
    meta = reg.get('person_identification')
    data = guard.prepare_update(meta, {'id': 7}, {'id': 7})
    assert 'id_number_encrypted' not in data
    assert 'id_number_hash' not in data


def test_update_with_plaintext_recomputes(reg, guard):
    meta = reg.get('person_identification')
    params = {'id': 7, 'id_type': 'passport', 'id_number': 'E12345678'}
    data = guard.prepare_update(meta, params, {'id': 7})
    assert data['id_number_encrypted'].startswith('enc:v1:')
    assert data['id_number_last4'] == '5678'
    assert data['id_number_hash'] == pii_crypto.hash_field(
        'E12345678', field_type='passport')


# ────────────────────────────────────────
# 读面掩码
# ────────────────────────────────────────
def test_mask_identification_returns_last4_only(reg):
    record = {
        'id_number_encrypted': 'enc:v1:k1:aaaa:bbbb',
        'id_number_hash': 'a' * 64,
        'id_number_last4': '1234',
    }
    masked = mask_record('person_identification', record)
    assert masked['id_number_encrypted'] == '[REDACTED]'
    assert masked['id_number_hash'] == '[REDACTED]'
    assert masked['id_number_masked'] == '****1234'


def test_mask_bank_account_iban(reg):
    record = {'iban': 'enc:v1:k1:aaaa:bbbb', 'iban_last4': '5432'}
    masked = mask_record('person_bank_account', record)
    assert masked['iban'] == '[REDACTED]'
    assert masked['iban_masked'] == '****5432'


def test_mask_dependent_name(reg):
    masked = mask_record('dependent', {'full_name': '张三丰', 'birth_date': '1990-01-01'})
    assert masked['full_name'] == '张**'
    assert masked['birth_date'] == '[REDACTED]'
    masked2 = mask_record('dependent', {'full_name': '张'})
    assert masked2['full_name'] == '张'


def test_mask_document_conditional_on_sensitive(reg):
    sensitive = mask_record('person_document', {
        'document_no': 'DOC-123', 'document_ref': 'oss://a.pdf', 'is_sensitive': 1})
    assert sensitive['document_no'] == '[REDACTED]'
    assert sensitive['document_ref'] == '[REDACTED]'

    normal = mask_record('person_document', {
        'document_no': 'DOC-123', 'document_ref': 'oss://a.pdf', 'is_sensitive': 0})
    assert normal['document_no'] == 'DOC-123'
    assert normal['document_ref'] == 'oss://a.pdf'


def test_sanitize_for_log_hides_plaintext(reg):
    meta = reg.get('person_identification')
    safe = PiiFieldGuard.sanitize_for_log(
        meta, {'id_number': '110101199001011234', 'person_id': 1})
    assert safe['id_number'] == '[REDACTED]'
    assert safe['person_id'] == 1