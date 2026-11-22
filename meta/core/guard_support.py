# -*- coding: utf-8 -*-
"""守卫服务公共辅助 [GUARD-P1 2026-11-22]

各守卫过去各写一份空值/状态判断，且同名不同义：
  - `_blank(v)` 有的只判 `None / ''`，有的把空白串也算空；
  - 因此这里**不提供单一 blank**，而是显式区分两种语义，迁移时按原语义选择，
    保证行为不变。
"""
from decimal import Decimal, InvalidOperation
from typing import Any


def is_empty(value: Any) -> bool:
    """严格空：仅 None 或空串（`' '` 视为非空）。"""
    return value is None or value == ''


def is_blank(value: Any) -> bool:
    """宽松空：None、空串、纯空白字符串都算空。"""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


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
