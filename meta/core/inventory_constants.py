# -*- coding: utf-8 -*-
"""[跨层收敛 P2 2026-12-03] 库存/预留共享常量（L0）。

这些常量原定义在 L4 `stock_availability_service` / `inventory_reservation_service`，
但被 L3 作业服务直接引用。下沉到 L0 后，L4 继续再导出，L3 从 L0 import，
不再为字符串常量产生越层依赖。
"""

__all__ = ('STATUS_OPEN', 'STATUS_PARTIALLY_FULFILLED', 'WO_SOURCE_TYPE')

STATUS_OPEN = 'open'
STATUS_PARTIALLY_FULFILLED = 'partially_fulfilled'
WO_SOURCE_TYPE = 'work_order'
