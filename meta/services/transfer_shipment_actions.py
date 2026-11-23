# -*- coding: utf-8 -*-
"""调拨发货单 BO Action（TBD-3 独立发货单）。

声明于 `meta/schemas/transfer_shipment.yaml` 的 `action_runtime:` 块，共 3 个：

  · `transfer_shipment.create` —— 建草稿发货单（取号 + 行校验，不动已发量）
  · `transfer_shipment.post`   —— 草稿 → 已过账（调 TO ship 累加已发量）
  · `transfer_shipment.cancel` —— 草稿 → 已取消

口径:
  · 业务写入（`TransferShipmentService`）在 `ds.transaction()` 内完成，
    异常即整体回滚；`post` 内 ship 失败时发货单保持 draft。
  · 不新增 REST 路由，前端走既有 BO 动作通道。
"""

import logging
from typing import Any, Dict, List

from meta.core.action_kernel import (
    ActionFailure,
    ActionSpec,
    run as run_action,
)
from meta.services.transfer_order_service import TransferOrderError
from meta.services.transfer_shipment_service import (
    TransferShipmentError,
    TransferShipmentService,
)

logger = logging.getLogger(__name__)

# [P3-1] 回执 / ID 解析 / 用户上下文收敛到 action_kernel，本文件只留领域逻辑。
_SHIPMENT_ID_PARAMS = ('shipment_id', 'transfer_shipment_id', 'id')


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _shipment_spec(action: str) -> ActionSpec:
    return ActionSpec(
        action_ref='transfer_shipment.{0}'.format(action),
        object_type='transfer_shipment',
        id_params=_SHIPMENT_ID_PARAMS,
        missing_id_code='INVALID_ARGUMENT',
    )


def _create_lines(params: Dict[str, Any]) -> List[Dict[str, Any]]:
    lines = params.get('lines')
    if lines is None:
        lines = params.get('shipment_lines')
    return list(lines or [])


def create_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`transfer_shipment.create`（建草稿发货单）。"""
    params = params or {}

    def _execute(_ignored):
        transfer_order_id = params.get('transfer_order_id')
        if _blank(transfer_order_id):
            raise ActionFailure('缺少 transfer_order_id', 'INVALID_ARGUMENT')
        lines = _create_lines(params)
        if not lines:
            raise ActionFailure(
                '发货单至少需要一行（transfer_order_line_id + qty）', 'INVALID_ARGUMENT')
        return TransferShipmentService().create(
            transfer_order_id,
            params.get('ship_date'),
            lines,
            carrier_name=params.get('carrier_name'),
            waybill_no=params.get('waybill_no'),
            remark=params.get('remark'),
        )

    return run_action(
        ActionSpec(action_ref='transfer_shipment.create'), params, _execute,
        domain_errors=(TransferShipmentError,),
        domain_code='TRS_CREATE_FAILED',
        unexpected_code='TRS_CREATE_FAILED',
        ok_message_builder=lambda d: '已生成发货单 %s' % (d or {}).get('shipment_no'),
    )


def post_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`transfer_shipment.post`（draft → posted）。"""
    return run_action(
        _shipment_spec('post'), params or {},
        lambda shipment_id: TransferShipmentService().post(shipment_id),
        domain_errors=(TransferShipmentError, TransferOrderError),
        missing_id_message='缺少 shipment_id',
        domain_code='TRS_POST_FAILED',
        unexpected_code='TRS_POST_FAILED',
        ok_message_builder=lambda d: '发货单 %s 已过账' % (d or {}).get('shipment_no'),
    )


def cancel_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`transfer_shipment.cancel`（draft → cancelled）。"""
    return run_action(
        _shipment_spec('cancel'), params or {},
        lambda shipment_id: TransferShipmentService().cancel(shipment_id),
        domain_errors=(TransferShipmentError,),
        missing_id_message='缺少 shipment_id',
        domain_code='TRS_CANCEL_FAILED',
        unexpected_code='TRS_CANCEL_FAILED',
        ok_message_builder=lambda d: '发货单 %s 已取消' % (d or {}).get('shipment_no'),
    )
