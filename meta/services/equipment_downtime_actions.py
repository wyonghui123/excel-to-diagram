# -*- coding: utf-8 -*-
"""设备停机 BO Action（设备运行时 P1）。

声明于 `meta/schemas/equipment.yaml` 的 `action_runtime:` 块，共 2 个：

  · `equipment.open_downtime`  —— 开停机（进行中，回写运行状态）
  · `equipment.close_downtime` —— 关停机（结束进行中事件）

口径：
  · 业务写入全部委托 `EquipmentDowntimeService`（唯一写入方），本模块只做参数
    收敛、用户上下文注入与错误翻译；
  · 事务边界由服务层自持（`with ds.transaction()`），本模块不另开事务；
  · 取号在服务内部事务外完成（编号引擎硬约束）；
  · `source` 由调用方指定，手工动作默认 `MANUAL`，工单钩子传 `WORK_ORDER`。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.services.equipment_downtime_service import (
    EquipmentDowntimeService,
    EquipmentRuntimeError,
)

logger = logging.getLogger(__name__)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _equipment_id(params: Dict[str, Any]) -> Any:
    return params.get('equipment_id') or params.get('id')


def _as_int(value: Any) -> Any:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _service() -> EquipmentDowntimeService:
    return EquipmentDowntimeService()


def open_downtime_handler(params: Dict[str, Any],
                          context=None) -> Dict[str, Any]:
    """BO Action：`equipment.open_downtime`（开停机）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')

    try:
        result = _service().open(
            equipment_id,
            downtime_type=params.get('downtime_type') or 'unplanned',
            start_at=params.get('start_at'),
            reason_code=params.get('reason_code'),
            reason_code_id=_as_int(params.get('reason_code_id')),
            work_order_id=_as_int(params.get('work_order_id')),
            source=params.get('source') or 'MANUAL',
            comment=params.get('comment'))
    except EquipmentRuntimeError as error:
        return _fail(str(error), error.code)
    return _ok(result, '停机已开始：{0}'.format(
        (result.get('downtime') or {}).get('downtime_no') or ''))


def close_downtime_handler(params: Dict[str, Any],
                           context=None) -> Dict[str, Any]:
    """BO Action：`equipment.close_downtime`（关停机）。"""
    inject_user_context()
    downtime_id = params.get('downtime_id') or params.get('id')
    if _blank(downtime_id):
        return _fail('缺少 downtime_id', 'INVALID_ARGUMENT')

    try:
        result = _service().close(
            downtime_id,
            end_at=params.get('end_at'),
            reason_code=params.get('reason_code'),
            reason_code_id=_as_int(params.get('reason_code_id')),
            comment=params.get('comment'))
    except EquipmentRuntimeError as error:
        return _fail(str(error), error.code)
    return _ok(result, '停机已结束（{0}）'.format(result.get('end_at') or ''))