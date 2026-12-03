# -*- coding: utf-8 -*-
"""[E-Signature 2026-12-03] 电子签署定时作业

- signature_status_poll: 到期请求收敛（P0-3）+ 外部厂商状态兜底轮询（D-ES-12）。

口径：
- 只扫描进行中、非外部托管、有 provider 的请求，超过 `POLL_STALE_MINUTES`
  才调用 `query_status`；差异以 `source='poll'` 幂等落事件，可重复执行。
- 单条失败不拖垮整批（由 `poll_pending` 内部兜底）。
"""
import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.services.signature import service

logger = logging.getLogger(__name__)


class SignatureStatusPollHandler(TaskHandler):
    """兜底轮询：补齐回调丢失时的状态收敛。"""

    def execute(self, params, context):
        params = params or {}
        ds = (context or {}).get('data_source') or self.data_source
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        if params.get('tenant_id') is not None:
            tenant_id = int(params['tenant_id'])
        else:
            from meta.core.tenant_context import current_tenant_id
            tenant_id = int(current_tenant_id())
        limit = int(params.get('limit') or service.POLL_LIMIT)
        try:
            # 先收敛到期请求（P0-3），再对剩余进行中请求做兜底轮询。
            expiry = service.expire_due_requests(ds, tenant_id=tenant_id)
            result = service.poll_pending(ds, tenant_id=tenant_id, limit=limit)
        except Exception as exc:  # noqa: BLE001 - 单轮异常不中断调度
            logger.error('signature_status_poll failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        return TaskResult(success=True, data={
            'tenant_id': tenant_id,
            'expired': len(expiry['expired']),
            **result,
        })