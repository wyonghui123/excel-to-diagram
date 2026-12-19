# -*- coding: utf-8 -*-
"""客户信用守卫拦截器（P0）。

1. CustomerCreditOrderGuardInterceptor（priority 50，SalesOrderGuardInterceptor 49 之后、
   PersistenceInterceptor 95 之前）：
   · 仅 sales_order.crud_update 的 draft→submitted / submitted→confirmed 状态变更；
   · 落库前同一事务调用 CheckService（先锁档案行再算敞口）；阻断抛结构化校验错误；
   · 不改状态机与单据表字段。

2. CustomerCreditProfileGuardInterceptor（priority 50）：
   · customer_credit_profile：作用域派生校验 / 唯一键 / 删除保护；
   · customer_credit_check_log / customer_credit_release_request：拒绝通用 CRUD 写入
     （日志 append-only 仅内部服务写；特批状态仅由 action/审批回调写）。

注：发票过账守卫在 CustomerInvoiceService.post 内直接调用 CheckService（覆盖 action
handler 与 BO 路径），不在本拦截器重复接入。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.services.customer_credit.common import (
    CustomerCreditError,
    credit_tables_ready,
)
from meta.services.customer_credit.profile_service import ProfileService
from meta.services.customer_credit.settings import load_settings

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

READ_ONLY_OBJECTS = ('customer_credit_check_log', 'customer_credit_release_request')
_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')


def _raise_credit_validation(message: str, code: str, data: Any = None) -> None:
    params: Dict[str, Any] = {'error_code': code}
    if isinstance(data, dict):
        params.update(data)
    raise ValidationFailedError(message=message, details=[{
        'field_name': 'credit',
        'rule': code,
        'message': message,
        'i18n_key': '',
        'params': params,
    }])


class CustomerCreditOrderGuardInterceptor(Interceptor):
    @property
    def priority(self) -> int:
        return 50

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_obj = getattr(context, 'meta_object', None)
        return (getattr(meta_obj, 'id', None) == 'sales_order'
                and context.action == 'crud_update')

    def before_action(self, context: 'ActionContext') -> None:
        ds = context.data_source
        if not credit_tables_ready(ds):
            return
        data, old_data = self.effective_row(context)
        old_status = (old_data or {}).get('status')
        new_status = (data or {}).get('status')
        action = None
        if old_status == 'draft' and new_status == 'submitted':
            action = 'submit'
        elif old_status == 'submitted' and new_status == 'confirmed':
            action = 'confirm'
        if action is None:
            return
        order_id = context.object_id if context.object_id not in (None, '') \
            else (data or {}).get('id')
        if order_id in (None, ''):
            return

        from meta.services.customer_credit.check_service import (
            CustomerCreditCheckService,
        )
        try:
            result = CustomerCreditCheckService(ds).check_order(
                order_id, action, operator_id=getattr(context, 'user_id', None),
                persist=True)
        except CustomerCreditError as exc:
            _raise_credit_validation(exc.message, exc.code, exc.data)
            return
        if result.get('skipped'):
            return
        if not result.get('action_allowed', True):
            error = result.get('error') or {}
            data_payload = dict(error.get('data') or {})
            data_payload['rule_results'] = result.get('rule_results') or []
            _raise_credit_validation(
                error.get('message') or '客户信用检查未通过',
                error.get('code') or 'CREDIT_BLOCKED', data_payload)

    def after_action(self, context: 'ActionContext') -> None:
        return


class CustomerCreditProfileGuardInterceptor(Interceptor):
    @property
    def priority(self) -> int:
        return 50

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_obj = getattr(context, 'meta_object', None)
        object_id = getattr(meta_obj, 'id', None)
        if object_id in READ_ONLY_OBJECTS:
            return context.action in _WRITE_ACTIONS
        return (object_id == 'customer_credit_profile'
                and context.action in _WRITE_ACTIONS)

    def before_action(self, context: 'ActionContext') -> None:
        ds = context.data_source
        meta_obj = getattr(context, 'meta_object', None)
        object_id = getattr(meta_obj, 'id', None)
        if object_id in READ_ONLY_OBJECTS:
            _raise_credit_validation(
                '对象 %s 为只读/动作驱动，禁止通用 CRUD 写入' % object_id,
                'CREDIT_READ_ONLY_OBJECT', {'object_type': object_id})
            return

        service = ProfileService(ds)
        try:
            if context.action == 'crud_delete':
                service.delete_profile(context.object_id)
                return
            old = context.old_data if context.action == 'crud_update' else None
            if context.action == 'crud_update' and old is None:
                old = service.get_profile(context.object_id)
                if old is None:
                    raise CustomerCreditError(
                        'CREDIT_PROFILE_NOT_FOUND',
                        '信用档案不存在: %s' % context.object_id)
            data, _old = self.effective_row(context)
            payload, is_create = service.build_validated_data(data, old)
            service.assert_unique(payload, exclude_id=None if is_create
                                  else int(old['id']))
            # 派生作用域键回写，确保通用 CRUD 落库与校验一致
            if isinstance(context.params, dict):
                context.params['scope_key'] = payload['scope_key']
        except CustomerCreditError as exc:
            _raise_credit_validation(exc.message, exc.code, exc.data)

    def after_action(self, context: 'ActionContext') -> None:
        return


__all__ = [
    'CustomerCreditOrderGuardInterceptor',
    'CustomerCreditProfileGuardInterceptor',
]
