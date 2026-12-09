# -*- coding: utf-8 -*-
"""[T18 2026-12-09] 退款三方对账日任务。

口径（spec v39 §6.6.9）:
  - 退货行应退 = L1 已过账贷项 = L1 成功退款（容差 0.01 / 币种）；
  - 仅收敛超过 T+3 的退货行，差异逐条进 ops 告警（system_alert_log）；
  - 只读跑批，业务表零写入。
"""

import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.services.sales_order_refund_service import reconcile_refunds

logger = logging.getLogger(__name__)


class SalesRefundReconcileHandler(TaskHandler):
    """全租户退款三方对账。"""

    def execute(self, params, context):
        params = params or {}
        ds = (context or {}).get('data_source') or self.data_source
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        tenant_id = params.get('tenant_id')
        try:
            result = reconcile_refunds(
                ds=ds,
                tenant_id=int(tenant_id) if tenant_id is not None else None,
                grace_days=int(params.get('grace_days') or 3),
            )
        except Exception as exc:  # noqa: BLE001 - 单轮异常不中断调度
            logger.error('sales_refund_reconcile failed: %s', exc)
            return TaskResult(success=False, error=str(exc))

        data = result.get('data') or {}
        if data.get('diff_count'):
            return TaskResult(
                success=False, data=data,
                error='退款对账差异 %s 条' % data['diff_count'])
        return TaskResult(success=True, data=data)