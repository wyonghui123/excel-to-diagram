# -*- coding: utf-8 -*-
"""分析接口统一错误码（唯一真源）。

依据: docs/specs/spec-analytics-view-bo-ui-2026-11-30.md §6.4

约定:
- 错误码统一 ``ANALYTICS_`` 前缀；前端只按 ``code`` 分支，不解析 ``message``。
- 本模块只定义错误类型、码表与限额常量；HTTP 出口统一由调用方转
  ``_response_contract.error_response``，避免每个路由各写一套。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# ---------------------------------------------------------------- 错误码
NO_MODEL = 'ANALYTICS_NO_MODEL'                        # 404 未声明/未启用分析模型
NO_PERMISSION = 'ANALYTICS_NO_PERMISSION'              # 403 无权限码且非管理员
TENANT_UNSAFE = 'ANALYTICS_TENANT_UNSAFE'              # 403 租户上下文缺失或事实表未纳入租户域
INVALID_FIELD = 'ANALYTICS_INVALID_FIELD'              # 400 维度/度量/筛选不在模型白名单
TOO_MANY_DIMENSIONS = 'ANALYTICS_TOO_MANY_DIMENSIONS'  # 400 维度数超过上限
INVALID_LIMIT = 'ANALYTICS_INVALID_LIMIT'              # 400 limit 非法
QUERY_FAILED = 'ANALYTICS_QUERY_FAILED'                # 500 SQL 执行失败（不再吞成空数组）
TIMEOUT = 'ANALYTICS_TIMEOUT'                          # 504 单查询超过 10 秒
NOT_LOGGED_IN = 'ANALYTICS_NOT_LOGGED_IN'              # 401 未登录

HTTP_STATUS = {
    NO_MODEL: 404,
    NO_PERMISSION: 403,
    TENANT_UNSAFE: 403,
    INVALID_FIELD: 400,
    TOO_MANY_DIMENSIONS: 400,
    INVALID_LIMIT: 400,
    QUERY_FAILED: 500,
    TIMEOUT: 504,
    NOT_LOGGED_IN: 401,
}

# ---------------------------------------------------------------- 限额（§6.3）
MAX_DIMENSIONS = 3
DEFAULT_LIMIT = 500
MAX_LIMIT = 5000
QUERY_TIMEOUT_SECONDS = 10.0


class AnalyticsError(Exception):
    """分析接口业务异常；由路由统一转成错误信封。"""

    def __init__(
        self,
        code: str,
        message: str = '',
        details: Optional[Dict[str, Any]] = None,
        status: Optional[int] = None,
    ) -> None:
        self.code = code
        self.message = message or code
        self.details = details or None
        self.status = status or HTTP_STATUS.get(code, 400)
        super().__init__(self.message)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {'code': self.code, 'message': self.message}
        if self.details:
            payload['details'] = self.details
        return payload