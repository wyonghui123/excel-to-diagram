# -*- coding: utf-8 -*-
"""生产工单完工收货 BO Action（P2d 入口接线 / D1）。

声明于 `meta/schemas/work_order.yaml` 的 `action_runtime:`：

  · `work_order:create_completion_receipt` —— 生产工单 → 完工收货单**草稿**

口径：
  · 只建草稿，不自动过账（B2 仍冻结；过账与关单门禁
    `WO_CLOSE_COMPLETION_SHORT` 保持既有语义）；
  · 行内容（成品物料 / 数量 / 序列号）由调用方显式给：工单无成品数量字段；
  · 服务工单（order_type <> production）与已取消工单一律拒绝。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import (
    failure as _fail,
    inject_user_context,
    success as _ok,
)
from meta.core.guard_support import is_empty as _blank
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.services.work_order_service import STATUS_CANCELLED, WORK_ORDER_TABLE

logger = logging.getLogger(__name__)

RULE_NOT_PRODUCTION = 'COMPLETION_NOT_PRODUCTION'
RULE_CANCELLED = 'COMPLETION_WORK_ORDER_CANCELLED'
RULE_NO_LINES = 'COMPLETION_LINES_REQUIRED'
RULE_NO_LOCATION = 'COMPLETION_LOCATION_REQUIRED'
RULE_NOT_FOUND = 'COMPLETION_WORK_ORDER_NOT_FOUND'


def _work_order(service: ReceiptService, work_order_id: Any):
    sql, params = apply_tenant_scope(
        'SELECT * FROM %s WHERE id = ?' % WORK_ORDER_TABLE,
        [work_order_id], WORK_ORDER_TABLE, data_source=service.ds)
    rows = service.ds.query(sql, params)
    return dict(rows[0]) if rows else None


def create_completion_receipt_handler(params: Dict[str, Any],
                                      context: Any = None) -> Dict[str, Any]:
    """BO Action：生产工单 → 完工收货草稿（过账仍由收货流程人工确认）。"""
    inject_user_context()
    params = params or {}
    work_order_id = params.get('work_order_id')
    if _blank(work_order_id):
        return _fail('缺少 work_order_id', 'INVALID_ARGUMENT')
    location_id = params.get('location_id')
    if _blank(location_id):
        return _fail('缺少 location_id（完工入库库位）', RULE_NO_LOCATION)
    lines = params.get('lines') or []
    if not lines:
        return _fail('缺少 lines（成品物料/数量）', RULE_NO_LINES)

    service = ReceiptService()
    work_order = _work_order(service, work_order_id)
    if work_order is None:
        return _fail('工单不存在: %s' % work_order_id, RULE_NOT_FOUND)
    if str(work_order.get('order_type') or '').strip().lower() != 'production':
        return _fail('仅生产工单可建完工收货（当前类型：%s）'
                     % work_order.get('order_type'), RULE_NOT_PRODUCTION)
    if str(work_order.get('status') or '') == STATUS_CANCELLED:
        return _fail('已取消工单不能建完工收货', RULE_CANCELLED)

    try:
        result = service.create_from_work_order(
            work_order_id,
            location_id,
            lines,
            inventory_org_id=params.get('inventory_org_id'),
            receipt_date=params.get('receipt_date'),
            document_type_id=params.get('document_type_id'),
            remark=params.get('remark'),
            org_id=params.get('org_id') or work_order.get('org_id'),
        )
    except ReceiptError as error:
        return _fail(str(error), 'COMPLETION_RECEIPT_FAILED')
    return _ok(result, '完工收货单 %s 已生成（草稿，待过账）'
               % (result.get('receipt_no') or result.get('delivery_no')
                  or result.get('id')))