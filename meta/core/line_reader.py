# -*- coding: utf-8 -*-
"""[P7-B3 2026-12-12] 按 BO 声明读取行明细的薄封装（spec-bo-generalization-p7 §3.4）。

各域服务的 `_load_lines` 曾各写一遍
`SELECT * FROM <line_table> WHERE <parent_field> = ? ORDER BY line_no`，
表名 / 父键 / 序号列各存一份。本模块把「表 × 父键 × 排序」交给 BO YAML 的
`document.line_object` / `line_parent_field` / `line_sequence_field` 声明，
SQL 拼接与租户谓词仍由 `LineItems` → `MetaRepository` 负责。

    rows = load_lines(ds, 'consignment_consumption', consumption_id)

边界（有意不接管）：
  · 单行读取（列集各异，§3.1.1 E 簇）；
  · 联查 / 派生列（F 簇）与列集不同的异构读行（C 簇）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.line_items import LineItems

__all__ = ['load_lines']


def load_lines(data_source: Any, header_object_id: str, parent_id: Any, *,
               columns: str = '*',
               order_by: Optional[str] = None,
               parent_field: Optional[str] = None,
               tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """按父键读取行明细；列集与排序缺省与既有服务逐字一致。

    `order_by` 缺省取声明序号列（`<line_sequence_field>, id`）；
    `parent_field` 仅供 YAML 未声明父键的老对象显式覆盖。
    """
    items = LineItems(data_source, header_object_id, tenant_id=tenant_id)
    if parent_field:
        items.parent_field = parent_field
    return items.load(parent_id, columns=columns, order_by=order_by)