# -*- coding: utf-8 -*-
"""[E-Signature 2026-12-03] 电子签署定时作业

- signature_expiry: 全租户到期收敛（P1，spec §3.2）。
- signature_status_poll: 外部厂商状态兜底轮询（D-ES-12）。

口径：
- 到期规则唯一实现在 `service.expire_due_requests`；`signature_expiry` 只枚举
  租户并逐个显式调用，读路径懒收敛为即时性兜底。
- 只扫描进行中、非外部托管、有 provider 的请求，超过 `POLL_STALE_MINUTES`
  才调用 `query_status`；差异以 `source='poll'` 幂等落事件，可重复执行。
- 单条失败不拖垮整批（由 `poll_pending` 内部兜底）。
"""
import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.jobs.signature_jobs import run_expire
from meta.services.signature import service

logger = logging.getLogger(__name__)


class SignatureExpiryHandler(TaskHandler):
    """全租户到期收敛：枚举活动请求租户后逐租户调用唯一到期规则。"""

    def execute(self, params, context):
        ds = (context or {}).get('data_source') or self.data_source
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        try:
            stats = run_expire(ds)
        except Exception as exc:  # noqa: BLE001 - 单轮异常不中断调度
            logger.error('signature_expiry failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        failed = stats.get('failed_tenants') or []
        if failed:
            summary = ', '.join(str(t) for t in failed[:10])
            return TaskResult(
                success=False, data=stats,
                error='到期收敛失败租户: %s%s'
                      % (summary, ' ...' if len(failed) > 10 else ''))
        return TaskResult(success=True, data=stats)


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
            result = service.poll_pending(ds, tenant_id=tenant_id, limit=limit)
        except Exception as exc:  # noqa: BLE001 - 单轮异常不中断调度
            logger.error('signature_status_poll failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        return TaskResult(success=True, data={
            'tenant_id': tenant_id,
            **result,
        })