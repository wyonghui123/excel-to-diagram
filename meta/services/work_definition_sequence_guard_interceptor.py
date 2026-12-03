# -*- coding: utf-8 -*-
"""作业定义序列守卫拦截器 —— 路线分支 / 并行 / 替代的写前校验（P5）。

优先级 57（批次守卫 56 之后、持久化 95 之前）：
  · 序列写入：G1–G10（std / parallel / alternative 边界、std 工序存在性、
    branch 下 priority 唯一、批量区间、序列内工序号、图成环、边界工序归属）。
  · 工序写入：G11（被 branch/return 引用的工序号不得改号）与边界冲突。

口径: 只做写前校验，不回填业务字段；部分唯一索引由迁移兜底。
"""

import logging

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.work_definition_sequence_service import (
    WorkDefinitionSequenceError,
    WorkDefinitionSequenceService,
)

logger = logging.getLogger(__name__)

OBJECT_SEQUENCE = 'work_definition_sequence'
OBJECT_OPERATION = 'work_definition_operation'
OBJECTS = (OBJECT_SEQUENCE, OBJECT_OPERATION)
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class WorkDefinitionSequenceGuardInterceptor(ServiceGuardInterceptor):
    """作业定义序列 / 工序守卫。"""

    objects = OBJECTS
    actions = _WRITE_ACTIONS
    guard_priority = 57
    error_types = (WorkDefinitionSequenceError,)

    def _guard(self, context, params, old):
        service = WorkDefinitionSequenceService(context.data_source)
        object_id = getattr(context.meta_object, 'id', None)
        if object_id == OBJECT_SEQUENCE:
            service.validate_sequence(params, old if old else None)
        else:
            service.validate_operation(params, old if old else None)