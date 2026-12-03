# -*- coding: utf-8 -*-
"""
返利域动作 handler
==================

对应 `meta/schemas/rebate_contract.yaml` / `rebate_accrual.yaml` /
`rebate_settlement.yaml` 的 `action_runtime` 声明。合同动作（审批/放行/锁版/
关闭/取消/追溯）接入 `RebateContractService`；应计动作接入 `RebateAccrualService`；
结算动作接入 `RebateSettlementService`。

处理器约定：`(params, context) -> {'success', 'data', 'message'}`。
"""
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.services.rebate_accrual_service import (
    RebateAccrualError,
    RebateAccrualService,
)
from meta.services.rebate_contract_service import (
    RebateContractError,
    RebateContractService,
)
from meta.services.rebate_settlement_service import (
    RebateSettlementError,
    RebateSettlementService,
)


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _service() -> RebateContractService:
    return RebateContractService()


def _contract_id(params: Dict[str, Any]) -> Any:
    return params.get('contract_id') or params.get('id')


def _transition(params: Dict[str, Any], action: str, label: str) -> Dict[str, Any]:
    inject_user_context()
    contract_id = _contract_id(params)
    if contract_id in (None, ''):
        return _fail('缺少 contract_id', 'INVALID_ARGUMENT')
    try:
        contract = _service().transition(contract_id, action)
    except RebateContractError as error:
        return _fail(str(error), error.code)
    return _ok(contract, '{0}成功：{1}'.format(label, contract.get('status')))


# ---- rebate_contract：合同状态机 ----

def contract_approve_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return _transition(params, 'approve', '合同批准')


def contract_release_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return _transition(params, 'release', '合同发布')


def contract_lock_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return _transition(params, 'lock', '合同锁定')


def contract_unlock_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return _transition(params, 'unlock', '合同解锁')


def contract_close_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return _transition(params, 'close', '合同关闭')


def contract_cancel_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return _transition(params, 'cancel', '合同取消')


def contract_backdate_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """受控追溯：仅未结算期间可重算（RB-07）。"""
    inject_user_context()
    contract_id = _contract_id(params)
    if contract_id in (None, ''):
        return _fail('缺少 contract_id', 'INVALID_ARGUMENT')
    try:
        result = _service().backdate(
            contract_id,
            params.get('from_date'),
            params.get('to_date'),
            params.get('reason'))
    except RebateContractError as error:
        return _fail(str(error), error.code)
    return _ok(result, '追溯区间已受理：{0} ~ {1}'.format(
        result.get('from_date'), result.get('to_date')))


def _accrual_service() -> RebateAccrualService:
    return RebateAccrualService()


# ---- rebate_accrual：应计台账 ----

def accrual_post_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    service = _accrual_service()
    accrual_id = params.get('accrual_id')
    if accrual_id not in (None, ''):
        try:
            row = service.post(accrual_id, actor=params.get('actor'))
        except RebateAccrualError as error:
            return _fail(str(error), error.code)
        message = '应计已过账：{0} {1}'.format(row.get('period'), row.get('amount'))
        if row.get('gl_warning'):
            message += '（{0}）'.format(row['gl_warning'])
        return _ok(row, message)
    contract_id = _contract_id(params)
    if contract_id in (None, ''):
        return _fail('缺少 contract_id 或 accrual_id', 'INVALID_ARGUMENT')
    try:
        row = service.accrue(
            contract_id,
            period=params.get('period'),
            as_of=params.get('as_of'),
            actor=params.get('actor'))
    except RebateAccrualError as error:
        return _fail(str(error), error.code)
    message = '应计已过账：{0} {1}'.format(row.get('period'), row.get('amount'))
    if row.get('gl_warning'):
        message += '（{0}）'.format(row['gl_warning'])
    return _ok(row, message)


def accrual_calendar_regenerate_handler(params: Dict[str, Any],
                                        context: Dict[str, Any]) -> Dict[str, Any]:
    """手工补行：按合同应计频率补齐缺失日历行（TBD-11）。"""
    inject_user_context()
    try:
        result = _accrual_service().regenerate(
            contract_id=params.get('contract_id'),
            through=params.get('through'),
            actor=params.get('actor'))
    except RebateAccrualError as error:
        return _fail(str(error), error.code)
    return _ok(result, '应计日历已补行 {0} 条'.format(result.get('created')))


def accrual_reverse_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    contract_id = _contract_id(params)
    if contract_id in (None, ''):
        return _fail('缺少 contract_id', 'INVALID_ARGUMENT')
    try:
        rows = _accrual_service().reverse(
            contract_id,
            period=params.get('period'),
            actor=params.get('actor'))
    except RebateAccrualError as error:
        return _fail(str(error), error.code)
    return _ok(rows, '已冲回应计 {0} 条'.format(len(rows)))


def accrual_cancel_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    contract_id = _contract_id(params)
    if contract_id in (None, ''):
        return _fail('缺少 contract_id', 'INVALID_ARGUMENT')
    try:
        rows = _accrual_service().cancel(
            contract_id,
            period=params.get('period'),
            actor=params.get('actor'))
    except RebateAccrualError as error:
        return _fail(str(error), error.code)
    return _ok(rows, '已取消待过账应计 {0} 条'.format(len(rows)))


# ---- rebate_settlement：结算单 ----

def _settlement_service() -> RebateSettlementService:
    """生产装配：贷项通知单走开票域，冲抵/现金由外部适配器注入。"""
    from meta.services.rebate_fulfillment import build_default_fulfillment
    return RebateSettlementService(
        fulfillment_service=build_default_fulfillment())


def _settlement_id(params: Dict[str, Any]) -> Any:
    return params.get('settlement_id') or params.get('id')


def settlement_calculate_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    try:
        row = _settlement_service().calculate(
            settlement_id, actor=params.get('actor'),
            approver_roles=params.get('approver_roles'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(row, '结算已计算：净额 {0}'.format(row.get('net_amount')))


def settlement_approve_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    approved_by = params.get('approved_by') or params.get('actor')
    if not approved_by:
        return _fail('缺少 approved_by', 'INVALID_ARGUMENT')
    try:
        row = _settlement_service().approve(
            settlement_id, approved_by, actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(row, '结算已审批：{0}'.format(row.get('status')))


def settlement_reject_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    rejected_by = params.get('rejected_by') or params.get('actor')
    if not rejected_by:
        return _fail('缺少 rejected_by', 'INVALID_ARGUMENT')
    try:
        row = _settlement_service().reject(
            settlement_id, rejected_by,
            reason=params.get('reason'), actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(row, '结算已驳回：{0}'.format(row.get('status')))


def settlement_post_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    try:
        result = _settlement_service().post(
            settlement_id, actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    settlement = result.get('settlement') or {}
    if result.get('credit_error'):
        message = '已过账，兑现失败可重试：{0}'.format(
            result['credit_error'].get('message'))
    else:
        message = '结算已过账：{0}'.format(settlement.get('status'))
    return _ok(result, message)


def settlement_reverse_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    try:
        result = _settlement_service().reverse(
            settlement_id, actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(result, '结算已冲回：{0}'.format(
        (result.get('settlement') or {}).get('status')))


def settlement_close_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    try:
        row = _settlement_service().close(
            settlement_id, actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(row, '结算已关闭：{0}'.format(row.get('status')))


def settlement_cancel_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    inject_user_context()
    settlement_id = _settlement_id(params)
    if settlement_id in (None, ''):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    try:
        row = _settlement_service().cancel(
            settlement_id, actor=params.get('actor'))
    except RebateSettlementError as error:
        return _fail(error.message, error.code)
    return _ok(row, '结算已取消：{0}'.format(row.get('status')))