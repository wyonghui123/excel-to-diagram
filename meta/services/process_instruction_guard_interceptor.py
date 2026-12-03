# -*- coding: utf-8 -*-
"""过程指令守卫拦截器 —— 单表双形态（text / parameter）的写前校验。

优先级 55（作业定义守卫 54 之后、持久化 95 之前）：
  · text 形态：`title` / `content` 必填，参数列必须为空。
  · parameter 形态：`parameter_code` / `parameter_name` / `data_type` /
    `direction` 必填，文本列必须为空；numeric 参数校验 min ≤ target ≤ max，
    `set` 方向必须有目标值；`uom_id` 仅 numeric 可填。
  · 绑定资源须为 machine / facility / tool。

口径: 只做写前校验，不回填业务字段；唯一索引 / 部分唯一索引由迁移兜底。
"""

import logging

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.process_instruction_service import (
    ProcessInstructionError, ProcessInstructionService,
)

logger = logging.getLogger(__name__)

OBJECT = 'process_instruction'
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class ProcessInstructionGuardInterceptor(ServiceGuardInterceptor):
    """过程指令的形态 / 参数矩阵守卫。"""

    objects = (OBJECT,)
    actions = _WRITE_ACTIONS
    guard_priority = 55
    error_types = (ProcessInstructionError,)

    def _guard(self, context, params, old):
        service = ProcessInstructionService(context.data_source)
        service.validate(params, old if old else None)