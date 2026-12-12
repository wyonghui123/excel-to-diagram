# -*- coding: utf-8 -*-
"""工单服务开票 BO Action（P2c 入口接线）。

声明于 `meta/schemas/work_order.yaml` 的 `action_runtime:`：

  · `work_order:invoice_service` —— 工单终算快照 → 客户发票草稿

口径：
  · 只做入口转发，业务守卫（快照必须存在、重复开票、金额对账、
    保修减免、可选运费行）全部在 `ServiceInvoiceService.create_from_work_order`；
  · 必填字段原样透传，缺字段由服务层 fail-closed 报 SVC_* 规则码。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import (
    failure as _fail,
    inject_user_context,
    success as _ok,
)
from meta.core.guard_support import is_empty as _blank
from meta.services.service_invoice_service import (
    ServiceInvoiceError,
    ServiceInvoiceService,
)

logger = logging.getLogger(__name__)


def invoice_service_handler(params: Dict[str, Any],
                            context: Any = None) -> Dict[str, Any]:
    """BO Action：工单 → 服务发票草稿（重复开票由服务层守卫拒绝）。"""
    inject_user_context()
    payload = dict(params or {})
    if _blank(payload.get('work_order_id')):
        return _fail('缺少 work_order_id', 'INVALID_ARGUMENT')
    try:
        result = ServiceInvoiceService().create_from_work_order(payload)
    except ServiceInvoiceError as error:
        return _fail(error.message, error.rule or 'SERVICE_INVOICE_FAILED')
    return _ok(result, '服务发票 %s 已生成'
               % (result.get('invoice_no') or result.get('id')))