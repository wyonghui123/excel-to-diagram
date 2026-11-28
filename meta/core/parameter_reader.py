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


def read_parameter(data_source, code: str, default: Any = None, *,
                   dims: Optional[Dict[str, Any]] = None,
                   org_id: Any = None, document_type_id: Any = None,
                   line_type_id: Any = None, item_group_id: Any = None,
                   empty_as_default: bool = True) -> Any:
    """读取控制参数；缺表 / 未定义 / 取值异常 → `default`。

    Args:
        dims: 显式维度字典（原样交给解析器，如 vendor 的 4 维全 0 写法）。
        org_id / document_type_id / line_type_id / item_group_id: 便捷维度，
            非 None 时覆盖 `dims` 中同名键。
        empty_as_default: True 时空字符串也回退默认值（case / work_order 口径）；
            False 时原样返回（vendor 走数值转换口径）。
    """
    dimensions: Dict[str, Any] = dict(dims or {})
    for key, value in (('org_id', org_id),
                       ('document_type_id', document_type_id),
                       ('line_type_id', line_type_id),
                       ('item_group_id', item_group_id)):
        if value is not None:
            dimensions[key] = value

    try:
        from meta.services.control_parameter_service import (
            ControlParameterResolver,
        )
        value = ControlParameterResolver(data_source).resolve(code, dimensions)
    except Exception as exc:  # noqa: BLE001 - 配置不可用不得打断业务流转
        logger.warning('[parameter] %s 读取失败，回退默认 %r: %s',
                       code, default, exc)
        return default

    if value is None:
        return default
    if empty_as_default and isinstance(value, str) and not value.strip():
        return default
    return value


__all__ = ['read_parameter']
