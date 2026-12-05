# -*- coding: utf-8 -*-
"""
返利结算运行动作 handler 与批处理服务（W3 / RB-16、RB-17、RB-24）
================================================================

对应 `meta/schemas/rebate_settlement_run.yaml` 的 `action_runtime` 声明：

- `check`：只读挑单与试算，不写业务表；
- `post`：按 execution_date 挑单、按合同加锁、生成并计算结算单；
- `retry`：失败运行重试（失败行保持 error，已结算行不重复生成）。

处理器约定：`(params, context) -> {'success', 'data', 'message'}`。
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.core.action_kernel import inject_user_context
from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_settlement_service import (
    CALENDAR_TABLE,
    SETTLEMENT_TABLE,
    SETTLEABLE_CONTRACT_STATUSES,
    RebateSettlementError,
    RebateSettlementService,
    _parse_date,
)
from meta.services.rebate_volume_service import RebateVolumeService

RUN_TABLE = MetadataResolver.table_name('rebate_settlement_run', 'rebate_settlement_run')
SETTLEMENT_TYPES = ('partial', 'final', 'delta')


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


class RebateSettlementRunService:
    """结算批处理：挑单 / 检查 / 正式运行 / 重试。"""

    def __init__(self, data_source: Any = None,
                 settlement_service: Optional[RebateSettlementService] = None):
        self._ds = data_source
        self._settlement = settlement_service

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            self._ds = get_data_source()
        return self._ds

    @property
    def settlement(self) -> RebateSettlementService:
        if self._settlement is None:
            self._settlement = RebateSettlementService(self.ds)
        return self._settlement

    # ------------------------------------------------------------ 挑单
    def _candidates(self, execution_date: Any,
                    contract_id: Any = None,
                    settlement_type: Optional[str] = None
                    ) -> List[Dict[str, Any]]:
        target = _parse_date(execution_date)
        rows = self.ds.find(CALENDAR_TABLE, {'status': 'open'}) or []
        picked = []
        for row in rows:
            if row.get('settlement_type') not in SETTLEMENT_TYPES:
                continue
            row_date = _parse_date(row.get('execution_date'))
            if row_date is None or target is None or row_date > target:
                continue
            if contract_id is not None and row.get('contract_id') != contract_id:
                continue
            if settlement_type and row.get('settlement_type') != settlement_type:
                continue
            picked.append(row)
        picked.sort(key=lambda r: (str(r.get('execution_date')), r.get('id')))
        return picked

    def _delta_reference(self, calendar: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        ref_type = calendar.get('reference_date_type')
        ref_date = calendar.get('reference_date')
        if ref_type not in ('final', 'delta') or not ref_date:
            return None
        rows = self.ds.find(SETTLEMENT_TABLE, {
            'contract_id': calendar.get('contract_id'),
            'period_to': str(ref_date)[:10],
        }) or []
        for row in rows:
            if row.get('settlement_type') != ref_type:
                continue
            if row.get('status') in ('posted', 'closed'):
                return row
        return None

    # ------------------------------------------------------------ 检查
    def check(self, execution_date: Any, contract_id: Any = None,
              settlement_type: Optional[str] = None) -> Dict[str, Any]:
        """只读挑单与试算；不创建快照、不写任何业务表。"""
        picked = self._candidates(execution_date, contract_id, settlement_type)
        rows = []
        for calendar in picked:
            item = {
                'calendar_id': calendar.get('id'),
                'contract_id': calendar.get('contract_id'),
                'settlement_type': calendar.get('settlement_type'),
                'period_from': calendar.get('period_from'),
                'period_to': calendar.get('period_to'),
                'execution_date': calendar.get('execution_date'),
                'action': 'would_settle',
                'reason': None,
            }
            try:
                item.update(self._preview(calendar))
            except RebateSettlementError as error:
                item.update({'action': 'skip', 'reason': error.code,
                             'message': error.message})
            except ValueError as error:
                item.update({
                    'action': 'skip',
                    'reason': getattr(error, 'code', 'PREVIEW_FAILED'),
                    'message': str(error),
                })
            rows.append(item)
        return {'execution_date': str(execution_date), 'total_count': len(rows),
                'rows': rows}

    def _preview(self, calendar: Dict[str, Any]) -> Dict[str, Any]:
        contract = self.settlement.get_contract(calendar.get('contract_id'))
        if contract.get('status') not in SETTLEABLE_CONTRACT_STATUSES:
            raise RebateSettlementError(
                'CONTRACT_NOT_SETTLEABLE',
                '合同状态不可结算: {0}'.format(contract.get('status')))
        if calendar.get('settlement_type') == 'delta':
            return {'estimated_gross': None, 'estimated_net': None}
        volume = RebateVolumeService(self.ds).aggregate(
            calendar['contract_id'],
            calendar.get('period_from'), calendar.get('period_to'))
        accrual = RebateAccrualService(self.ds)
        earned = accrual.entitled_amount(contract, volume['total_value'],
                                         role='settlement')
        return {'estimated_gross': str(earned), 'estimated_net': str(earned)}

    # ------------------------------------------------------------ 正式运行
    def post(self, execution_date: Any, contract_id: Any = None,
             settlement_type: Optional[str] = None,
             actor: Optional[str] = None) -> Dict[str, Any]:
        run = self._create_run(execution_date, contract_id, settlement_type,
                               actor)
        return self._execute(run, actor)

    def retry(self, run_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        run = self.get_run(run_id)
        if run.get('status') == 'posted':
            return {'run': run, 'rows': []}
        if run.get('status') != 'failed':
            raise RebateSettlementError(
                'INVALID_RUN_STATUS',
                '仅失败运行可重试，当前: {0}'.format(run.get('status')))
        attempt = int(run.get('attempt') or 1) + 1
        now = datetime.now().isoformat(timespec='seconds')
        self.ds.update(RUN_TABLE, run_id, {
            'status': 'created', 'attempt': attempt,
            'updated_at': now, 'updated_by': actor,
        })
        return self._execute(self.get_run(run_id), actor)

    def get_run(self, run_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id(RUN_TABLE, run_id)
        if not row:
            raise RebateSettlementError(
                'RUN_NOT_FOUND', '结算运行不存在: {0}'.format(run_id))
        return row

    def _create_run(self, execution_date: Any, contract_id: Any,
                    settlement_type: Optional[str],
                    actor: Optional[str]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec='seconds')
        day = str(execution_date)[:10]
        existing = self.ds.find(RUN_TABLE, {'execution_date': day}) or []
        row = {
            'run_no': 'RUN-{0}-{1:04d}'.format(day, len(existing) + 1),
            'execution_date': day,
            'contract_id': contract_id,
            'settlement_type': settlement_type,
            'status': 'created',
            'total_count': 0,
            'success_count': 0,
            'skipped_count': 0,
            'error_count': 0,
            'attempt': 1,
            'created_at': now,
            'updated_at': now,
            'created_by': actor,
            'updated_by': actor,
        }
        run_id = self.ds.insert(RUN_TABLE, row)
        return self.get_run(run_id)

    def _execute(self, run: Dict[str, Any], actor: Optional[str]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec='seconds')
        self.ds.update(RUN_TABLE, run['id'], {'started_at': now,
                                              'updated_at': now,
                                              'updated_by': actor})
        candidates = self._candidates(
            run['execution_date'], run.get('contract_id'),
            run.get('settlement_type'))
        results = []
        success = 0
        errors = 0

        for calendar in candidates:
            record = {
                'calendar_id': calendar.get('id'),
                'contract_id': calendar.get('contract_id'),
                'settlement_type': calendar.get('settlement_type'),
                'status': 'success',
                'settlement_id': None,
                'error': None,
            }
            lock = self.settlement.contract_lock(calendar.get('contract_id'))
            try:
                with lock:
                    settlement = self.settlement.create_settlement(
                        calendar['contract_id'],
                        calendar['settlement_type'],
                        calendar_id=calendar.get('id'),
                        reference_settlement_id=self._reference_id(calendar),
                        actor=actor)
                    if settlement.get('status') == 'draft':
                        settlement = self.settlement.calculate(
                            settlement['id'], actor=actor)
                record['settlement_id'] = settlement.get('id')
                success += 1
            except RebateSettlementError as error:
                errors += 1
                record.update({'status': 'error', 'error': error.code})
                self._calendar_error(calendar['id'], error.message, actor)
            except ValueError as error:
                errors += 1
                record.update({'status': 'error', 'error': str(error)})
                self._calendar_error(calendar['id'], str(error), actor)
            results.append(record)

        finish = datetime.now().isoformat(timespec='seconds')
        status = 'posted' if errors == 0 else 'failed'
        remark = None
        if errors:
            remark = '{0} 行失败'.format(errors)
        self.ds.update(RUN_TABLE, run['id'], {
            'status': status,
            'total_count': len(candidates),
            'success_count': success,
            'skipped_count': 0,
            'error_count': errors,
            'result_json': json.dumps(results, ensure_ascii=False),
            'remark': remark,
            'finished_at': finish,
            'updated_at': finish,
            'updated_by': actor,
        })
        return {'run': self.get_run(run['id']), 'rows': results}

    def _reference_id(self, calendar: Dict[str, Any]) -> Any:
        if calendar.get('settlement_type') != 'delta':
            return None
        ref = self._delta_reference(calendar)
        if not ref:
            raise RebateSettlementError(
                'DELTA_REFERENCE_NOT_FOUND',
                '未找到可引用的 final/delta 结算单（合同 {0} / 日期 {1}）'.format(
                    calendar.get('contract_id'), calendar.get('reference_date')))
        return ref['id']

    def _calendar_error(self, calendar_id: Any, message: str,
                        actor: Optional[str]) -> None:
        now = datetime.now().isoformat(timespec='seconds')
        self.ds.update(CALENDAR_TABLE, calendar_id, {
            'status': 'error',
            'remark': message,
            'updated_at': now,
            'updated_by': actor,
        })


# ---------------------------------------------------------------- 动作 handler

def _execution_date(params: Dict[str, Any]) -> Any:
    return params.get('execution_date') or date.today().isoformat()


def check_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """只读挑单与试算，不写业务表。"""
    inject_user_context()
    try:
        result = RebateSettlementRunService().check(
            _execution_date(params),
            params.get('contract_id'),
            params.get('settlement_type'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(result, '检查完成：{0} 行'.format(result.get('total_count')))


def post_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """挑单、加锁、生成结算单（created → posted）。"""
    inject_user_context()
    try:
        result = RebateSettlementRunService().post(
            _execution_date(params),
            params.get('contract_id'),
            params.get('settlement_type'),
            actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    run = result['run']
    return _ok(result, '运行完成：成功 {0} / 失败 {1}'.format(
        run.get('success_count'), run.get('error_count')))


def retry_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """重试失败运行（failed → created）。"""
    inject_user_context()
    run_id = params.get('run_id') or params.get('id')
    if run_id in (None, ''):
        return _fail('缺少 run_id', 'INVALID_ARGUMENT')
    try:
        result = RebateSettlementRunService().retry(
            run_id, actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    run = result['run']
    return _ok(result, '重试完成：成功 {0} / 失败 {1}'.format(
        run.get('success_count'), run.get('error_count')))