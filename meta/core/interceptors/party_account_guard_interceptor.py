# -*- coding: utf-8 -*-
"""客商档案关系守卫拦截器 —— customer_account / vendor_account 写入前的存在性校验。

FR-005：``relation_id`` 无 DB 外键，写入前在应用层校验目标 party_relation
存在且角色匹配（customer_account → customer，vendor_account → vendor）。

优先级 44（在 PartyRelationGuardInterceptor 43 之后）；仅这两个对象生效，
其余对象 / 动作零开销短路。
"""

import logging
from typing import TYPE_CHECKING

from meta.core.interceptors.base import Interceptor
from meta.services.party_account_service import (
    ACCOUNT_RELATION_ROLES,
    PartyAccountService,
    RelationReferenceError,
)

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

_GUARDED_OBJECTS = tuple(ACCOUNT_RELATION_ROLES)
_GUARDED_ACTIONS = ('crud_create', 'crud_update')


class PartyAccountGuardInterceptor(Interceptor):
    """客商档案 relation_id 存在性 / 角色守卫（P44）。"""

    @property
    def priority(self) -> int:
        return 44

    def should_execute(self, context: 'ActionContext') -> bool:
        if getattr(context.meta_object, 'id', None) not in _GUARDED_OBJECTS:
            return False
        return context.action in _GUARDED_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        object_id = context.meta_object.id
        params = dict(context.params or {})
        if context.action == 'crud_update':
            # 更新可能只带部分字段：与旧行合并取「更新后的有效 relation_id」。
            merged = dict(context.old_data or {})
            merged.update(params)
            relation_id = merged.get('relation_id')
        else:
            relation_id = params.get('relation_id')

        service = PartyAccountService(context.data_source)
        try:
            service.assert_relation_role(
                relation_id, ACCOUNT_RELATION_ROLES[object_id])
        except RelationReferenceError as e:
            from meta.core.exceptions import ValidationFailedError

            message = str(e)
            raise ValidationFailedError(
                message=message,
                details=[{
                    'field_name': 'relation_id',
                    'rule': 'relation_exists',
                    'message': message,
                    'i18n_key': '',
                    'params': {},
                }],
            )

    def after_action(self, context: 'ActionContext') -> None:
        pass