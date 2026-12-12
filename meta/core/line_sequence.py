# -*- coding: utf-8 -*-
"""[P6-B4 2026-12-12] 行序号内核（spec-bo-generalization-p6 §4.5）。

背景：10 处「取下一个行号」各写一遍 SQL，步长（1 / 10）、序号列是否含非数字
历史值（先 CAST 再 MAX）各不相同。本模块按表头 BO 的 `document:` 声明给唯一入口：

    next_line_no(ds, 'transfer_order', parent_id=transfer_id)          # 步长读声明
    next_line_no(ds, 'sales_order', parent_id=order_id, numeric_only=True)

  · 列名取 `document.line_sequence_field` / `line_parent_field`（同 `LineItems`）；
  · 步长取 `document.line_sequence.step`，未声明 = 1（不引入零填充）；
  · `numeric_only=True` 时先 `CAST(... AS INTEGER)` 并跳过非数字值；
  · 返回 int —— 落库类型（TEXT / INTEGER）由调用方决定，本模块不转换。

刻意不接管（spec §11.5 对照表已登记）：
  · `attachment_service._next_seq` —— 复合父键（owner_type + owner_id），无表头声明；
  · `pickup_service._next_seq` —— fulfillment_pickup_lines（在途域）；
  · `rebate_contract_service._next_seq` —— 多表参数（合同行 / 返利行共用）；
  · `variant_item_materialize_service` —— `COUNT(DISTINCT)+1`，不是 MAX + step。
"""
from __future__ import annotations

from typing import Any, Optional

__all__ = ['next_line_no']


def next_line_no(data_source: Any, header_object_id: str, *, parent_id: Any,
                 step: Optional[int] = None, numeric_only: bool = False,
                 tenant_id: Optional[int] = None) -> int:
    """下一个行序号（MAX + step）；没有行时为 step（step=1 即 1）。"""
    from meta.core.line_items import LineItems

    items = LineItems(data_source, header_object_id, tenant_id=tenant_id)
    return items.next_sequence(parent_id, step=step, numeric_only=numeric_only)