# -*- coding: utf-8 -*-
"""设备装配行守卫拦截器（spec-equipment-bom D-01 / D-11）。

规则：
  · `equipment_bom_lines` 的通用 BO create / update / delete 一律拒绝
    （DIRECT_WRITE_FORBIDDEN）——唯一写入入口是 `EquipmentBomService`
    （经 BO Action register_baseline / replace_component / remove_component）；
  · 仅当 context.system_service == 'equipment_bom_service' 时放行，并合并
    old + params 调 `EquipmentBomService._validate_row` 做不变量校验
    （valid_to IS NULL ⇔ ACTIVE、当前行唯一、source/结构行/偏差/uom/序列号）；
  · 读 / 列表 / 导出通道不拦截。
"""

import logging

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.equipment_bom_service import (
    SYSTEM_CHANNEL,
    EquipmentBomError,
    EquipmentBomService,
)

logger = logging.getLogger(__name__)

_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')
_DIRECT_WRITE_MESSAGE = (
    '设备装配行仅允许通过动作维护（register_baseline / replace_component / remove_component）')


def _detail(code, message, params=None):
    return {
        'field_name': None,
        'rule': code,
        'code': code,
        'message': message,
        'i18n_key': '',
        'params': params or {},
    }


class EquipmentBomGuardInterceptor(ServiceGuardInterceptor):
    """设备装配行单写入口守卫 + 系统通道行校验。"""

    objects = ('equipment_bom_line',)
    actions = _WRITE_ACTIONS
    guard_priority = 50
    error_types = ()

    def _guard(self, context, params, old):
        if getattr(context, 'system_service', None) != SYSTEM_CHANNEL:
            raise ValidationFailedError(
                message=_DIRECT_WRITE_MESSAGE,
                details=[_detail('DIRECT_WRITE_FORBIDDEN', _DIRECT_WRITE_MESSAGE)])
        merged = dict(old or {})
        merged.update(params or {})
        ignore_line_id = merged.get('id')
        try:
            EquipmentBomService()._validate_row(
                merged, ignore_line_id=ignore_line_id)
        except EquipmentBomError as error:
            raise ValidationFailedError(
                message=error.message,
                details=[_detail(error.code, error.message, error.details)])
