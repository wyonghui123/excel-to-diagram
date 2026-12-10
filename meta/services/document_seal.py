# -*- coding: utf-8 -*-
"""电子签 / 电子章端口（通用 P06/L0）。

口径（spec §5.4）:
- 只定义端口，不生成、不内置任何印章图片；
- 默认 ``none`` 原样返回；接入电子签平台时由对方回传盖章文件与回执；
- 配置项：控制参数 ``document.seal.provider``，未知值按 ``none`` 处理。
"""

from __future__ import annotations

from typing import Any, Dict, Protocol, runtime_checkable

from meta.core.parameter_reader import read_parameter


@runtime_checkable
class SealProvider(Protocol):
    """盖章端口：输入完整 HTML 字节，返回盖章后的字节。"""

    name: str

    def apply(self, html: bytes, *, document_no: str, issuer_org_id: int) -> bytes:
        ...


class NoneSealProvider:
    """默认实现：不盖章，原样返回。"""

    name = 'none'

    def apply(self, html: bytes, **_: Any) -> bytes:
        return html


SEAL_PROVIDERS: Dict[str, SealProvider] = {
    NoneSealProvider.name: NoneSealProvider(),
}


def get_seal_provider(data_source) -> SealProvider:
    """按控制参数 ``document.seal.provider`` 取端口；缺失/未知 → ``none``。"""
    code = read_parameter(data_source, 'document.seal.provider', NoneSealProvider.name)
    key = str(code or '').strip().lower()
    return SEAL_PROVIDERS.get(key, SEAL_PROVIDERS[NoneSealProvider.name])


__all__ = ['SealProvider', 'NoneSealProvider', 'SEAL_PROVIDERS', 'get_seal_provider']