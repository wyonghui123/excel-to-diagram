# -*- coding: utf-8 -*-
"""设备守卫拦截器 —— 设备写入前的不变量校验。

[CPQ T3 2026-12-02] 仅做最小校验：
  equipment 创建 / 更新时，若同时填写 service_start 与 service_end，
  要求 service_end > service_start（不做暂停区间表）。

优先级 50：与销售链路无耦合，只短路处理 equipment 对象，
其余对象与动作零开销。

跨通道口径：校验逻辑收敛在 meta.core.domain_rules，manage_service
（含 Excel 导入）调用同一函数，避免同一实体两套规则。
"""

import logging

from meta.core.domain_rules import (EQUIPMENT_OBJECT,
                                    domain_error_messages,
                                    validate_domain_record)
from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)

logger = logging.getLogger(__name__)

_WRITE_ACTIONS = ('crud_create', 'crud_update')


class EquipmentGuardInterceptor(ServiceGuardInterceptor):
    """设备服务期区间校验。"""

    objects = (EQUIPMENT_OBJECT,)
    actions = _WRITE_ACTIONS
    guard_priority = 50
    error_types = ()

    def _guard(self, context, params, old):
        data = params
        if context.action == 'crud_update':
            merged = dict(old)
            merged.update(params)
            data = merged
        errors = validate_domain_record(EQUIPMENT_OBJECT, data)
        if not errors:
            return
        messages = domain_error_messages(errors)
        raise ValidationFailedError(message=messages[0], details=errors)