# -*- coding: utf-8 -*-
"""渠道平台适配 SPI 注册表（B2C 兼容门面）。

实现位于 :mod:`meta.services.adapter_registry`（共享基础设施，避免
omni_* 模块级导入 channel_*）；本模块保留原入口名与签名。
"""
from __future__ import annotations

from typing import Any

from meta.services.adapter_registry import (  # noqa: F401
    ChannelAdapterBase, DEFAULT_CAPABILITIES, _ADAPTERS, _ensure_builtins,
    clear_adapters, get_adapter as _get_adapter, has_adapter,
    register_adapter as _register_adapter, registered_codes, unregister_adapter,
)


def register_adapter(adapter: Any) -> None:
    _register_adapter(adapter)


def get_adapter(channel_code: str) -> Any:
    return _get_adapter(channel_code)
