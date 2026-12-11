# -*- coding: utf-8 -*-
"""core 侧业务对象名常量的统一入口。

业务对象名真源在 `meta.services.business_object_names`；通用层不得散落
业务对象字面量（`meta/tests/test_layering_contract.py` 有棘轮守卫）。
本模块是 core 内唯一的转发边界：其它 core 模块从这里 import，避免多处
重复建立 core → services 依赖。
"""

from meta.services.business_object_names import (  # noqa: F401
    CUSTOMER_INVOICE,
    CUSTOMER_INVOICES,
    RECEIPT,
    RECEIPTS,
    SALES_ORDER,
    SALES_ORDERS,
    VENDOR_INVOICE,
    VENDOR_INVOICES,
)

__all__ = [
    'CUSTOMER_INVOICE',
    'CUSTOMER_INVOICES',
    'RECEIPT',
    'RECEIPTS',
    'SALES_ORDER',
    'SALES_ORDERS',
    'VENDOR_INVOICE',
    'VENDOR_INVOICES',
]