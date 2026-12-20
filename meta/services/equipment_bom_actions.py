# -*- coding: utf-8 -*-
"""设备装配 BOM BO Action（3 个）。

声明于 `meta/schemas/equipment_bom_line.yaml` 的 `action_runtime:` 块：

  · `equipment_bom_line.register_baseline` —— 按设计 BOM 生成首次装配基线（幂等）
  · `equipment_bom_line.replace_component` —— 换件/偏差登记（旧行 REPLACED + 新行 ACTIVE）
  · `equipment_bom_line.remove_component`  —— 拆除装配位（旧行 REMOVED + 失效日期）

口径：
  · 业务写入全部委托 `EquipmentBomService`（唯一写入方），本模块只做参数收敛、
    用户上下文注入与错误翻译；校验规则不在此复制（服务 `_validate_row` 单点）；
  · 事务边界由服务层自持（`with ds.transaction()`），本模块不另开事务。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import (
    failure as _fail,
    inject_user_context,
    success as _ok,
)
from meta.core.guard_support import is_blank as _blank
from meta.services.equipment_bom_service import (
    EquipmentBomError,
    EquipmentBomService,
)

logger = logging.getLogger(__name__)


def _service() -> EquipmentBomService:
    return EquipmentBomService()


def _actor(params: Dict[str, Any], context: Any = None) -> Any:
    """审计操作人：params → context.params → context.user 依次回退。"""
    for source in (params, getattr(context, 'params', None) or {},
                   getattr(context, 'user', None) or {}):
        if isinstance(source, dict):
            for key in ('actor', 'user_id', 'operator', 'updated_by'):
                if not _blank(source.get(key)):
                    return source.get(key)
    return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


def register_baseline_handler(params: Dict[str, Any],
                              context=None) -> Dict[str, Any]:
    """BO Action：`equipment_bom_line.register_baseline`。"""
    inject_user_context()
    params = params or {}
    equipment_id = params.get('equipment_id') or params.get('id')
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'VALIDATION_ERROR')
    try:
        result = _service().register_baseline(
            equipment_id,
            structure_id=params.get('structure_id'),
            deviations=params.get('deviations'),
            effective_at=params.get('effective_at'),
            actor=_actor(params, context),
            strict=_as_bool(params.get('strict')))
    except EquipmentBomError as error:
        return _fail(str(error), error.code)
    except Exception as error:  # noqa: BLE001 - 动作回执必须收敛，不向调用方抛栈
        logger.exception('[equipment_bom_action] register_baseline 失败')
        return _fail(str(error), 'INTERNAL_ERROR')
    if result.get('idempotent'):
        return _ok(result, '设备装配基线已存在（幂等命中），新增 0 行')
    return _ok(result, '设备装配基线完成：生成 {0} 行'.format(result.get('created') or 0))


def replace_component_handler(params: Dict[str, Any],
                              context=None) -> Dict[str, Any]:
    """BO Action：`equipment_bom_line.replace_component`。"""
    inject_user_context()
    params = params or {}
    equipment_id = params.get('equipment_id') or params.get('id')
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'VALIDATION_ERROR')
    if _blank(params.get('position_no')):
        return _fail('缺少 position_no', 'VALIDATION_ERROR')
    if _blank(params.get('item_id')):
        return _fail('缺少 item_id', 'VALIDATION_ERROR')
    try:
        result = _service().replace_component(
            equipment_id,
            params.get('position_no'),
            params.get('item_id'),
            qty=params.get('qty'),
            uom_id=params.get('uom_id'),
            serial_number_id=params.get('serial_number_id'),
            source=params.get('source'),
            source_structure_line_id=params.get('source_structure_line_id'),
            deviation_reason=params.get('deviation_reason'),
            effective_at=params.get('effective_at'),
            actor=_actor(params, context))
    except EquipmentBomError as error:
        return _fail(str(error), error.code)
    except Exception as error:  # noqa: BLE001
        logger.exception('[equipment_bom_action] replace_component 失败')
        return _fail(str(error), 'INTERNAL_ERROR')
    if result.get('idempotent'):
        return _ok(result, '换件完成（幂等命中，未重复生成）')
    return _ok(result, '换件完成：位置 {0}'.format(result.get('position_no')))


def remove_component_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`equipment_bom_line.remove_component`。"""
    inject_user_context()
    params = params or {}
    equipment_id = params.get('equipment_id') or params.get('id')
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'VALIDATION_ERROR')
    if _blank(params.get('position_no')):
        return _fail('缺少 position_no', 'VALIDATION_ERROR')
    try:
        result = _service().remove_component(
            equipment_id,
            params.get('position_no'),
            effective_at=params.get('effective_at'),
            reason=params.get('reason'),
            actor=_actor(params, context))
    except EquipmentBomError as error:
        return _fail(str(error), error.code)
    except Exception as error:  # noqa: BLE001
        logger.exception('[equipment_bom_action] remove_component 失败')
        return _fail(str(error), 'INTERNAL_ERROR')
    return _ok(result, '拆除完成：位置 {0}'.format(result.get('position_no')))
