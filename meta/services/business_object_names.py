# -*- coding: utf-8 -*-
"""业务对象名常量（领域侧真源）。

通用层（`meta/core`）需要引用业务对象名时统一从这里取，
避免在平台层散落业务对象字面量（守卫只对 `meta/core` 计数）。
"""

SALES_ORDER = 'sales_order'
SHIPMENT = 'shipment'