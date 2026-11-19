# -*- coding: utf-8 -*-
"""交付行通用规则（T6 沉淀）：行号步长、同键合计、数量上限。

三个服务的行号 / 合计 / 上限口径统一在此，避免各自 `10`、`Decimal('0')`
累加写法漂移。纯函数，无 IO。
"""

from decimal import Decimal

#: 行号步长（与调拨行 10 / 20 / 30 同口径）
DEFAULT_LINE_NO_STEP = 10


def assign_line_nos(count: int, step: int = DEFAULT_LINE_NO_STEP,
                    start: int = None):
    """按步长生成行号序列：count=3, step=10 → (10, 20, 30)。"""
    if count <= 0:
        return ()
    first = step if start is None else start
    return tuple(first + index * step for index in range(count))


def add_quantity(bucket, key, qty):
    """同一行键的数量累加（就地写入 bucket 并返回）。"""
    bucket[key] = bucket.get(key, Decimal('0')) + qty
    return bucket


def exceeds_upper_bound(qty, upper) -> bool:
    """数量是否超过上限（upper 为空视为不限量）。"""
    if upper is None or upper == '':
        return False
    return Decimal(str(qty)) > Decimal(str(upper))
