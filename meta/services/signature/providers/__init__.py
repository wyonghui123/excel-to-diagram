# -*- coding: utf-8 -*-
"""签署服务商适配器注册表（与 document_extraction/targets 同构）。

口径：
- 适配器以 ``NAME`` 为键注册；新增厂商只需要新增一个文件并加入 ``_ADAPTERS``。
- ``capabilities_json``（DB 配置）必须是 ``adapter.capabilities()`` 的子集，
  超集在启动/写入时立即失败（D-ES-13 / A-ES-08）。
"""

from typing import Iterable, Set

from meta.services.signature.providers.base import (
    CallbackEvent,
    CallbackVerificationError,
    NotSupported,
    ProviderError,
    RateLimit,
    SignatureProviderAdapter,
)
from meta.services.signature.providers.esign_cn import EsignCnAdapter

_ADAPTERS = {
    EsignCnAdapter.NAME: EsignCnAdapter,
}

_cache = {}


def available():
    """已注册的适配器键列表（稳定排序）。"""
    return tuple(sorted(_ADAPTERS))


def get_provider(name):
    """按注册键取适配器单例；未知键抛 ProviderError（fail-fast）。"""
    if name not in _ADAPTERS:
        raise ProviderError('未注册的签署适配器: %r（可用: %s）'
                            % (name, ', '.join(available())))
    if name not in _cache:
        _cache[name] = _ADAPTERS[name]()
    return _cache[name]


def validate_capabilities(adapter_name, enabled: Iterable[str]) -> Set[str]:
    """校验租户启用能力 ⊆ 适配器能力；返回规范化集合。"""
    adapter = get_provider(adapter_name)
    actual = set(adapter.capabilities())
    wanted = set(enabled or ())
    extra = wanted - actual
    if extra:
        raise ProviderError(
            '能力超集: %s 未声明 %s（adapter.capabilities=%s）'
            % (adapter_name, sorted(extra), sorted(actual)))
    return wanted


def validate_provider_rows(rows) -> None:
    """启动自检：逐行校验 adapter 已注册 + 能力为子集。

    ``rows`` 为包含 ``adapter`` / ``capabilities_json`` 的映射序列。
    """
    import json

    for row in rows:
        adapter_name = row['adapter']
        get_provider(adapter_name)
        raw = row['capabilities_json'] or '[]'
        try:
            enabled = json.loads(raw) if isinstance(raw, str) else list(raw)
        except ValueError as exc:
            raise ProviderError('capabilities_json 非法 JSON: %s' % exc)
        if not isinstance(enabled, list):
            raise ProviderError('capabilities_json 必须是 JSON 数组')
        validate_capabilities(adapter_name, enabled)


__all__ = [
    'CallbackEvent',
    'CallbackVerificationError',
    'NotSupported',
    'ProviderError',
    'RateLimit',
    'SignatureProviderAdapter',
    'available',
    'get_provider',
    'validate_capabilities',
    'validate_provider_rows',
]