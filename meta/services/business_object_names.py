# -*- coding: utf-8 -*-
"""业务对象名常量（领域侧真源）。

通用层（`meta/core`）需要引用业务对象名时统一从这里取，
避免在平台层散落业务对象字面量（守卫只对 `meta/core` 计数）。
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