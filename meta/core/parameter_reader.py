# -*- coding: utf-8 -*-
"""控制参数读取 —— 按 code 取值、缺失 / 异常回退默认值的单一实现。

口径（Spec FR-004）:
- 只封装「懒加载 + 回退」，维度匹配与优先级仍由 ControlParameterResolver 维护。
- 懒导入 `meta.services`，避免 meta.core 导入期拉起服务层 / YAML。
- 不改变任何控制参数的默认值。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


from meta.core.rule_keys import CONTROL_PARAMETER_DIM_FIELDS


def parameter_data_source(data_source: Any) -> Any:
    """适配 conn-only 服务：有 query 直接用，原始 sqlite 连接套 DataSource 适配器。"""
    if data_source is None:
        return None
    if hasattr(data_source, 'query'):
        return data_source
    from meta.core.exception_queue import ensure_data_source
    return ensure_data_source(data_source)


def read_parameter(data_source, code: str, default: Any = None, *,
                   dims: Optional[Dict[str, Any]] = None,
                   empty_as_default: bool = True,
                   **dim_kwargs: Any) -> Any:
    """读取控制参数；缺表 / 未定义 / 取值异常 → `default`。

    Args:
        dims: 显式维度字典（原样交给解析器，如 vendor 的 4 维全 0 写法）。
        **dim_kwargs: 便捷维度（如 org_id=...），非 None 时覆盖 `dims` 同名键；
            合法键集合 = ``rule_keys.CONTROL_PARAMETER_DIM_FIELDS``。
        empty_as_default: True 时空字符串也回退默认值（case / work_order 口径）；
            False 时原样返回（vendor 走数值转换口径）。
    """
    unknown = set(dim_kwargs) - set(CONTROL_PARAMETER_DIM_FIELDS)
    if unknown:
        raise TypeError('未知控制参数维度: %s' % ', '.join(sorted(unknown)))
    dimensions: Dict[str, Any] = dict(dims or {})
    for key in CONTROL_PARAMETER_DIM_FIELDS:
        value = dim_kwargs.get(key)
        if value is not None:
            dimensions[key] = value

    try:
        from meta.core.control_parameter_service import (
            ControlParameterResolver,
        )
        value = ControlParameterResolver(
            parameter_data_source(data_source)).resolve(code, dimensions)
    except Exception as exc:  # noqa: BLE001 - 配置不可用不得打断业务流转
        logger.warning('[parameter] %s 读取失败，回退默认 %r: %s',
                       code, default, exc)
        return default

    if value is None:
        return default
    if empty_as_default and isinstance(value, str) and not value.strip():
        return default
    return value


__all__ = ['read_parameter', 'parameter_data_source']
