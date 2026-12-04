# -*- coding: utf-8 -*-
"""[v444 2026-12-03] 战略合同定时作业 handler（Spec v1.6 §8.9）。

四个 handler 只做「调度上下文 → 纯函数」的适配，业务逻辑全部在
``meta/jobs/strategic_contract_jobs.py``：
  · contract_expiry           → run_expiry
  · contract_renewal_reminder → run_reminders
  · contract_auto_renew       → run_auto_renew
  · contract_obligation_overdue → run_obligation_overdue

单合同失败已由 job 层隔离并写入 ``failed``；这里只把整批异常转成
``TaskResult(success=False)``，保证调度器能记录失败而不中断后续 cron。
"""

import logging

from meta.core.task_handler import TaskHandler, TaskResult
from meta.jobs import strategic_contract_jobs as jobs

logger = logging.getLogger(__name__)


def _data_source(handler, context):
    return (context or {}).get('data_source') or handler.data_source


def _run(handler, params, context, func):
    """执行作业函数；``params`` 即作业的 handler_config（可带 as_of）。"""
    ds = _data_source(handler, context)
    if ds is None:
        return TaskResult(success=False, error='data_source 未注入')
    as_of = (params or {}).get('as_of')
    try:
        data = func(as_of, data_source=ds)
    except Exception as exc:  # noqa: BLE001 - 作业边界：整批失败返回错误信封
        logger.exception('[ContractJob] %s 失败', func.__name__)
        return TaskResult(success=False, error=str(exc))
    return TaskResult(success=True, data=data)


class ContractExpiryHandler(TaskHandler):
    """到期作业：published / on_hold 且过 effective_to 的合同置 expired。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_expiry)


class ContractRenewalReminderHandler(TaskHandler):
    """续约提醒：产出待提醒清单（触达由通知订阅方消费）。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_reminders)


class ContractAutoRenewHandler(TaskHandler):
    """自动续约：对 is_auto_renew 的到期合同生成续约草稿（不自动发布）。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_auto_renew)


class ContractObligationOverdueHandler(TaskHandler):
    """义务逾期：due_date 已过的 pending 义务置 overdue。"""

    def execute(self, params, context):
        return _run(self, params, context, jobs.run_obligation_overdue)


__all__ = [
    'ContractExpiryHandler',
    'ContractRenewalReminderHandler',
    'ContractAutoRenewHandler',
    'ContractObligationOverdueHandler',
]