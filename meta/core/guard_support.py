# -*- coding: utf-8 -*-
"""守卫服务公共辅助 [GUARD-P1 2026-11-22]

各守卫过去各写一份空值/状态判断，且同名不同义：
  - `_blank(v)` 有的只判 `None / ''`，有的把空白串也算空；
  - 空判定统一收敛到 `meta.core.coercion.is_blank`（宽松：None / 纯空白算空），
    本模块只保留 `is_empty` 这一严格语义，迁移时按原语义显式选择。
"""
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

#: 宽松空判定复用 coercion 的单一实现（None / 纯空白串算空），
#: 本模块只保留 `is_empty` 这一更严格语义，避免同名不同义。
from meta.core.coercion import is_blank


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


class _RequireValue:
    """`as_decimal_or_raise` 的默认值哨兵：空值也按非法值处理。"""


#: 传给 `default=` 表示「空值不接受」（原「数量必须是数字」口径）
REQUIRE_VALUE = _RequireValue()


def as_decimal_or_raise(value: Any, *, default: Any = Decimal('0'),
                        error_cls: Any = None, message: Optional[str] = None,
                        field_name: Optional[str] = None, rule: str = '',
                        code: str = '', details: Any = None) -> Decimal:
    """[P4] 数值归一唯一实现；解析失败抛领域错误（带信封字段）。

    解析语义与 `as_decimal` 逐位一致：空值返回 default、Decimal 直通、
    其余 `Decimal(str(value).strip())`；区别只在失败时抛 `error_cls`，
    并补上 code / rule / field_name / details，供错误信封映射 HTTP 状态。
    `default=REQUIRE_VALUE` 表示空值同样报错。
    """
    if not is_blank(value):
        if isinstance(value, Decimal):
            return value
        try:
            return Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            pass
    elif default is not REQUIRE_VALUE:
        return default
    if message is None:
        message = '不是合法数值: %r' % (value,)
    if error_cls is None:
        raise ValueError(message)
    raise error_cls(message, field_name=field_name, rule=rule, code=code,
                    details=details)
