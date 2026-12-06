# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同义务服务（P2）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §8.6 / §8.9（AC-14）

语义:
  · 门禁：`contract_type.is_obligation_enabled=true` 且合同 `published`；
  · 义务 `pending → done / waived`，到期未完成由 `run_overdue` 置 `overdue`；
  · 义务只写审计，不影响合同状态机与版本（不触碰 contracts 行）。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.action_kernel import inject_user_context
from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

OBJECT = 'contract_obligation'
TABLE = 'contract_obligations'
STATUS_PENDING = 'pending'
STATUS_TERMINAL = ('done', 'waived')

#: 允许外部创建的字段（状态 / 完成时间由状态机维护）
CREATE_FIELDS = (
    'obligation_type', 'title', 'due_date', 'amount', 'responsible_id',
    'source_snapshot_id',
)
REQUIRED_FIELDS = ('obligation_type', 'title', 'due_date')


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _as_date(now: Any) -> date:
    if now is None:
        return date.today()
    if isinstance(now, datetime):
        return now.date()
    if isinstance(now, date):
        return now
    return date.fromisoformat(str(now)[:10])


class ContractObligationService:
    """义务创建 / 完成 / 豁免 / 逾期；依赖可注入。"""

    def __init__(self, data_source=None, framework=None):
        self._ds = data_source
        self._framework = framework

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def framework(self):
        if self._framework is None:
            from meta.core.bo_framework import bo_framework
            self._framework = bo_framework
        return self._framework

    # ------------------------------------------------------------------ 创建
    def create(self, contract_id: Any, payload: Optional[Dict[str, Any]] = None
               ) -> Dict[str, Any]:
        payload = payload or {}
        contract = self._load_contract(contract_id)
        if str(contract.get('status') or '') != 'published':
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_PUBLISHED,
                '合同未发布，不能创建义务',
                {'contract_id': contract_id})

        contract_type = self._load_contract_type(
            contract.get('contract_type_id'))
        if not _truthy(contract_type.get('is_obligation_enabled')):
            raise ContractError(
                ContractErrorCode.OBLIGATION_DISABLED,
                '合同类型未启用义务跟踪',
                {'contract_id': contract_id,
                 'contract_type_id': contract.get('contract_type_id')})

        missing = [key for key in REQUIRED_FIELDS
                   if payload.get(key) in (None, '')]
        if missing:
            raise ContractError(
                ContractErrorCode.OBLIGATION_STATE_INVALID,
                '缺少义务必填字段: {0}'.format(', '.join(missing)),
                {'missing': missing})

        data = {key: payload.get(key) for key in CREATE_FIELDS
                if payload.get(key) is not None}
        data.update({'contract_id': contract_id, 'status': STATUS_PENDING})

        result = self.framework.execute(OBJECT, 'crud_create', data)
        if not getattr(result, 'success', False):
            raise ContractError(
                ContractErrorCode.OBLIGATION_STATE_INVALID,
                '创建义务失败: {0}'.format(
                    getattr(result, 'message', None) or '未知错误'),
                {'contract_id': contract_id})
        created = getattr(result, 'data', None) or {}
        return {'obligation_id': created.get('id'),
                'contract_id': contract_id, 'status': STATUS_PENDING}

    # ------------------------------------------------------------ 完成 / 豁免
    def complete(self, obligation_id: Any) -> Dict[str, Any]:
        return self._finish(obligation_id, 'complete', 'done')

    def waive(self, obligation_id: Any) -> Dict[str, Any]:
        return self._finish(obligation_id, 'waive', 'waived')

    def _finish(self, obligation_id: Any, action: str,
                target_status: str) -> Dict[str, Any]:
        row = self._load_obligation(obligation_id)
        current = str(row.get('status') or '')
        if current == target_status:
            return {'obligation_id': obligation_id, 'status': target_status,
                    'already_' + target_status: True}
        if current in STATUS_TERMINAL:
            raise ContractError(
                ContractErrorCode.OBLIGATION_STATE_INVALID,
                '义务已处于终态 {0}，不能置 {1}'.format(current, target_status),
                {'obligation_id': obligation_id, 'status': current})
        try:
            apply_state(self.ds, OBJECT, TABLE, action, obligation_id,
                        record=row,
                        extra_fields={'completed_at':
                                      datetime.now().isoformat()},
                        updated_at_column=None)
        except ContractError:
            raise
        except Exception as error:  # noqa: BLE001 - 统一转业务错误码
            raise ContractError(
                ContractErrorCode.OBLIGATION_STATE_INVALID,
                '义务状态推进失败: {0}'.format(error),
                {'obligation_id': obligation_id, 'status': current})
        return {'obligation_id': obligation_id, 'status': target_status}

    # ------------------------------------------------------------------ 逾期
    def run_overdue(self, now: Any = None) -> Dict[str, Any]:
        """把 `due_date < today` 的 `pending` 义务置 `overdue`。"""
        run_date = _as_date(now)
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contract_obligations WHERE status = ? '
            'AND due_date IS NOT NULL AND date(due_date) < date(?) '
            'ORDER BY due_date',
            [STATUS_PENDING, run_date.isoformat()], TABLE,
            data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)

        changed: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        for row in rows or []:
            obligation_id = row.get('id')
            try:
                apply_state(self.ds, OBJECT, TABLE, 'mark_overdue',
                            obligation_id, record=row, updated_at_column=None)
            except Exception as error:  # noqa: BLE001 - 单条失败不影响整批
                logger.warning('[ContractObligation] overdue 失败 id=%s: %s',
                               obligation_id, error)
                failed.append({
                    'obligation_id': obligation_id,
                    'code': getattr(error, 'code',
                                    ContractErrorCode.OBLIGATION_STATE_INVALID),
                    'error': str(error),
                })
            else:
                changed.append({'obligation_id': obligation_id,
                                'contract_id': row.get('contract_id')})

        logger.info('[ContractObligation] overdue run=%s changed=%s failed=%s',
                    run_date, len(changed), len(failed))
        return {'run_date': run_date.isoformat(), 'scanned': len(rows or []),
                'changed': len(changed), 'obligations': changed,
                'failed': failed}

    # ------------------------------------------------------------------ 读取
    def _load_contract(self, contract_id: Any) -> Dict[str, Any]:
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contracts WHERE id = ?', [contract_id],
            'contracts', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        if not rows:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '合同不存在: {0}'.format(contract_id),
                {'contract_id': contract_id})
        return rows[0]

    def _load_contract_type(self, type_id: Any) -> Dict[str, Any]:
        if type_id in (None, ''):
            return {}
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contract_types WHERE id = ?', [type_id],
            'contract_types', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        return rows[0] if rows else {}

    def _load_obligation(self, obligation_id: Any) -> Dict[str, Any]:
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contract_obligations WHERE id = ?',
            [obligation_id], TABLE, data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        if not rows:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '义务不存在: {0}'.format(obligation_id),
                {'obligation_id': obligation_id})
        return rows[0]


# ---------------------------------------------------------------------- BO Action
def _receipt(data: Dict[str, Any], message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message, 'code': 'OK'}


def _error_receipt(error: ContractError) -> Dict[str, Any]:
    return error.to_receipt()


def obligation_create_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract_obligation.create`。"""
    inject_user_context()
    params = params or {}
    contract_id = (params.get('contract_id') or params.get('contract')
                   or params.get('id'))
    if contract_id in (None, ''):
        return ContractError(ContractErrorCode.ACTION_ERROR,
                             '缺少 contract_id').to_receipt()
    try:
        data = ContractObligationService().create(contract_id, params)
        return _receipt(data, '创建义务成功')
    except ContractError as error:
        return _error_receipt(error)
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractObligation] create 失败 contract=%s',
                         contract_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}


def _finish_handler(action_name: str):
    def handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
        inject_user_context()
        params = params or {}
        obligation_id = (params.get('obligation_id') or params.get('id'))
        if obligation_id in (None, ''):
            return ContractError(ContractErrorCode.ACTION_ERROR,
                                 '缺少 obligation_id').to_receipt()
        try:
            service = ContractObligationService()
            if action_name == 'complete':
                data = service.complete(obligation_id)
                message = '义务已完成'
            else:
                data = service.waive(obligation_id)
                message = '义务已豁免'
            return _receipt(data, message)
        except ContractError as error:
            return _error_receipt(error)
        except Exception as error:  # noqa: BLE001 - 统一转动作失败回执
            logger.exception('[ContractObligation] %s 失败 id=%s',
                             action_name, obligation_id)
            return {'success': False, 'data': None, 'message': str(error),
                    'code': ContractErrorCode.ACTION_ERROR}
    return handler


obligation_complete_handler = _finish_handler('complete')
obligation_waive_handler = _finish_handler('waive')


__all__ = [
    'ContractObligationService', 'obligation_create_handler',
    'obligation_complete_handler', 'obligation_waive_handler',
]