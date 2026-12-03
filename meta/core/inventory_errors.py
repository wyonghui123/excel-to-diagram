# -*- coding: utf-8 -*-
"""[跨层收敛 P1 2026-12-03] 库存域共享错误类型（L0）。

`InventoryError` 原定义在 L4 `meta.services.inventory_guard_service`，但被 L3 作业
服务与 L0 拦截器当作**类型**广泛使用（约 40 个文件）。下沉到 L0 后：

  - L3/L0 直接从 L0 import，消除对 L4 guard 服务的越层依赖；
  - `inventory_guard_service` 继续再导出，存量 import 行为不变。

仅依赖标准库，禁止 import 任何 meta.services。
"""

from typing import Any, Dict, Optional

__all__ = ('InventoryError',)


class InventoryError(ValueError):
    """库存域业务错误；`code` 为稳定错误码，`details` 携带定位信息。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}
