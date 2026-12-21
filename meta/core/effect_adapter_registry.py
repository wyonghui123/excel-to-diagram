# -*- coding: utf-8 -*-
"""Effect 适配器显式白名单注册表（L23 B0 / spec §5.1，纯内存无 DB）。

约束：
  · 只允许代码级显式注册；Agent/请求体不得动态注册或注入 adapter；
  · 未注册的 effect_kind 永远 fail-closed（EFFECT_KIND_UNSUPPORTED）；
  · 注册时校验 adapter 必需方法 + capability 契约，避免半成品适配器
    在执行期才暴露问题；
  · 不持有效果执行状态/账本，纯路由。
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Mapping, Optional, Tuple

from meta.core import effect_contract as ec

_ADAPTER_METHODS = (
    'capability',
    'resolve',
    'plan',
    'validate',
    'apply',
    'verify',
    'compensate',
    'restore',
    'reconcile',
)


class EffectAdapterRegistry:
    """显式白名单 adapter 注册表（线程安全）。"""

    def __init__(self) -> None:
        self._adapters: Dict[str, Any] = {}
        self._capabilities: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()

    def register(self, adapter: Any, *, replace: bool = False) -> Dict[str, Any]:
        """注册 adapter（校验协议与 capability）；默认不允许重复覆盖。"""
        if adapter is None:
            raise ec.EffectContractError(
                ec.EFFECT_INVALID, 'adapter 不能为空')
        capability_method = getattr(adapter, 'capability', None)
        if not callable(capability_method):
            raise ec.EffectContractError(
                ec.EFFECT_INVALID, 'adapter 缺少 capability() 方法')
        capability = ec.validate_capability(capability_method())
        kind = capability['kind']
        declared_kind = getattr(adapter, 'kind', None)
        if declared_kind is not None and str(declared_kind).strip() != kind:
            raise ec.EffectContractError(
                ec.EFFECT_INVALID,
                'adapter.kind=%r 与 capability.kind=%r 不一致'
                % (declared_kind, kind))
        for method in _ADAPTER_METHODS:
            if not callable(getattr(adapter, method, None)):
                raise ec.EffectContractError(
                    ec.EFFECT_INVALID,
                    'adapter[%s] 缺少方法: %s' % (kind, method))
        with self._lock:
            if kind in self._adapters and not replace:
                raise ec.EffectContractError(
                    ec.EFFECT_INVALID, 'effect_kind 已注册: %s' % kind)
            self._adapters[kind] = adapter
            self._capabilities[kind] = capability
        return dict(capability)

    def get(self, effect_kind: Any) -> Any:
        """按 effect_kind 获取 adapter（未知/未注册 fail-closed）。"""
        kind = ec.validate_effect_kind(effect_kind)
        with self._lock:
            adapter = self._adapters.get(kind)
        if adapter is None:
            raise ec.EffectContractError(
                ec.EFFECT_KIND_UNSUPPORTED,
                'effect_kind 未注册 adapter: %s' % kind)
        return adapter

    def capability(self, effect_kind: Any) -> Dict[str, Any]:
        """返回已注册 adapter 的规范化 capability 副本。"""
        adapter = self.get(effect_kind)
        kind = ec.validate_effect_kind(effect_kind)
        with self._lock:
            stored = self._capabilities.get(kind)
        if stored is None:
            stored = ec.validate_capability(adapter.capability())
        return dict(stored)

    def has(self, effect_kind: Any) -> bool:
        kind = str(effect_kind or '').strip()
        with self._lock:
            return kind in self._adapters

    def kinds(self) -> Tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._adapters))

    def clear(self) -> None:
        """清空注册表（仅测试/进程重置使用；不暴露为 HTTP 能力）。"""
        with self._lock:
            self._adapters.clear()
            self._capabilities.clear()


_DEFAULT_REGISTRY = EffectAdapterRegistry()
_DEFAULT_LOCK = threading.Lock()


def get_registry() -> EffectAdapterRegistry:
    return _DEFAULT_REGISTRY


def register_adapter(adapter: Any, *, replace: bool = False) -> Dict[str, Any]:
    """向默认白名单注册表注册 adapter（仅代码调用）。"""
    with _DEFAULT_LOCK:
        return _DEFAULT_REGISTRY.register(adapter, replace=replace)


def get_adapter(effect_kind: Any) -> Any:
    return _DEFAULT_REGISTRY.get(effect_kind)


def describe_registry(registry: Optional[EffectAdapterRegistry] = None
                      ) -> Mapping[str, Any]:
    """机器可读 registry 摘要（供 Agent 能力发现，不泄露实现细节）。"""
    target = registry or _DEFAULT_REGISTRY
    return {
        'registered': list(target.kinds()),
        'capabilities': {
            kind: target.capability(kind) for kind in target.kinds()
        },
    }


__all__ = [
    'EffectAdapterRegistry',
    'get_registry',
    'register_adapter',
    'get_adapter',
    'describe_registry',
]
