# -*- coding: utf-8 -*-
"""人员证件到期扫描作业处理器（HCM P0-1，code=`person_credential_expiry`）。

到期规则唯一实现在 ``meta.services.person_credential_service``；
本处理器只负责数据源注入与失败汇总。
"""
import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.jobs.person_credential_jobs import run_expire

logger = logging.getLogger(__name__)


class PersonCredentialExpiryHandler(TaskHandler):
    """全租户证件到期扫描：过期置态 + 90/60/30 天提醒事件。"""

    def execute(self, params, context):
        ds = (context or {}).get('data_source') or self.data_source
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        as_of = (params or {}).get('as_of')
        try:
            stats = run_expire(ds, as_of=as_of)
        except Exception as exc:  # noqa: BLE001 - 单轮异常不中断调度
            logger.error('person_credential_expiry failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        failed = stats.get('failed_tenants') or []
        if failed:
            summary = ', '.join(str(t) for t in failed[:10])
            return TaskResult(
                success=False, data=stats,
                error='证件到期扫描失败租户: %s%s'
                      % (summary, ' ...' if len(failed) > 10 else ''))
        return TaskResult(success=True, data=stats)