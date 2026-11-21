# -*- coding: utf-8 -*-
"""[C5 2026-11-21] 客户寄售守卫兼容入口（TP-11 起逻辑迁到声明式守卫）。

R2（消耗客户匹配）/ R8（地点映射唯一）/ R6（非草稿行只读、禁删）已改为
YAML 声明，由 ``declarative_guard_interceptor`` 读取执行：

  · customer_consignment_site.yaml            → site_location_mapping
  · customer_consignment_consumption.yaml     → consumption_site_consistency
                                                + record_state_is_draft（删除）
  · customer_consignment_consumption_line.yaml → parent_state_is_draft

本模块保留为兼容别名（测试 / 旧引用仍可 import），内部不再含任何寄售专用
分支。错误码常量同时从 ``guard_registry`` 转出。
"""
from meta.core.guard_registry import (  # noqa: F401 - 兼容原导出
    CC_CUSTOMER_MISMATCH,
    CC_SITE_INVALID,
    CC_STATE_INVALID,
)
from meta.core.interceptors.declarative_guard_interceptor import (
    DeclarativeGuardInterceptor,
)

SITE_OBJECT = 'customer_consignment_site'
CONSUMPTION_OBJECT = 'customer_consignment_consumption'
CONSUMPTION_LINE_OBJECT = 'customer_consignment_consumption_line'


class CustomerConsignmentGuardInterceptor(DeclarativeGuardInterceptor):
    """兼容别名：行为完全由 YAML 守卫声明驱动。"""


__all__ = [
    'CC_CUSTOMER_MISMATCH',
    'CC_SITE_INVALID',
    'CC_STATE_INVALID',
    'CustomerConsignmentGuardInterceptor',
    'SITE_OBJECT',
    'CONSUMPTION_OBJECT',
    'CONSUMPTION_LINE_OBJECT',
]
