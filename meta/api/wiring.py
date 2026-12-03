# -*- coding: utf-8 -*-
"""[跨层收敛 P2 2026-12-03] 组合根：上层实现向 L0 hook 注册。

L1–L4 不得通过相互 import 完成注册；统一在此导入上层模块并登记。
本模块不属于 `meta/services` 层扫描范围，也不在 `meta/core` import 棘轮范围。

约定：
  - hook 名 `<domain>.<capability>`；
  - 注册类/函数，调用方用 `get_hook(name)(...)` 延迟解析；
  - 未注册时 `get_hook` 抛 `HookNotRegistered`，不得静默降级。
"""
from meta.core.hook_registry import register_hook


def register_inventory_ports() -> None:
    """L3 → L4 库存/分包端口（P2）。"""
    from meta.services.inventory_document_sequence import next_document_no
    from meta.services.inventory_reservation_service import (
        InventoryReservationService)
    from meta.services.stock_availability_service import (
        StockAvailabilityService)
    from meta.services.subcontract_service import SubcontractService

    register_hook('inventory.reservation', InventoryReservationService,
                  replace=True)
    register_hook('inventory.availability', StockAvailabilityService,
                  replace=True)
    register_hook('inventory.sequence', next_document_no, replace=True)
    register_hook('subcontract.service', SubcontractService, replace=True)


def register_work_asset_ports() -> None:
    """L4 → L3 工作/资产端口（P3）。"""
    from meta.services.asset_lifecycle_service import AssetLifecycleService
    from meta.services.work_order_service import WorkOrderService

    register_hook('work.order_service', WorkOrderService, replace=True)
    register_hook('asset.lifecycle', AssetLifecycleService, replace=True)


def register_event_subscriptions() -> None:
    """L3 事件处理器订阅（P3）：由组合根注册，L3 不 import L4 注册表。"""
    from meta.services import asset_card_handlers
    from meta.services.commitment_handlers import register as register_event

    asset_card_handlers.register_handlers(register_event)


register_inventory_ports()
register_work_asset_ports()
register_event_subscriptions()
