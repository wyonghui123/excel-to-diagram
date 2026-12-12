# -*- coding: utf-8 -*-
"""守卫服务公共辅助 [GUARD-P1 2026-11-22]

各守卫过去各写一份空值/状态判断，且同名不同义：
  - `_blank(v)` 有的只判 `None / ''`，有的把空白串也算空；
  - 空判定统一收敛到 `meta.core.coercion.is_blank`（宽松：None / 纯空白算空），
    本模块只保留 `is_empty` 这一严格语义，迁移时按原语义显式选择。
"""
from decimal import Decimal, InvalidOperation
from typing import Any

#: 宽松空判定复用 coercion 的单一实现（None / 纯空白串算空），
#: 本模块只保留 `is_empty` 这一更严格语义，避免同名不同义。
from meta.core.coercion import is_blank  # noqa: F401  (对外再导出)


def is_empty(value: Any) -> bool:
    """严格空：仅 None 或空串（`' '` 视为非空）。"""
    return value is None or value == ''


def as_status(value: Any) -> str:
    """状态归一：字符串化 + 去空白 + 转小写。"""
    return str(value or '').strip().lower()


def as_decimal(value: Any, default: Decimal = Decimal('0')) -> Decimal:
    """把数值/字符串转 Decimal；空值返回 default，非法值抛 ValueError。

    领域错误类型由调用方转换（各守卫的 xxxGuardError 不在此层引入）。
    """
    if is_blank(value):
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as e:
        raise ValueError('不是合法数值: %r' % (value,)) from e
