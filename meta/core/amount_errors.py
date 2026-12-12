# -*- coding: utf-8 -*-
"""[P6-B3 2026-12-12] 金额域错误类（随金额流程下沉 L0）。

类名与位置参数（`message` / `field_name` / `rule`）逐位不变，
`sales_order_amount_service` 侧 re-export，3 个拦截器的 import 语句不动。
新增 `code` / `details` 两个关键字只为信封兼容（`meta.core.error_handlers`
按 `code or rule` 取码，缺省空串与原「属性不存在」等价）。
"""

from typing import Any, Optional


class SalesOrderAmountError(ValueError):
    """金额无法计算（如税码在订单日期无生效税率）。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 *, code: str = '', details: Optional[Any] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.code = code
        self.details = details


__all__ = ['SalesOrderAmountError']