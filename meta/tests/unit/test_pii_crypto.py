# -*- coding: utf-8 -*-
"""PII 列加密 / 检索哈希 / 末四位派生单元测试。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §3 / AC1-AC2 / AC8
覆盖:
  A. AES-256-GCM 往返、随机 nonce、密文自描述信封
  B. AAD 绑定（跨租户 / 跨列 / 降级）与篡改 fail-closed
  C. HMAC 哈希归一化（幂等、跨入口一致、pepper 独立）
  D. 末四位派生
  E. 生产环境缺失密钥 fail-closed / config_status 不泄露密钥
"""
import base64
import os
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core import pii_crypto  # noqa: E402


# ────────────────────────────────────────
# A. 加密往返
# ────────────────────────────────────────
def test_encrypt_decrypt_roundtrip():
    token = pii_crypto.encrypt_field(
        '110101199001011234', tenant_id=1,
        table='person_identifications', column='id_number_encrypted')
    assert token.startswith('enc:v1:')
    assert len(token.split(':')) == 5
    plain = pii_crypto.decrypt_field(
        token, tenant_id=1,
        table='person_identifications', column='id_number_encrypted')
    assert plain == '110101199001011234'


def test_encrypt_uses_random_nonce():
    kwargs = dict(tenant_id=1, table='t', column='c')
    first = pii_crypto.encrypt_field('6222021234567890', **kwargs)
    second = pii_crypto.encrypt_field('6222021234567890', **kwargs)
    assert first != second
    assert pii_crypto.decrypt_field(first, tenant_id=1, table='t', column='c') == '6222021234567890'
    assert pii_crypto.decrypt_field(second, tenant_id=1, table='t', column='c') == '6222021234567890'


def test_encrypt_none_and_empty_passthrough():
    assert pii_crypto.encrypt_field(None, tenant_id=1, table='t', column='c') is None
    assert pii_crypto.encrypt_field('', tenant_id=1, table='t', column='c') == ''


# ────────────────────────────────────────
# B. AAD / 篡改 fail-closed
# ────────────────────────────────────────
def test_aad_binds_tenant_table_column_level():
    token = pii_crypto.encrypt_field(
        'secret-value', tenant_id=1, table='person_bank_accounts',
        column='account_no_encrypted', level='L3')
    # 跨租户
    with pytest.raises(pii_crypto.PiiDecryptError):
        pii_crypto.decrypt_field(token, tenant_id=2, table='person_bank_accounts',
                                 column='account_no_encrypted', level='L3')
    # 跨列
    with pytest.raises(pii_crypto.PiiDecryptError):
        pii_crypto.decrypt_field(token, tenant_id=1, table='person_bank_accounts',
                                 column='other_column', level='L3')
    # 降级重放（L3 密文当 L2 解）
    with pytest.raises(pii_crypto.PiiDecryptError):
        pii_crypto.decrypt_field(token, tenant_id=1, table='person_bank_accounts',
                                 column='account_no_encrypted', level='L2')


def test_tampered_ciphertext_fails_closed():
    token = pii_crypto.encrypt_field('secret', tenant_id=1, table='t', column='c')
    prefix, version, key_id, nonce, ciphertext = token.split(':')
    raw = bytearray(base64.b64decode(ciphertext))
    raw[0] ^= 0xFF
    tampered = ':'.join([prefix, version, key_id, nonce,
                         base64.b64encode(bytes(raw)).decode('ascii')])
    with pytest.raises(pii_crypto.PiiDecryptError):
        pii_crypto.decrypt_field(tampered, tenant_id=1, table='t', column='c')


def test_unknown_version_and_plaintext_rejected():
    with pytest.raises(pii_crypto.PiiDecryptError):
        pii_crypto.decrypt_field('enc:v9:k1:aaaa:bbbb', tenant_id=1, table='t', column='c')
    with pytest.raises(pii_crypto.PiiDecryptError):
        pii_crypto.decrypt_field('110101199001011234', tenant_id=1, table='t', column='c')


# ────────────────────────────────────────
# C. 归一化与哈希
# ────────────────────────────────────────
def test_hash_is_deterministic_and_64_hex():
    first = pii_crypto.hash_field('110101199001011234', field_type='national_id')
    second = pii_crypto.hash_field('110101199001011234', field_type='national_id')
    assert first == second
    assert len(first) == 64
    assert first == first.lower()
    assert all(ch in '0123456789abcdef' for ch in first)


def test_hash_normalization_is_idempotent():
    variants = ['110101 1990-01-01 1234', '110101-199001011234', ' 110101199001011234 ']
    hashes = {pii_crypto.hash_field(v, field_type='national_id') for v in variants}
    assert len(hashes) == 1
    normalized = pii_crypto.normalize_value('110101 1990-01-01 1234', 'national_id')
    assert pii_crypto.normalize_value(normalized, 'national_id') == normalized


def test_hash_bank_account_normalization():
    a = pii_crypto.hash_field('6222 0212-3456 7890', field_type='bank_account')
    b = pii_crypto.hash_field('6222021234567890', field_type='bank_account')
    assert a == b


def test_hash_pepper_is_independent(monkeypatch):
    before = pii_crypto.hash_field('6222021234567890', field_type='bank_account')
    monkeypatch.setenv('HCM_PII_HASH_PEPPER', base64.b64encode(b'x' * 32).decode('ascii'))
    after = pii_crypto.hash_field('6222021234567890', field_type='bank_account')
    assert before != after


def test_hash_empty_returns_none():
    assert pii_crypto.hash_field(None) is None
    assert pii_crypto.hash_field('  ') is None


# ────────────────────────────────────────
# D. 末四位
# ────────────────────────────────────────
def test_last4():
    assert pii_crypto.last4('6222021234567890') == '7890'
    assert pii_crypto.last4('GB82 WEST 1234 5698 7654 32') == '5432'
    assert pii_crypto.last4('123') == '123'
    assert pii_crypto.last4(None) is None


# ────────────────────────────────────────
# E. 生产 fail-closed
# ────────────────────────────────────────
def test_production_missing_kek_fails_closed(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.delenv('HCM_PII_KEK', raising=False)
    monkeypatch.delenv('HCM_PII_HASH_PEPPER', raising=False)
    pii_crypto._derive_dek.cache_clear()

    status = pii_crypto.config_status()
    assert status['ok'] is False
    assert status['kek_configured'] is False
    # 状态输出不得包含密钥值
    assert 'HCM_PII_KEK' in ' '.join(status['errors'])

    with pytest.raises(pii_crypto.PiiConfigError):
        pii_crypto.encrypt_field('x', tenant_id=99, table='t', column='c')
    with pytest.raises(pii_crypto.PiiConfigError):
        pii_crypto.hash_field('x', field_type='national_id')


def test_production_valid_keks(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('HCM_PII_KEK', base64.b64encode(b'k' * 32).decode('ascii'))
    monkeypatch.setenv('HCM_PII_HASH_PEPPER', base64.b64encode(b'p' * 32).decode('ascii'))
    monkeypatch.setenv('HCM_PII_KEK_ID', 'k-prod')
    pii_crypto._derive_dek.cache_clear()
    try:
        assert pii_crypto.config_status()['ok'] is True
        token = pii_crypto.encrypt_field('x', tenant_id=7, table='t', column='c')
        assert token.startswith('enc:v1:k-prod:')
        assert pii_crypto.decrypt_field(token, tenant_id=7, table='t', column='c') == 'x'
    finally:
        pii_crypto._derive_dek.cache_clear()