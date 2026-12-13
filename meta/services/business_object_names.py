# -*- coding: utf-8 -*-
"""业务对象名常量。

[P8-P9-2] 真源已下沉 `meta.core.business_object_names`（平台层与领域层共用）；
本模块仅作同名再导出，领域侧既有
`from meta.services.business_object_names import X` 不变。
"""

from meta.core.business_object_names import (  # noqa: F401
    CUSTOMER_INVOICE,
    CUSTOMER_INVOICES,
    RECEIPT,
    RECEIPTS,
    SALES_ORDER,
    SALES_ORDERS,
    SHIPMENT,
    VENDOR_INVOICE,
    VENDOR_INVOICES,
)