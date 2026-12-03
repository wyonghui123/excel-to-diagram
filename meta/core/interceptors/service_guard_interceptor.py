# -*- coding: utf-8 -*-
"""服务委派型写前守卫基类：收敛「对象/动作短路 → 有效行合并 → 调域服务 → 域错误转 ValidationFailedError」的重复骨架。"""

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor

WRITE_ACTIONS = ('crud_create', 'crud_update')


class ServiceGuardInterceptor(Interceptor):
    """子类声明 objects/guard_priority/error_types 并实现 _guard()。"""

    objects = ()
    actions = WRITE_ACTIONS
    guard_priority = 50
    error_types = ()

    @property
    def priority(self):
        return self.guard_priority

    def should_execute(self, context):
        return (getattr(context.meta_object, 'id', None) in self.objects
                and context.action in self.actions)

    def before_action(self, context):
        params = context.params if isinstance(context.params, dict) else {}
        old = dict(context.old_data or {})
        try:
            self._guard(context, params, old)
        except self.error_types as error:
            raise self._validation_error(error)

    def _validation_error(self, error):
        return ValidationFailedError(
            message=str(error),
            details=[{
                'field_name': getattr(error, 'field_name', None),
                'rule': getattr(error, 'rule', None),
                'message': str(error),
                'i18n_key': '',
                'params': {},
            }],
        )

    def _guard(self, context, params, old):
        raise NotImplementedError

    def after_action(self, context):
        return None