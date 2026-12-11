# -*- coding: utf-8 -*-
"""[跨层收敛 P4 2026-12-03] 跨单据共享的状态字面量。

`serial_tracking_guard_interceptor` 需要同时识别收货 / 发运的过账状态，
但 L0 不得依赖 L4 单据服务。把字面量下沉到 L0，由 receipt / shipment
各自的常量模块再导出，存量 import 无需改动。
"""

STATUS_POSTED = 'posted'
STATUS_SHIPPED = 'shipped'

#: 单据类型字面量：容器 / 序列号等跨单据服务按 doc_type 分派时共用。
DOC_TYPE_RECEIPT = 'receipt'
DOC_TYPE_SHIPMENT = 'shipment'
DOC_TYPE_TRANSFER_ORDER = 'transfer_order'
