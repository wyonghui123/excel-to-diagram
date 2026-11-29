# -*- coding: utf-8 -*-
"""行汇总内核（CAP-18 / U-B2）。

各服务对已读出的行明细各自写 `sum(...)` / `SUM(...)`（shipment /
transfer_order / handling_unit / subcontract），空值口径与 Decimal 转换
散落在本地实现里。本模块只做两件事：

  1. 行值统一转 Decimal（`None` / 空串视为 0）；
  2. 按 key 分组求和，结果按 `decimals` 舍入。

边界（有意不接管）：
  · 业务口径（取消行是否参与、配送状态过滤）仍由调用方筛选后再传入；
  · SQL 端 `SUM(...)` 聚合（单语句原子写）不由本模块替换；
  · 不做 float 兜底：非法字面量一律抛 `ValueError`，避免静默少算。
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Mapping, Optional

from meta.core.rounding import round_amount

__all__ = ['sum_by_key', 'sum_values']


def _to_decimal(value: Any, field: str) -> Decimal:
    if value is None or value == '':
        return Decimal('0')
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('字段 {0} 不是有效数值: {1!r}'.format(field, value))


def sum_by_key(rows: Iterable[Mapping[str, Any]], key: Optional[str],
               value_field: str, *, decimals: int = 2,
               rounding: str = 'round') -> Dict[Any, Decimal]:
    """按 `key` 分组对 `value_field` 求和；`key=None` 时不分组。

    Returns:
        dict: 分组值 → Decimal 合计；`key=None` 时返回 `{None: 合计}`。
    """
    totals: Dict[Any, Decimal] = {}
    for row in rows or ():
        group = row.get(key) if key else None
        amount = _to_decimal(row.get(value_field), value_field)
        totals[group] = totals.get(group, Decimal('0')) + amount
    for group, total in totals.items():
        totals[group] = round_amount(total, decimals=decimals, mode=rounding)
    return totals


def sum_values(rows: Iterable[Mapping[str, Any]], value_field: str, *,
               decimals: int = 2, rounding: str = 'round') -> Decimal:
    """不分组求和；空行返回按 `decimals` 规整的 0。"""
    total = sum_by_key(rows, None, value_field,
                       decimals=decimals, rounding=rounding).get(None)
    if total is None:
        return round_amount(Decimal('0'), decimals=decimals, mode=rounding)
    return total