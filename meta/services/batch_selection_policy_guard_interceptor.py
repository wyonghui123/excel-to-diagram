# -*- coding: utf-8 -*-
"""批次选择策略守卫拦截器 —— rule_json / 范围 / 优先级的写前校验（P5）。

优先级 58（序列守卫 57 之后、持久化 95 之前）：
  · rule_json v1 白名单（只允许 batches 物理列，EAV 特性拒绝）。
  · scope_ref 目标表存在性。
  · 同 (scope_type, scope_ref) 下 active priority 唯一。

口径: 只做写前校验；唯一索引由迁移兜底。
"""

import logging

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.batch_selection_policy_service import (
    BatchSelectionPolicyError,
    BatchSelectionPolicyService,
)

logger = logging.getLogger(__name__)

OBJECT = 'batch_selection_policy'
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class BatchSelectionPolicyGuardInterceptor(ServiceGuardInterceptor):
    """批次选择策略守卫。"""

    objects = (OBJECT,)
    actions = _WRITE_ACTIONS
    guard_priority = 58
    error_types = (BatchSelectionPolicyError,)

    def _guard(self, context, params, old):
        service = BatchSelectionPolicyService(context.data_source)
        service.validate_policy(params, old if old else None)