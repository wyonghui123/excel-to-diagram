# -*- coding: utf-8 -*-
"""客户销售组织守卫拦截器 —— 销售职能校验的唯一入口（W1-R11）。

优先级 49：与其余业务守卫同档，位于 PersistenceInterceptor（95）之前。
受管范围：`customer_sales_org` 的创建 / 更新；其余对象与动作零开销短路。

已知边界：拦截器链只覆盖 bo_api 写路径；manage_api 绕过拦截器链
（与 sales_order / payment_term 守卫同一限制）。
"""

import logging

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.customer_sales_org_guard_service import (
    CustomerSalesOrgGuardError,
    CustomerSalesOrgGuardService,
)

logger = logging.getLogger(__name__)

OBJECT_ID = 'customer_sales_org'
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class CustomerSalesOrgGuardInterceptor(ServiceGuardInterceptor):
    """客户销售组织写前校验。"""

    objects = (OBJECT_ID,)
    actions = _WRITE_ACTIONS
    guard_priority = 49
    error_types = (CustomerSalesOrgGuardError,)

    def _guard(self, context, params, old):
        guard = CustomerSalesOrgGuardService(context.data_source)
        data = params
        if context.action == 'crud_update':
            # 更新可能是部分字段：与旧行合并还原「更新后的有效行」
            merged = dict(old)
            merged.update(params)
            data = merged
        guard.validate_write(data)