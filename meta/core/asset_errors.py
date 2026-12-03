# -*- coding: utf-8 -*-
"""[跨层收敛 P3 2026-12-03] 资产生命周期共享错误（L0）。

`AssetLifecycleError` 原定义在 L3 `asset_lifecycle_service`，但 L4
`inventory_issue_service` 需要捕获它。下沉到 L0 后，L4 不再 import L3 服务；
L3 继续再导出，存量行为不变。
"""

from typing import Any, Dict, Optional

__all__ = ('AssetLifecycleError',)


class AssetLifecycleError(ValueError):
    """资产生命周期业务错误（带机器可读 code 与阻断明细）。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))
