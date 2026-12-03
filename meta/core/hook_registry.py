# -*- coding: utf-8 -*-
"""[FR-003 2026-12-03] L0 跨层回调注册表。

依据: docs/specs/spec-platform-l1-governance-2026-12-03/spec.md §9.3

定位:
  L1 业务平台不得 import L2–L5；需要上层能力时，上层模块在启动装配阶段
  （meta/server.py）调用 `register_hook` 登记实现，L1 只用 `get_hook` 延迟解析。
  未注册时抛 `HookNotRegistered`，给出明确错误而不是静默降级。

分层纪律:
  - 本模块位于 L0，只依赖标准库；所有层都可依赖 L0。
  - 注册表只存 callable / 对象，不 import 任何上层模块。
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

__all__ = (
    'HookNotRegistered',
    'HookAlreadyRegistered',
    'register_hook',
    'get_hook',
    'registered_hooks',
)


class HookNotRegistered(KeyError):
    """hook 尚未注册：通常意味着负责注册它的上层模块未被加载。"""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name

    def __str__(self) -> str:
        return (
            "hook {0!r} 未注册；请确认启动装配已导入注册该 hook 的上层模块"
            "（应用由 meta.server 在启动时完成注册）".format(self.name))


class HookAlreadyRegistered(RuntimeError):
    """重复注册：覆盖必须显式 `replace=True`。"""

    def __init__(self, name: str):
        super().__init__("hook {0!r} 已注册；覆盖需显式 replace=True".format(name))
        self.name = name


_HOOKS: Dict[str, Any] = {}


def register_hook(name: str, impl: Any, *, replace: bool = False) -> None:
    """登记跨层回调实现。

    - `name` / `impl` 为空 → `ValueError`；
    - 重复登记且 `replace=False` → `HookAlreadyRegistered`。
    """
    key = str(name or '').strip()
    if not key:
        raise ValueError('hook 名称不能为空')
    if impl is None:
        raise ValueError('hook {0!r} 的实现不能为空'.format(key))
    if key in _HOOKS and not replace:
        raise HookAlreadyRegistered(key)
    _HOOKS[key] = impl


def get_hook(name: str) -> Any:
    """解析跨层回调实现；未注册抛 `HookNotRegistered`。"""
    key = str(name or '').strip()
    if key not in _HOOKS:
        raise HookNotRegistered(key)
    return _HOOKS[key]


def registered_hooks() -> Tuple[str, ...]:
    """已注册 hook 名称（排序，供测试 / 诊断）。"""
    return tuple(sorted(_HOOKS))
