# -*- coding: utf-8 -*-
"""配置规则守卫拦截器 —— 规则头与条件项的写入入口。

优先级 47（在 ItemStructureGuardInterceptor 46 之后）：
  规则校验依赖结构树可达性，须等结构 / 行已通过前置校验后再做图遍历。
受管范围：
  config_rule      —— 创建 / 更新（R9 + structure_id 锁定）
  config_rule_term —— 创建 / 更新（R8 / R16 / §5.5 形状）
其余对象与动作零开销短路。判定口径见 meta/services/config_rule_guard_service.py。
"""

import logging

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.config_rule_guard_service import (
    ConfigRuleGuardError,
    ConfigRuleGuardService,
)

logger = logging.getLogger(__name__)

RULE_OBJECT = 'config_rule'
TERM_OBJECT = 'config_rule_term'
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class ConfigRuleGuardInterceptor(ServiceGuardInterceptor):
    """配置规则头（R9）与条件项（R8 / R16 / 形状）守卫。"""

    objects = (RULE_OBJECT, TERM_OBJECT)
    actions = _WRITE_ACTIONS
    guard_priority = 47
    error_types = (ConfigRuleGuardError,)

    def _guard(self, context, params, old):
        service = ConfigRuleGuardService(context.data_source)
        object_id = getattr(context.meta_object, 'id', None)
        data = params
        exclude_id = None
        if context.action == 'crud_update':
            merged = dict(old)
            merged.update(params)
            data = merged
            exclude_id = context.object_id or params.get('id')

        if object_id == RULE_OBJECT:
            service.validate_rule_write(data, exclude_id=exclude_id)
        else:
            service.validate_term_write(data, exclude_id=exclude_id)