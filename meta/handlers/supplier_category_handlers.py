# -*- coding: utf-8 -*-
"""[2026-12-05] 供应商品类授权定时作业 handler。

只做「调度上下文 → 纯函数」适配，业务逻辑在
``meta/jobs/supplier_category_jobs.py``：
  · supplier_category_expiry → run_vendor_category_expiry

作业边界捕获整批异常并转成 ``TaskResult(success=False)``，保证单个作业失败
不影响后续 cron（与生命周期 handler 同一契约）。
"""

import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.jobs import supplier_category_jobs as jobs

logger = logging.getLogger(__name__)


def _data_source(handler, context):
    return (context or {}).get('data_source') or handler.data_source


class SupplierCategoryExpiryHandler(TaskHandler):
    """供应商品类授权到期作业：过期置 expired，临期产出清单。"""

    def execute(self, params, context):
        ds = _data_source(self, context)
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        as_of = (params or {}).get('as_of')
        try:
            data = jobs.run_vendor_category_expiry(as_of, data_source=ds)
        except Exception as exc:  # noqa: BLE001 - 作业边界：整批失败返回错误信封
            logger.exception('[SupplierCategoryJob] 供应商品类到期作业失败')
            return TaskResult(success=False, error=str(exc))
        return TaskResult(success=True, data=data)