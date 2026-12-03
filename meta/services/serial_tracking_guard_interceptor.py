# -*- coding: utf-8 -*-
"""单据序列号守卫拦截器 —— 收货 / 发运过账前置校验（P6a / P60）。

优先级 50：必须早于 ShipmentGuardInterceptor(51) 与
ReceiptGuardInterceptor(52) —— 后两者在 before_action 内直接调用
`ship_confirm()` / `post()` 完成过账副作用，晚于它们执行将失去拦截意义。
规格中的 “P60” 为编号，不是 priority 数值。

受管范围:
  receipt  —— crud_update 且目标 status = posted
  shipment —— crud_update 且目标 status = shipped

口径（§6.1）:
  · require_on_receipt / require_on_issue=1 时，link 数必须等于数量；
  · qty=1 且行内 serial_no 非空 = 快捷录入（放行，由服务登记）；
  · qty>1 且行内 serial_no 非空 = 拒绝（SERIAL_SINGLE_VALUE_WITH_MULTI_QTY）；
  · 物料未启用序列号管理却填写 serial_no = 拒绝。
"""

import logging

from meta.core.document_status import STATUS_POSTED, STATUS_SHIPPED
from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.serial_number_service import (
    SerialNumberError,
    SerialNumberService,
)

logger = logging.getLogger(__name__)

OBJECT_RECEIPT = 'receipt'
OBJECT_SHIPMENT = 'shipment'
OBJECTS = (OBJECT_RECEIPT, OBJECT_SHIPMENT)


class SerialTrackingGuardInterceptor(ServiceGuardInterceptor):
    """收货 / 发运过账的序列号前置守卫。"""

    objects = OBJECTS
    actions = ('crud_update',)
    guard_priority = 50
    error_types = (SerialNumberError,)

    def _guard(self, context, params, old):
        target = params.get('status')
        if target is None or target == old.get('status'):
            return
        document_id = getattr(context, 'object_id', None) or params.get('id')
        if document_id is None:
            return
        object_id = getattr(context.meta_object, 'id', None)
        service = SerialNumberService(context.data_source)
        if object_id == OBJECT_RECEIPT and target == STATUS_POSTED:
            service.precheck_receipt(document_id)
        elif object_id == OBJECT_SHIPMENT and target == STATUS_SHIPPED:
            service.precheck_shipment(document_id)