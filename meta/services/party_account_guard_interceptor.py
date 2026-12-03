# -*- coding: utf-8 -*-
"""客商档案关系守卫拦截器 —— customer_account / vendor_account 写入前的存在性校验。

FR-005：``relation_id`` 无 DB 外键，写入前在应用层校验目标 party_relation
存在且角色匹配（customer_account → customer，vendor_account → vendor）。

优先级 44（在 PartyRelationGuardInterceptor 43 之后）；仅这两个对象生效，
其余对象 / 动作零开销短路。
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