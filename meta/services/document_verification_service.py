# -*- coding: utf-8 -*-
"""已签发文档核验服务（通用 P06/L0）。

接线：``public_verify_api`` → ``verify()`` → ``IssuedDocumentRegistry``（端口）。
- 通用层**不直查** ``person_documents``，也不 import 任何 HCM 模块（P1-K17）；
- 注册表由领域在装配期注入；未装配时抛 ``VerificationUnavailable``（API 映射 503）；
- 响应只保留白名单 ``result / document_type / issue_date / issuer``（P1-K9，零 PII）。
"""

from dataclasses import dataclass
from datetime import date
from typing import Optional, Protocol, runtime_checkable

from meta.core.document_verify_code import is_valid, normalize

RESULT_VALID = 'valid'
RESULT_EXPIRED = 'expired'
RESULT_INVALID = 'invalid'
RESULT_NOT_FOUND = 'not_found'

WHITELIST_FIELDS = ('document_type', 'issue_date', 'issuer')


class VerificationUnavailable(RuntimeError):
    """核验注册表未装配（调用方应返回 503）。"""


@dataclass(frozen=True)
class IssuedDocumentRecord:
    """注册表返回的最小只读视图（白名单字段 + 有效期判断所需状态）。"""

    document_type: str
    issue_date: str
    issuer: str
    status: str = 'active'
    valid_until: Optional[str] = None


@runtime_checkable
class IssuedDocumentRegistry(Protocol):
    """已签发文档注册表端口：按核验码查最小视图。"""

    def find_by_verify_code(self, data_source, code: str) -> Optional[IssuedDocumentRecord]:
        ...


_registry: Optional[IssuedDocumentRegistry] = None


def configure_registry(registry: Optional[IssuedDocumentRegistry]) -> None:
    """装配期注入注册表实现（HCM 侧适配器）。"""
    global _registry
    _registry = registry


def reset_registry() -> None:
    """卸载注册表（测试隔离用）。"""
    configure_registry(None)


def get_registry() -> Optional[IssuedDocumentRegistry]:
    return _registry


def verify(data_source, code: str) -> dict:
    """核验一个核验码，返回白名单字段。

    Raises:
        VerificationUnavailable: 注册表未装配。
    """
    registry = _registry
    if registry is None:
        raise VerificationUnavailable('核验服务未装配')

    normalized = normalize(code)
    if not is_valid(normalized):
        return {'result': RESULT_INVALID}

    record = registry.find_by_verify_code(data_source, normalized)
    if record is None:
        return {'result': RESULT_NOT_FOUND}

    status = (record.status or 'active').strip().lower()
    if status in ('revoked', 'draft'):
        result = RESULT_INVALID
    elif status != 'active':
        result = RESULT_EXPIRED
    elif record.valid_until and str(record.valid_until)[:10] < date.today().isoformat():
        result = RESULT_EXPIRED
    else:
        result = RESULT_VALID

    payload = {'result': result}
    for field in WHITELIST_FIELDS:
        value = getattr(record, field, None)
        if value is not None:
            payload[field] = value
    return payload


__all__ = [
    'IssuedDocumentRecord',
    'IssuedDocumentRegistry',
    'VerificationUnavailable',
    'configure_registry',
    'get_registry',
    'reset_registry',
    'verify',
]