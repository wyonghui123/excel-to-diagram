# -*- coding: utf-8 -*-
"""供应商品类授权写保护拦截器（W2 / D3）。

覆盖通用 CRUD：
  - 创建走 :meth:`VendorCategoryService.validate_create`（供应商阶段 / 品类启用 /
    临时窗口 / 首选唯一）
  - 状态、有效期、审批人只能经授权动作（approve/reject/suspend/...）修改
  - 删除仅限 pending/rejected/revoked（生效态须先撤销）

领域服务本身也会做同样校验；本拦截器只负责通用 CRUD 入口。
"""
from __future__ import annotations

from meta.core.interceptors.service_guard_interceptor import ServiceGuardInterceptor
from meta.services.vendor_category_service import (
    ERROR_PROTECTED_FIELD,
    PROTECTED_FIELDS,
    VendorCategoryError,
    VendorCategoryService,
    _as_bool,
    _as_int,
    _differs,
)


class VendorCategoryGuardInterceptor(ServiceGuardInterceptor):
    """vendor_category 的写前守卫。"""

    objects = ('vendor_category',)
    actions = ('crud_create', 'crud_update', 'crud_delete')
    guard_priority = 46
    error_types = (VendorCategoryError,)

    def _guard(self, context, params, old):
        service = VendorCategoryService(context.data_source)

        if context.action == 'crud_create':
            service.validate_create(params)
            return

        category_id = _as_int(context.object_id or old.get('id'))
        if category_id is None:
            return

        if context.action == 'crud_delete':
            service.assert_deletable(category_id)
            return

        # crud_update: 受保护字段只能经动作变更
        for key in PROTECTED_FIELDS:
            if key in params and _differs(old.get(key), params.get(key)):
                raise VendorCategoryError(
                    ERROR_PROTECTED_FIELD,
                    '%s 只能通过授权动作修改' % key, key)

        if params.get('is_preferred') not in (None, ''):
            if _as_bool(params.get('is_preferred')):
                service.check_preferred(
                    old.get('vendor_relation_id'),
                    old.get('supplier_category_id'),
                    exclude_id=category_id)