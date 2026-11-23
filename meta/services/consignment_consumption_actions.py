# -*- coding: utf-8 -*-
"""寄售消耗 BO Action（spec-supplier-consignment-2026-11-20 §5 / §13 S5）。

声明于 `meta/schemas/consignment_consumption.yaml` 的 `action_runtime:` 块，共 3 个：

  · `consignment_consumption.create`  —— 建草稿消耗单（幂等键唯一）
  · `consignment_consumption.confirm` —— 草稿 → 已确认（唯一写库存的转换）
  · `consignment_consumption.reverse` —— 已确认 → 已红冲（未结算才允许）

口径：不新增路由，前端走既有 BO 动作通道；状态迁移由 YAML 的
`rules: state_transition` 声明，服务内不写额外状态机。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.services.consignment_consumption_service import (
    ConsignmentConsumptionError,
    ConsignmentConsumptionService,
)
from meta.services.inventory_guard_service import InventoryError

logger = logging.getLogger(__name__)


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _consumption_id(params: Dict[str, Any]) -> Any:
    return (params.get('consumption_id') or params.get('consignment_id')
            or params.get('id'))


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _set_user_context() -> None:
    """写入审计日志的用户上下文（无请求上下文时静默跳过）。"""
    return inject_user_context()
def _handle(service_call, success_message):
    try:
        result = service_call()
    except ConsignmentConsumptionError as error:
        return _fail(error.message, error.rule or 'CONSIGN_FAILED')
    except InventoryError as error:
        return _fail(error.message, error.code)
    return _ok(result, success_message(result))


def create_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_consumption.create`（幂等键幂等）。"""
    _set_user_context()
    service = ConsignmentConsumptionService()
    return _handle(
        lambda: service.create(params or {}),
        lambda result: '寄售消耗单 %s 已创建' % result.get('consumption_no'))


def confirm_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_consumption.confirm`（写库存 + 价格快照）。"""
    _set_user_context()
    params = params or {}
    consumption_id = _consumption_id(params)
    if _blank(consumption_id) and _blank(params.get('consumption_no')):
        return _fail('缺少 consumption_id', 'INVALID_ARGUMENT')
    service = ConsignmentConsumptionService()
    return _handle(
        lambda: service.confirm(
            consumption_id=consumption_id,
            consumption_no=params.get('consumption_no'),
            transaction_date=params.get('transaction_date')),
        lambda result: ('寄售消耗单 %s 已确认'
                        % result.get('consumption_no')))


def reverse_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_consumption.reverse`（生成反向分录）。"""
    _set_user_context()
    params = params or {}
    consumption_id = _consumption_id(params)
    if _blank(consumption_id) and _blank(params.get('consumption_no')):
        return _fail('缺少 consumption_id', 'INVALID_ARGUMENT')
    service = ConsignmentConsumptionService()
    return _handle(
        lambda: service.reverse(
            consumption_id=consumption_id,
            consumption_no=params.get('consumption_no'),
            reason=params.get('reason') or params.get('remark') or '',
            transaction_date=params.get('transaction_date')),
        lambda result: ('寄售消耗单 %s 已红冲'
                        % result.get('consumption_no')))
