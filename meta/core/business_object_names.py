# -*- coding: utf-8 -*-
"""业务对象名字面量的唯一真源（平台层与领域层共用）。

[P8-P9-2] 由 `meta.services.business_object_names` 下沉而来：`meta/core` 需要引用
业务对象名时统一从这里取，避免平台层散落业务对象字面量（守卫只对 `meta/core` 计数）。
领域侧既有 `from meta.services.business_object_names import X` 由该模块同名再导出。
"""

SALES_ORDER = 'sales_order'
SALES_ORDERS = 'sales_orders'
SHIPMENT = 'shipment'
RECEIPT = 'receipt'
RECEIPTS = 'receipts'
VENDOR_INVOICE = 'vendor_invoice'
VENDOR_INVOICES = 'vendor_invoices'
CUSTOMER_INVOICE = 'customer_invoice'
CUSTOMER_INVOICES = 'customer_invoices'