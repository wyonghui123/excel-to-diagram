# -*- coding: utf-8 -*-
"""[2026-12-05] 供应商生命周期定时作业 handler。

三个 handler 只做「调度上下文 → 纯函数」的适配，业务逻辑全部在
``meta/jobs/supplier_lifecycle_jobs.py``：
  · supplier_qualification_expiry → run_qualification_expiry
  · supplier_blacklist_expiry     → run_blacklist_expiry
  · supplier_temporary_expiry     → run_temporary_expiry

作业边界捕获整批异常并转成 ``TaskResult(success=False)``，保证单个作业失败
不影响后续 cron（与战略合同 handler 同一契约）。
"""

import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.jobs import supplier_lifecycle_jobs as jobs

logger = logging.getLogger(__name__)


def _data_source(handler, context):
    return (context or {}).get('data_source') or handler.data_source


def _run(handler, params, context, func):
    ds = _data_source(handler, context)
    if ds is None:
        return TaskResult(success=False, error='data_source 未注入')
    as_of = (params or {}).get('as_of')
    try:
        data = func(as_of, data_source=ds)
    except Exception as exc:  # noqa: BLE001 - 作业边界：整批失败返回错误信封
        logger.exception('[SupplierJob] %s 失败', func.__name__)
        return TaskResult(success=False, error=str(exc))
    return TaskResult(success=True, data=data)


class SupplierQualificationExpiryHandler(TaskHandler):
    """资质到期作业：过期置 expired，提醒窗口内置 expiring 并产出待办清单。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_qualification_expiry)


class SupplierBlacklistExpiryHandler(TaskHandler):
    """黑名单到期作业：到期置 expired 并级联关系退出。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_blacklist_expiry)


class SupplierTemporaryExpiryHandler(TaskHandler):
    """临时供应商到期作业：到期回退 prospective 并产出临期预警清单。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_temporary_expiry)