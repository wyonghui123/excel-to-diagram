# -*- coding: utf-8 -*-
"""客商档案关系守卫拦截器（兼容薄适配；正式规则已声明化）。

[MD-IDR 2026-12-22] 正式写入守卫由 customer_account.yaml / vendor_account.yaml
的 ``guards``（relation_target_exists + role_constraint）声明，经
DeclarativeGuardInterceptor 统一执行；本类仅保留为服务层薄适配/兼容旧调用，
不再在 meta/api/wiring.py 注册，避免与声明式守卫重复执行。
"""

import logging

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.party_account_service import (
    ACCOUNT_RELATION_ROLES,
    PartyAccountService,
    RelationReferenceError,
)

logger = logging.getLogger(__name__)

_GUARDED_OBJECTS = tuple(ACCOUNT_RELATION_ROLES)
_GUARDED_ACTIONS = ('crud_create', 'crud_update')


class PartyAccountGuardInterceptor(ServiceGuardInterceptor):
    """客商档案 relation_id 存在性 / 角色守卫（P44）。"""

    objects = _GUARDED_OBJECTS
    actions = _GUARDED_ACTIONS
    guard_priority = 44
    error_types = (RelationReferenceError,)

    def _validation_error(self, error):
        message = str(error)
        return ValidationFailedError(
            message=message,
            details=[{
                'field_name': 'relation_id',
                'rule': 'relation_exists',
                'message': message,
                'i18n_key': '',
                'params': {},
            }],
        )

    def _guard(self, context, params, old):
        object_id = context.meta_object.id
        if context.action == 'crud_update':
            # 更新可能只带部分字段：与旧行合并取「更新后的有效 relation_id」。
            merged = dict(old)
            merged.update(params)
            relation_id = merged.get('relation_id')
        else:
            relation_id = params.get('relation_id')

        service = PartyAccountService(context.data_source)
        service.assert_relation_role(
            relation_id, ACCOUNT_RELATION_ROLES[object_id])