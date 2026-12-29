# -*- coding: utf-8 -*-
"""采购品类写保护拦截器（D3）。

覆盖通用 CRUD：
  - code 不可变、status 只能走 transitions（SC-R01 / D 系列决策）
  - 父品类存在且启用、禁止成环、深度上限（SC-R03~R05）
  - 删除前引用校验（SC-R06 / SC-R08）
  - 父节点变更后重建整棵子树 path（SC-R04，D2）

域服务本身也会做同样校验；本拦截器只负责通用 CRUD 入口。
"""
from __future__ import annotations

from meta.core.interceptors.service_guard_interceptor import ServiceGuardInterceptor
from meta.services.supplier_category_service import (
    ERROR_CODE_IMMUTABLE,
    ERROR_PROTECTED_FIELD,
    SupplierCategoryError,
    SupplierCategoryService,
    _as_int,
)


class SupplierCategoryGuardInterceptor(ServiceGuardInterceptor):
    """supplier_category 的写前守卫 + 写后 path 重建。"""

    objects = ('supplier_category',)
    actions = ('crud_create', 'crud_update', 'crud_delete')
    guard_priority = 46
    error_types = (SupplierCategoryError,)

    def _guard(self, context, params, old):
        service = SupplierCategoryService(context.data_source)

        if context.action == 'crud_create':
            if params.get('status') not in (None, '', 'active'):
                raise SupplierCategoryError(
                    ERROR_PROTECTED_FIELD, '新增品类状态固定为启用', 'status')
            service.validate_parent(params.get('parent_id'))
            return

        category_id = _as_int(context.object_id or old.get('id'))
        if category_id is None:
            return

        if context.action == 'crud_delete':
            service.assert_deletable(category_id)
            return

        # crud_update
        if ('code' in params
                and str(params.get('code') or '').strip() != old.get('code')):
            raise SupplierCategoryError(
                ERROR_CODE_IMMUTABLE, '品类编码创建后不可修改', 'code')
        if 'status' in params and params.get('status') != old.get('status'):
            raise SupplierCategoryError(
                ERROR_PROTECTED_FIELD, '状态只能通过启用/停用动作修改', 'status')
        if 'parent_id' in params:
            new_parent_id = _as_int(params.get('parent_id'))
            if new_parent_id != _as_int(old.get('parent_id')):
                service.validate_parent(
                    new_parent_id, exclude_id=category_id,
                    extra_depth=service._subtree_height(category_id))

    def after_action(self, context):
        # 父节点变更后，已落库的当前行 path 正确，但后代仍是旧前缀
        if context.action != 'crud_update':
            return None
        params = context.params if isinstance(context.params, dict) else {}
        if 'parent_id' not in params:
            return None
        old = dict(context.old_data or {})
        if _as_int(params.get('parent_id')) == _as_int(old.get('parent_id')):
            return None
        category_id = _as_int(context.object_id or old.get('id'))
        if category_id is not None:
            SupplierCategoryService(context.data_source).rebuild_subtree(category_id)
        return None