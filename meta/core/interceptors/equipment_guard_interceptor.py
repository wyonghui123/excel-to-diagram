# -*- coding: utf-8 -*-
"""设备守卫拦截器 —— 设备写入前的不变量校验。

[CPQ T3 2026-12-02] 仅做最小校验：
  equipment 创建 / 更新时，若同时填写 service_start 与 service_end，
  要求 service_end > service_start（不做暂停区间表）。

优先级 50：与销售链路无耦合，只短路处理 equipment 对象，
其余对象与动作零开销。

已知边界：只覆盖 bo_api 写路径；manage_api / Excel 导入绕过本守卫。
"""

import logging
from typing import TYPE_CHECKING

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

EQUIPMENT_OBJECT = 'equipment'
_WRITE_ACTIONS = ('crud_create', 'crud_update')


class EquipmentGuardInterceptor(Interceptor):
    """设备服务期区间校验。"""

    @property
    def priority(self) -> int:
        return 50

    def should_execute(self, context: 'ActionContext') -> bool:
        return (getattr(context.meta_object, 'id', None) == EQUIPMENT_OBJECT
                and context.action in _WRITE_ACTIONS)

    def before_action(self, context: 'ActionContext') -> None:
        data = self._effective_data(context)
        service_start = data.get('service_start')
        service_end = data.get('service_end')
        if service_start in (None, '') or service_end in (None, ''):
            return
        if str(service_end) <= str(service_start):
            raise ValidationFailedError(
                message='服务结束日期必须晚于服务开始日期',
                details=[{
                    'field_name': 'service_end',
                    'rule': 'EQ_ERR_SERVICE_PERIOD',
                    'message': 'service_end 必须 > service_start',
                    'i18n_key': '',
                    'params': {
                        'service_start': str(service_start),
                        'service_end': str(service_end),
                    },
                }],
            )

    @staticmethod
    def _effective_data(context) -> dict:
        params = dict(context.params or {})
        if context.action != 'crud_update':
            return params
        merged = dict(context.old_data or {})
        merged.update(params)
        return merged

    def after_action(self, context: 'ActionContext') -> None:
        """无后置逻辑（基类抽象方法实现）。"""
        return