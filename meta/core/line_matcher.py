# -*- coding: utf-8 -*-
"""[MODULE] 行匹配分配原语（CAP-13 / U-D5）

[DESCRIPTION] 与业务对象无关的锚点算术：余量、FIFO 分摊、缺口。
不访问数据库、不抛领域异常；容差键（basis / direction / percent）与超量判定
仍留在各服务编排层，避免把采购三单匹配与销售开票的差异塞进原语。

命名口径：
  · `anchor`   —— 匹配锚点（发货行 / 订单行 / 原票行 / 收货行）；
  · `tolerance`/`epsilon` —— 允许的尾部误差，只做「缺口归零」的数值吸收，
    不表达业务容差含义（业务容差见各服务的 `_allowed_bounds`）。

[USAGE]
    takes, shortage = distribute(
        12, [(edge1, 5), (edge2, 10)], epsilon=Decimal('0.0001'))
    for anchor, qty in takes:   # [(edge1, 5), (edge2, 7)]
        ...
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, List, Tuple


def _decimal(value: Any) -> Decimal:
    """宽容数值化：None/空串视为 0，字符串/浮点/Decimal 统一成 Decimal。"""
    if value is None or value == '':
        return Decimal('0')
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal('0')


def available(open_qty: Any, consumed: Any = 0, *,
              floor_zero: bool = True) -> Decimal:
    """锚点余量 = open_qty - consumed；floor_zero 时负值归零。"""
    left = _decimal(open_qty) - _decimal(consumed)
    return max(left, Decimal('0')) if floor_zero else left


def distribute(required: Any, anchors: Iterable[Tuple[Any, Any]], *,
               epsilon: Any = 0
               ) -> Tuple[List[Tuple[Any, Decimal]], Decimal]:
    """按锚点顺序 FIFO 分配 required。

    anchors: `[(anchor, available)]`，调用方负责排序与业务规则过滤。
    返回 `(takes, shortage)`：takes 只含 qty > epsilon 的 `(anchor, qty)`；
    shortage 为未分配完的缺口（<= epsilon 视为 0）。
    """
    eps = _decimal(epsilon)
    remaining = _decimal(required)
    takes: List[Tuple[Any, Decimal]] = []
    for anchor, avail in anchors or ():
        if remaining <= eps:
            break
        take = min(remaining, _decimal(avail))
        if take <= eps:
            continue
        takes.append((anchor, take))
        remaining -= take
    shortage = remaining if remaining > eps else Decimal('0')
    return takes, shortage