# -*- coding: utf-8 -*-
"""规则档位（off / warn / block）读取与归一的唯一入口。

消费方禁止再自建归一函数或写 ``('off', 'warn', 'block')`` 字面量：
  - 取值域唯一真源 = ``meta.core.asset_rule_params.MODE_VALUES``；
  - 非法值统一 warning + 回退 ``fallback``（默认 off）——配置错误不得扩大拦截面；
  - ``allowed`` 可**收窄**（如预算域只认 warn / block），但不得新增取值。

参数解析复用 ``parameter_reader.read_parameter``（全局 → 维度特异值）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, Optional

from meta.core.asset_rule_params import MODE_VALUES, typed_default
from meta.core.parameter_reader import read_parameter

logger = logging.getLogger(__name__)

#: 关闭档位：不参与判定、不产生业务查询。
MODE_OFF = 'off'


def normalize_mode(value: Any, *, allowed: Iterable[str] = MODE_VALUES,
                   fallback: str = MODE_OFF,
                   code: Optional[str] = None) -> str:
    """把任意配置值归一为合法档位。

    - ``None`` / 空串：静默回退 ``fallback``（参数缺失不是配置错误）；
    - 其余非法值：warning 日志 + 回退 ``fallback``。
    """
    text = str(value or fallback).strip().lower()
    if not text:
        return fallback
    allowed = tuple(allowed)
    if text in allowed:
        return text
    logger.warning('[rule_mode] 非法档位 %r（参数 %s），按 %s 处理',
                   value, code or '-', fallback)
    return fallback


def read_mode(data_source: Any, code: str, *,
              dims: Optional[Dict[str, Any]] = None,
              allowed: Iterable[str] = MODE_VALUES,
              fallback: str = MODE_OFF) -> str:
    """读取档位参数并归一；``dims`` 用于维度特异值（如 ``{'org_id': 1}``）。"""
    raw = read_parameter(data_source, code, typed_default(code), dims=dims)
    return normalize_mode(raw, allowed=allowed, fallback=fallback, code=code)


__all__ = ['MODE_OFF', 'normalize_mode', 'read_mode']