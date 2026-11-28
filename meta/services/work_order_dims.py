# -*- coding: utf-8 -*-
"""工单组织维度解析 —— 规则参数分档的唯一入口（spec 2026-11-28 S4）。

`work_orders` 表没有 org_id 列：调用方已解析出组织时直接用，否则统一走
`InventoryReservationService.resolve_work_order_org`（项目 → SO 抬头 → SO 行库位
→ 单一组织兜底）；解析失败按无维度处理，不阻断作业。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def dims_for_work_order(ds: Any, work_order: Optional[Dict[str, Any]],
                        item_group_id: Any = None) -> Dict[str, Any]:
    """按工单解析规则参数维度（org 优先，item_group 按需附加）。"""
    work_order = work_order or {}
    org_id = _as_int(work_order.get('org_id'), 0)
    if not org_id:
        try:
            from meta.services.inventory_reservation_service import (
                InventoryReservationService,
            )
            org_id = _as_int(InventoryReservationService(
                ds).resolve_work_order_org(work_order), 0)
        except Exception as error:  # noqa: BLE001 - 解析失败不阻断作业
            logger.warning('[work_order] 工单组织解析失败: %s', error)
            org_id = 0
    dims: Dict[str, Any] = {}
    if org_id:
        dims['org_id'] = org_id
    if not (item_group_id is None or item_group_id == ''):
        dims['item_group_id'] = item_group_id
    return dims
