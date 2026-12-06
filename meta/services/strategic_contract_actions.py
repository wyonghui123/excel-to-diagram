# -*- coding: utf-8 -*-
"""[v441 2026-12-03] 战略合同域业务动作：续约（renew）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md §8.5（D-SC-09）

续约语义:
  1. 旧合同状态必须为 published / expired；
  2. 新建合同（复制头：相对方 / 币种 / 组织 / 负责人 / 类型 / 模板版本），
     新合同进入 draft，独立走审批；
  3. 新合同写 previous_contract_id 指向旧合同；
  4. 旧合同按声明迁移 published|expired → renewed；
  5. 取号必须在事务外完成（编号序列引擎要求独立事务）。

与通用动作的边界:
  其余动作（submit / publish / terminate / hold / resume / cancel /
  start_amendment / submit_amendment / close / reject / expire）都是纯状态迁移，
  由 action_runtime 的通用执行器承接；只有续约需要跨对象写新合同，故用 handler。
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, datetime
from typing import Any, Dict, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.core.action_kernel import inject_user_context
from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

CONTRACT_OBJECT = 'contract'
CONTRACT_TABLE = MetadataResolver.table_name('contract', 'contracts')
STATUS_RENEWABLE = ('published', 'expired')

# 续约新合同复制的头字段（业务键 / 编号 / 版本 / 状态一律不复制）
COPY_FIELDS = (
    'contract_type_id', 'counterparty_type', 'customer_id', 'supplier_id',
    'counterparty_name', 'org_id', 'owner_id', 'currency_id', 'amount',
    'source_template_version_id', 'title',
)


class StrategicContractError(ContractError):
    """战略合同动作的可预期失败（参数 / 状态 / 前置条件）。

    错误码统一由 meta.core.contract_errors 维护（D-SC-15）；
    保留 (message, code) 参数顺序以兼容既有调用点。
    """

    def __init__(self, message: str, code: str = ContractErrorCode.ACTION_ERROR):
        super().__init__(code, message)


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _add_months(value: date, months: int) -> date:
    index = value.month - 1 + months
    year = value.year + index // 12
    month = index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


class StrategicContractActions:
    """续约动作服务；依赖可注入，便于内存库单测。"""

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

    # ------------------------------------------------------------------ 读
    def _load_contract(self, contract_id: Any) -> Dict[str, Any]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM contracts WHERE id = ?', [contract_id],
            CONTRACT_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise StrategicContractError(
                '合同不存在: %s' % contract_id, ContractErrorCode.CONTRACT_NOT_FOUND)
        return rows[0]

    def _load_type(self, type_id: Any) -> Dict[str, Any]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM contract_types WHERE id = ?', [type_id],
            'contract_types', data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise StrategicContractError(
                '合同类型不存在: %s' % type_id, ContractErrorCode.CONTRACT_TYPE_NOT_FOUND)
        return rows[0]

    # ------------------------------------------------------------------ 写
    def renew(self, contract_id: Any, effective_from: Any = None,
              effective_to: Any = None,
              title: Optional[str] = None) -> Dict[str, Any]:
        """续约：新建合同 + 旧合同置 renewed。"""
        old = self._load_contract(contract_id)
        status = str(old.get('status') or '')
        if status not in STATUS_RENEWABLE:
            raise StrategicContractError(
                '合同 %s 当前状态 %s，不能续约'
                % (old.get('contract_no'), status), ContractErrorCode.RENEWAL_STATE_INVALID)

        contract_type = self._load_type(old.get('contract_type_id'))
        term_months = int(contract_type.get('renewal_term_months') or 12)

        old_to = _as_date(old.get('effective_to'))
        new_from = _as_date(effective_from) or (
            date.fromordinal(old_to.toordinal() + 1) if old_to else date.today())
        new_to = _as_date(effective_to) or _add_months(new_from, term_months)
        if new_to < new_from:
            raise StrategicContractError(
                '续约合同结束日不得早于生效日', ContractErrorCode.RENEWAL_DATE_INVALID)

        # 取号必须早于事务（序列引擎要求独立事务）
        from meta.services.document_number_service import DocumentNumberService
        contract_no = DocumentNumberService(self.ds).allocate_for(
            CONTRACT_OBJECT,
            {'contract_type_id': old.get('contract_type_id'),
             'effective_from': new_from.isoformat()},
            required=True)
        if not contract_no:
            raise StrategicContractError(
                '合同类型未绑定编号序列，无法续约', ContractErrorCode.RENEWAL_NUMBER_UNAVAILABLE)

        data = {key: old.get(key) for key in COPY_FIELDS
                if old.get(key) is not None}
        data.update({
            'contract_no': contract_no,
            'title': title or old.get('title'),
            'effective_from': new_from.isoformat(),
            'effective_to': new_to.isoformat(),
            'status': 'draft',
            'previous_contract_id': old.get('id'),
            'is_signature_required': 1 if contract_type.get('is_signature_required') else 0,
        })

        with self.framework.transaction():
            # 并发续约守卫：DB 侧 uq_contracts_previous 唯一索引兜底，
            # 这里先给出可读错误，避免把唯一约束异常直接抛到上层
            existing_sql, existing_params = apply_tenant_scope(
                'SELECT id, contract_no FROM contracts '
                'WHERE previous_contract_id = ? LIMIT 1',
                [old.get('id')], CONTRACT_TABLE, data_source=self.ds)
            existing = self.ds.query(existing_sql, existing_params)
            if existing:
                raise StrategicContractError(
                    '合同 %s 已存在续约合同 %s，不能重复续约'
                    % (old.get('contract_no'),
                       existing[0].get('contract_no')),
                    ContractErrorCode.RENEWAL_STATE_INVALID)
            created = self.framework.execute(
                CONTRACT_OBJECT, 'crud_create', data)
            if not created or not created.success:
                message = str(getattr(created, 'message', '') or '')
                if 'UNIQUE' in message.upper() or 'uq_contracts_previous' in message:
                    raise StrategicContractError(
                        '合同 %s 已存在续约合同（并发续约被拒绝）'
                        % old.get('contract_no'),
                        ContractErrorCode.RENEWAL_STATE_INVALID)
                raise StrategicContractError(
                    '创建续约合同失败: %s' % (message or '未知错误'),
                    ContractErrorCode.RENEWAL_CREATE_FAILED)
            new_id = (created.data or {}).get('id')

            from meta.core.state_action import apply_state
            apply_state(self.ds, CONTRACT_OBJECT, CONTRACT_TABLE, 'renew',
                        old.get('id'), record=old, updated_at_column=None)

        return {
            'old_contract_id': old.get('id'),
            'new_contract_id': new_id,
            'contract_no': contract_no,
            'status': 'renewed',
        }


# ---------------------------------------------------------------------- BO Action
def renew_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract.renew`。"""
    inject_user_context()
    contract_id = (params.get('contract_id') or params.get('contract')
                   or params.get('id'))
    if contract_id in (None, ''):
        return {'success': False, 'data': None, 'message': '缺少 contract_id',
                'code': ContractErrorCode.INVALID_ARGUMENT}
    try:
        data = StrategicContractActions().renew(
            contract_id,
            effective_from=params.get('effective_from'),
            effective_to=params.get('effective_to'),
            title=params.get('title'),
        )
        return {'success': True, 'data': data, 'message': '续约成功', 'code': 'OK'}
    except StrategicContractError as error:
        return {'success': False, 'data': None, 'message': str(error),
                'code': error.code}
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[StrategicContract] renew 失败: %s', contract_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.RENEWAL_FAILED}


__all__ = ['StrategicContractActions', 'StrategicContractError', 'renew_handler']