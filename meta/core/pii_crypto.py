# -*- coding: utf-8 -*-
"""PII 字段列加密、检索哈希与末四位派生（子规格 D-PII-01/02/03）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §3

口径:
  · 密文自描述信封 ``enc:v1:<key_id>:<nonce_b64>:<ciphertext_b64>``，
    算法 AES-256-GCM；AAD 绑定 租户/表/列/级别，防跨租户、跨列与降级重放。
  · KEK 取自环境变量 ``HCM_PII_KEK``（base64 32 字节），租户 DEK 由
    HKDF-SHA256 派生，仅进程内缓存，不落库、不写日志。
  · 检索哈希 = HMAC-SHA256(pepper, normalize(value))，64 位小写十六进制；
    pepper 独立于 KEK，轮换 KEK 不破坏唯一索引。
  · 明文、密钥、pepper 一律不进入日志与异常消息；解密失败 fail-closed。

开发/测试环境（``APP_ENV`` ∈ dev/development/test/testing/local）未配置密钥时
使用固定测试密钥；其它环境缺失即抛 ``PiiConfigError``（由启动自检 fail-closed）。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
from functools import lru_cache
from typing import Callable, Dict, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

#: 密文固定前缀（存量识别与回填判断）
ENVELOPE_PREFIX = 'enc:v1:'
ENVELOPE_VERSION = 'v1'

#: 密钥环境变量（只读环境，不落库）
ENV_KEK = 'HCM_PII_KEK'
ENV_KEK_ID = 'HCM_PII_KEK_ID'
ENV_HASH_PEPPER = 'HCM_PII_HASH_PEPPER'

DEFAULT_KEY_ID = 'k1'

#: 非生产环境集合（缺失密钥时允许降级）
_DEV_ENVS = frozenset({'dev', 'development', 'test', 'testing', 'local'})

#: 固定开发密钥（仅 dev/test；32 字节派生值，不是真实生产密钥）
_DEV_KEK = hashlib.sha256(b'hcm-pii-dev-kek-v1').digest()
_DEV_PEPPER = hashlib.sha256(b'hcm-pii-dev-pepper-v1').digest()

_HKDF_INFO = b'hcm-pii:v1'
_GCM_NONCE_BYTES = 12


class PiiConfigError(RuntimeError):
    """密钥配置缺失或非法（生产环境 fail-closed）。"""


class PiiDecryptError(RuntimeError):
    """密文不可解密（格式/版本/密钥/AAD/tag 任一不匹配）。"""


def _current_env() -> str:
    return (os.environ.get('APP_ENV')
            or os.environ.get('ENV')
            or 'dev').strip().lower()


def is_non_production() -> bool:
    """当前是否为开发/测试环境（允许内置密钥降级）。"""
    return _current_env() in _DEV_ENVS


def _decode_key(raw: str, name: str) -> bytes:
    """解码 base64 密钥并校验长度；错误消息不含密钥值。"""
    try:
        value = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise PiiConfigError('%s 不是合法的 base64' % name)
    if len(value) != 32:
        raise PiiConfigError('%s 必须是 32 字节（当前 %d 字节）' % (name, len(value)))
    return value


def current_key_id() -> str:
    return (os.environ.get(ENV_KEK_ID) or DEFAULT_KEY_ID).strip() or DEFAULT_KEY_ID


def _kek() -> bytes:
    raw = os.environ.get(ENV_KEK)
    if raw:
        return _decode_key(raw, ENV_KEK)
    if is_non_production():
        return _DEV_KEK
    raise PiiConfigError('生产环境缺少 %s' % ENV_KEK)


def _pepper() -> bytes:
    raw = os.environ.get(ENV_HASH_PEPPER)
    if raw:
        return _decode_key(raw, ENV_HASH_PEPPER)
    if is_non_production():
        return _DEV_PEPPER
    raise PiiConfigError('生产环境缺少 %s' % ENV_HASH_PEPPER)


@lru_cache(maxsize=64)
def _derive_dek(tenant_id: int, key_id: str) -> bytes:
    """按租户派生 DEK（HKDF-SHA256），仅在进程内缓存。"""
    if key_id != current_key_id():
        # 未知 key_id ⇒ fail-closed；轮换后旧密文须先重加密
        raise PiiDecryptError('unknown key_id')
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=('tenant:%s' % tenant_id).encode('utf-8'),
        info=_HKDF_INFO,
    )
    return hkdf.derive(_kek())


def _aad(tenant_id: int, table: str, column: str, level: str) -> bytes:
    return ('tenant:%s|table:%s|column:%s|level:%s'
            % (tenant_id, table, column, level)).encode('utf-8')


def is_encrypted(value) -> bool:
    """是否已是本格式密文（``enc:v1:`` 前缀）。"""
    return isinstance(value, str) and value.startswith(ENVELOPE_PREFIX)


def encrypt_field(value, *, tenant_id: int, table: str, column: str,
                  level: str = 'L3', key_id: Optional[str] = None) -> Optional[str]:
    """加密单字段；None 原样返回，空串原样返回（由调用方决定是否必填）。

    每次加密都使用新的随机 nonce，同值两次结果不同。
    """
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    if value == '':
        return ''
    if tenant_id is None:
        raise PiiConfigError('tenant_id 不能为空')
    kid = key_id or current_key_id()
    dek = _derive_dek(int(tenant_id), kid)
    nonce = os.urandom(_GCM_NONCE_BYTES)
    ciphertext = AESGCM(dek).encrypt(
        nonce, value.encode('utf-8'), _aad(int(tenant_id), table, column, level))
    return '%s%s:%s:%s' % (
        ENVELOPE_PREFIX, kid,
        base64.b64encode(nonce).decode('ascii'),
        base64.b64encode(ciphertext).decode('ascii'),
    )


def decrypt_field(token, *, tenant_id: int, table: str, column: str,
                  level: str = 'L3') -> str:
    """解密单字段；任何异常一律转换为 ``PiiDecryptError``（不返回部分明文）。"""
    if not isinstance(token, str) or not token.startswith(ENVELOPE_PREFIX):
        raise PiiDecryptError('invalid envelope')
    parts = token.split(':')
    if len(parts) != 5:
        raise PiiDecryptError('invalid envelope')
    _, version, key_id, nonce_b64, ciphertext_b64 = parts
    if version != ENVELOPE_VERSION:
        raise PiiDecryptError('unknown version')
    if tenant_id is None:
        raise PiiConfigError('tenant_id 不能为空')
    try:
        nonce = base64.b64decode(nonce_b64, validate=True)
        ciphertext = base64.b64decode(ciphertext_b64, validate=True)
    except (binascii.Error, ValueError):
        raise PiiDecryptError('invalid envelope')
    dek = _derive_dek(int(tenant_id), key_id)
    try:
        plaintext = AESGCM(dek).decrypt(
            nonce, ciphertext, _aad(int(tenant_id), table, column, level))
    except InvalidTag:
        raise PiiDecryptError('decrypt failed')
    return plaintext.decode('utf-8')


# ────────────────────────────────────────────────────────────────
# 归一化与检索哈希
# ────────────────────────────────────────────────────────────────
_WS_RE = re.compile(r'\s+')
_NATIONAL_ID_STRIP_RE = re.compile(r'[\s\-]')
_BANK_KEEP_RE = re.compile(r'[^0-9A-Za-z]')


def _normalize_national_id(value: str) -> str:
    return _NATIONAL_ID_STRIP_RE.sub('', value).upper()


def _normalize_bank_account(value: str) -> str:
    return _BANK_KEEP_RE.sub('', value).upper()


def _normalize_generic_doc_no(value: str) -> str:
    return _WS_RE.sub(' ', value.strip()).upper()


#: 归一化器注册表（唯一真源；新增字段类型只改这里）
NORMALIZERS: Dict[str, Callable[[str], str]] = {
    'national_id': _normalize_national_id,
    'passport': _normalize_national_id,
    'visa': _normalize_national_id,
    'work_permit': _normalize_national_id,
    'residence_permit': _normalize_national_id,
    'bank_account': _normalize_bank_account,
    'iban': _normalize_bank_account,
    'generic_doc_no': _normalize_generic_doc_no,
}

#: 证件类型（id_type）→ 归一化器名
NORMALIZER_BY_ID_TYPE: Dict[str, str] = {
    'national_id': 'national_id',
    'passport': 'passport',
    'visa': 'visa',
    'work_permit': 'work_permit',
    'residence_permit': 'residence_permit',
    'driver_license': 'generic_doc_no',
}


def normalize_value(value, field_type: str = 'generic_doc_no') -> str:
    """按字段类型归一化；归一化必须幂等。"""
    if value is None:
        return ''
    text = value if isinstance(value, str) else str(value)
    normalizer = NORMALIZERS.get(field_type) or _normalize_generic_doc_no
    return normalizer(text)


def hash_field(value, *, field_type: str = 'generic_doc_no') -> Optional[str]:
    """HMAC-SHA256 检索哈希（64 位小写十六进制）；空值返回 None。"""
    if value is None:
        return None
    normalized = normalize_value(value, field_type)
    if normalized == '':
        return None
    return hmac.new(_pepper(), normalized.encode('utf-8'), hashlib.sha256).hexdigest()


def last4(value) -> Optional[str]:
    """末四位派生（仅保留末 4 位字母数字；不足 4 位原样返回）。"""
    if value is None:
        return None
    text = str(value)
    compact = _BANK_KEEP_RE.sub('', text)
    if compact == '':
        return ''
    return compact[-4:]


def sha256_hex(content) -> str:
    """文件/内容指纹（审计导出溯源用）。"""
    if isinstance(content, str):
        content = content.encode('utf-8')
    return hashlib.sha256(content).hexdigest()


def config_status() -> Dict[str, object]:
    """返回值不含任何密钥值，供 doctor / 启动自检使用。"""
    env = _current_env()
    kek_configured = bool(os.environ.get(ENV_KEK))
    pepper_configured = bool(os.environ.get(ENV_HASH_PEPPER))
    status: Dict[str, object] = {
        'environment': env,
        'non_production': is_non_production(),
        'key_id': current_key_id(),
        'kek_configured': kek_configured,
        'pepper_configured': pepper_configured,
        'ok': True,
        'errors': [],
    }
    if not is_non_production():
        errors = status['errors']
        if not kek_configured:
            errors.append('缺少 %s' % ENV_KEK)
        else:
            try:
                _decode_key(os.environ[ENV_KEK], ENV_KEK)
            except PiiConfigError as exc:
                errors.append(str(exc))
        if not pepper_configured:
            errors.append('缺少 %s' % ENV_HASH_PEPPER)
        else:
            try:
                _decode_key(os.environ[ENV_HASH_PEPPER], ENV_HASH_PEPPER)
            except PiiConfigError as exc:
                errors.append(str(exc))
    status['ok'] = not status['errors']
    return status