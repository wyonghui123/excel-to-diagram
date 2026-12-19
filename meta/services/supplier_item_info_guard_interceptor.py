# -*- coding: utf-8 -*-
"""供应商物料信息写入守卫拦截器（D11 / D12）。

优先级 50（与其余业务守卫同档，位于 PersistenceInterceptor 95 之前）。
受管范围：`supplier_item_info` 的创建 / 更新；其余对象与动作零开销短路。
判定口径见 meta/services/supplier_item_info_guard_service.py。

已知边界：拦截器链只覆盖 bo_api 写路径；manage_api 与 Excel 导入绕过拦截器链。
"""

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.supplier_item_info_guard_service import (
    SupplierItemInfoGuardError,
    SupplierItemInfoGuardService,
)

OBJECT_ID = 'supplier_item_info'
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class SupplierItemInfoGuardInterceptor(ServiceGuardInterceptor):
    """供应商物料信息写前校验。"""

    objects = (OBJECT_ID,)
    actions = _WRITE_ACTIONS
    guard_priority = 50
    error_types = (SupplierItemInfoGuardError,)

    def _guard(self, context, params, old):
        data = dict(params or {})
        if context.action == 'crud_update':
            # 更新可能是部分字段：与旧行合并还原「更新后的有效行」
            merged = dict(old or {})
            merged.update(data)
            data = merged
        SupplierItemInfoGuardService(context.data_source).validate_write(data)
