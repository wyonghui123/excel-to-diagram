# -*- coding: utf-8 -*-
"""[W2/W3 2026-12-02] 返利域定时作业

- rebate_accrual: 按应计日历 execution_date 挑单计提（TBD-11，重跑幂等）。
- rebate_expiry: 合同到期置 expired。
- rebate_settlement: 按结算日历 execution_date 批量生成结算单。
"""
import logging
from datetime import date

from meta.core.task_handler import TaskHandler, TaskResult
from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_contract_service import RebateContractService
from meta.services.rebate_settlement_run_service import RebateSettlementRunService

logger = logging.getLogger(__name__)

CONTRACT_TABLE = 'rebate_contract'


def _data_source(handler, context):
    return (context or {}).get('data_source') or handler.data_source


class RebateAccrualHandler(TaskHandler):
    """按应计日历 execution_date 挑单计提；单行失败不影响其他行（TBD-11）。"""

    def execute(self, params, context):
        params = params or {}
        ds = _data_source(self, context)
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        service = RebateAccrualService(ds)
        as_of = params.get('as_of') or date.today().isoformat()
        actor = params.get('actor') or 'system'
        accrued = skipped = 0
        errors = []
        try:
            contracts = ds.find(CONTRACT_TABLE, {'status': 'released'}) or []
            due_rows = service.due_calendar(as_of)
            for row in due_rows:
                try:
                    result = service.accrue_calendar_row(row, actor=actor)
                    if result.get('calendar_status') == 'accrued':
                        accrued += 1
                    else:
                        skipped += 1
                except Exception as exc:  # 单行业务异常不拖垮整批
                    logger.warning(
                        'rebate_accrual calendar %s failed: %s',
                        row.get('id'), exc)
                    errors.append({
                        'calendar_id': row.get('id'),
                        'contract_id': row.get('contract_id'),
                        'period_code': row.get('period_code'),
                        'error': str(exc),
                    })
        except Exception as exc:
            logger.error('rebate_accrual handler failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        return TaskResult(success=True, data={
            'as_of': as_of,
            'contracts': len(contracts),
            'due': len(due_rows),
            'accrued': accrued,
            'skipped': skipped,
            'errors': errors,
        })


class RebateExpiryHandler(TaskHandler):
    """到期作业：released/locked 且 valid_to 早于今天 → expired。"""

    def execute(self, params, context):
        params = params or {}
        ds = _data_source(self, context)
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        service = RebateContractService(ds)
        as_of = params.get('as_of') or date.today().isoformat()
        actor = params.get('actor') or 'system'
        try:
            expired = service.expire_contracts(as_of=as_of, actor=actor)
        except Exception as exc:
            logger.error('rebate_expiry handler failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        return TaskResult(success=True, data={
            'as_of': as_of,
            'expired': len(expired),
            'contract_ids': [row.get('id') for row in expired],
        })


class RebateSettlementHandler(TaskHandler):
    """结算作业：按 execution_date 挑单并生成结算单（重跑幂等）。"""

    def execute(self, params, context):
        params = params or {}
        ds = _data_source(self, context)
        if ds is None:
            return TaskResult(success=False, error='data_source 未注入')
        service = RebateSettlementRunService(ds)
        execution_date = params.get('as_of') or date.today().isoformat()
        actor = params.get('actor') or 'system'
        try:
            result = service.run_batch(execution_date, actor=actor)
        except Exception as exc:  # noqa: BLE001 - 作业边界：整批失败返回错误信封
            logger.error('rebate_settlement handler failed: %s', exc)
            return TaskResult(success=False, error=str(exc))
        run = result.get('run') or {}
        return TaskResult(success=True, data={
            'execution_date': execution_date,
            'run_id': run.get('id'),
            'status': run.get('status'),
            'total': run.get('total_count'),
            'success': run.get('success_count'),
            'errors': run.get('error_count'),
        })