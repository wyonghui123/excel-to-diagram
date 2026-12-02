# -*- coding: utf-8 -*-
"""审批编排门面 + 撤回注册表（CAP-07）。

职责边界：
  - `submit`  / `decide` 只做**委托**，不复制任何单据的提交 / 判定逻辑：
    提交走各单据已声明的 BO 动作；判定走 `core.decision_effect`（唯一决策执行器）。
  - `withdraw` 按 `WITHDRAW_HANDLERS` 注册表分派；未注册类型 fail-closed，
    抛 `ApprovalWithdrawUnsupported`（不静默 no-op、不回落草稿）。

[SSOT 裁决 2026-11-29]（见 `docs/specs/plan-domain-capability-consolidation-2026-11-29.md` §12.3）
  1. 撤回回退沿用各单据 submit 的写路径：5 类状态型单据走 BO `crud_update`
     （守卫 / 审计 / 回读校验与提交对齐）；调拨单审批状态与业务状态正交，
     走 `MetaRepository.update_allowed` 只回退 `approval_status`。
  2. 「与 submit 对称的 change_events」：5 类状态型单据的 submit 本身不写
     `change_events`（该表属工单 / 履约域，CAP-22），故撤回同样不写；
     撤回的留痕与提交一致（BO 审计 + 任务状态）。
"""

import logging
from typing import Any, Callable, Dict, Optional, Tuple

from meta.core.approval_status import (
    APPROVAL_NOT_REQUIRED as _APPROVAL_NOT_REQUIRED,
    APPROVAL_PENDING as _APPROVAL_PENDING,
    APPROVAL_WITHDRAWN as _APPROVAL_WITHDRAWN,
    STATUS_SUBMITTED as _STATUS_SUBMITTED,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

_STATUS_DRAFT = 'draft'


class ApprovalFlowUnsupported(Exception):
    """编排器不支持该单据类型 / 动作。"""


class ApprovalWithdrawUnsupported(ApprovalFlowUnsupported):
    """单据类型未注册撤回回退处理器（fail-closed）。"""


def _envelope_error(message: str, code: Optional[str] = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    return payload


def _table_name(object_type: str, fallback: str) -> str:
    """表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_table_name(object_type) or fallback


def _read_row(ds, table: str, record_id: Any, columns: str):
    sql, params = apply_tenant_scope(
        'SELECT {0} FROM {1} WHERE id = ?'.format(columns, table),
        [record_id], table, data_source=ds)
    return ds.query(sql, params)


def _success(record_id: Any, object_type: str, new_status: str,
             approval_status: str, *, idempotent: bool = False) -> Dict[str, Any]:
    data = {
        'new_status': new_status,
        '{0}_id'.format(object_type): record_id,
        'approval_status': approval_status,
    }
    if idempotent:
        data['idempotent'] = True
    return {
        'success': True,
        'data': data,
        'message': '{0} 已撤回审批'.format(object_type),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 撤回处理器：状态型单据（提交后 status=submitted，撤回回退 draft）
# ─────────────────────────────────────────────────────────────────────────────

def make_status_withdraw_handler(
        object_type: str,
        *,
        table_fallback: str,
        withdrawable: Tuple[str, ...] = (_STATUS_SUBMITTED,),
        target: str = _STATUS_DRAFT,
        approval_target: str = _APPROVAL_WITHDRAWN,
        has_approval_status: bool = True) -> Callable[..., Dict[str, Any]]:
    """构造「状态回退」撤回处理器（BO 写路径 + 回读校验，与 submit 对称）。"""

    columns = 'id, status' + (', approval_status' if has_approval_status else '')

    def handler(ds, record_id: Any, *, actor: str = '', reason: str = '',
                ) -> Dict[str, Any]:
        if record_id in (None, ''):
            return _envelope_error('缺少 {0}_id'.format(object_type))
        table = _table_name(object_type, table_fallback)
        try:
            rows = _read_row(ds, table, record_id, columns)
            if not rows:
                return _envelope_error(
                    '{0} 不存在: {1}'.format(object_type, record_id), 'NOT_FOUND')
            row = rows[0]
            current_status = str(row.get('status') or '')
            current_approval = str(row.get('approval_status') or _APPROVAL_NOT_REQUIRED)
            if current_status == target:
                # 同值 no-op：重复撤回不重复推进（幂等）
                return _success(record_id, object_type, target, current_approval,
                                idempotent=True)
            if current_status not in withdrawable:
                return _envelope_error(
                    '当前状态 {0} 不允许撤回（只接受 {1}）'.format(
                        current_status, ' / '.join(withdrawable)),
                    'INVALID_STATUS',
                )

            from meta.core.bo_framework import bo_framework
            payload = {'id': record_id, 'status': target}
            if has_approval_status:
                payload['approval_status'] = approval_target
            result = bo_framework.execute(object_type, 'crud_update', payload)
        except Exception as error:  # noqa: BLE001 - 统一转为失败信封
            logger.exception('[approval_flow] %s 撤回失败: %s', object_type, error)
            return _envelope_error('撤回失败: {0}'.format(error))

        if not getattr(result, 'success', False):
            return _envelope_error(
                getattr(result, 'message', None) or '撤回未生效',
                getattr(result, 'error', None),
            )

        # 复核落库结果（与决策同口径，不只信返回值）
        actual = _read_row(ds, table, record_id, 'status, approval_status'
                           if has_approval_status else 'status')
        actual_status = str(actual[0].get('status')) if actual else None
        if actual_status != target:
            return _envelope_error(
                '撤回未生效（单据状态仍为 {0}）'.format(actual_status),
                'EFFECT_NOT_APPLIED',
            )
        actual_approval = (str(actual[0].get('approval_status') or _APPROVAL_NOT_REQUIRED)
                           if has_approval_status else _APPROVAL_NOT_REQUIRED)
        return _success(record_id, object_type, target, actual_approval)

    return handler


# ─────────────────────────────────────────────────────────────────────────────
# 撤回处理器：调拨单（审批状态与业务状态正交）
# ─────────────────────────────────────────────────────────────────────────────

def withdraw_transfer_order(ds, record_id: Any, *, actor: str = '',
                            reason: str = '') -> Dict[str, Any]:
    """调拨单撤回：`approval_status: pending → not_required`，业务状态不变。

    与 `TransferOrderService.withdraw`（BO 动作）口径一致；任务取消由任务层负责。
    """
    if record_id in (None, ''):
        return _envelope_error('缺少 transfer_order_id')
    table = _table_name('transfer_order', 'transfer_orders')
    try:
        rows = _read_row(ds, table, record_id, 'id, status, approval_status')
        if not rows:
            return _envelope_error('transfer_order 不存在: {0}'.format(record_id),
                                   'NOT_FOUND')
        row = rows[0]
        current_approval = str(row.get('approval_status') or _APPROVAL_NOT_REQUIRED)
        if current_approval == _APPROVAL_NOT_REQUIRED:
            # 同值 no-op：本就免审批 / 已撤回
            return _success(record_id, 'transfer_order', str(row.get('status') or ''),
                            _APPROVAL_NOT_REQUIRED, idempotent=True)
        if current_approval != _APPROVAL_PENDING:
            return _envelope_error(
                '审批状态 {0} 不允许撤回（只接受 pending）'.format(current_approval),
                'INVALID_STATUS',
            )
        from meta.core.meta_repository import MetaRepository
        updated = MetaRepository(ds, 'transfer_order').update_allowed(
            record_id, {'approval_status': _APPROVAL_NOT_REQUIRED})
    except Exception as error:  # noqa: BLE001
        logger.exception('[approval_flow] transfer_order 撤回失败: %s', error)
        return _envelope_error('撤回失败: {0}'.format(error))

    if not updated:
        return _envelope_error('撤回未生效', 'EFFECT_NOT_APPLIED')
    actual = _read_row(ds, table, record_id, 'status, approval_status')
    actual_approval = (str(actual[0].get('approval_status') or '')
                       if actual else '')
    if actual_approval != _APPROVAL_NOT_REQUIRED:
        return _envelope_error(
            '撤回未生效（审批状态仍为 {0}）'.format(actual_approval),
            'EFFECT_NOT_APPLIED',
        )
    return _success(record_id, 'transfer_order', str(actual[0].get('status') or ''),
                    _APPROVAL_NOT_REQUIRED)


WITHDRAW_HANDLERS: Dict[str, Callable[..., Dict[str, Any]]] = {
    'purchase_order': make_status_withdraw_handler(
        'purchase_order', table_fallback='purchase_orders'),
    'customer_invoice': make_status_withdraw_handler(
        'customer_invoice', table_fallback='customer_invoices',
        has_approval_status=False),
    'vendor_invoice': make_status_withdraw_handler(
        'vendor_invoice', table_fallback='vendor_invoices',
        has_approval_status=False),
    'sales_order': make_status_withdraw_handler(
        'sales_order', table_fallback='sales_orders'),
    'sales_quotation': make_status_withdraw_handler(
        'sales_quotation', table_fallback='sales_quotations'),
    'transfer_order': withdraw_transfer_order,
}


# ─────────────────────────────────────────────────────────────────────────────
# 提交 / 判定：只做委托
# ─────────────────────────────────────────────────────────────────────────────

def _submit_via_bo(object_type: str, action: str,
                   extra: Optional[Dict[str, Any]] = None) -> Callable[..., Dict[str, Any]]:
    """构造提交处理器：委托 BO 动作（与前端 / 动作声明同一入口）。"""

    def handler(ds, record_id: Any, *, actor: str = '', reason: str = '',
                ) -> Dict[str, Any]:
        if record_id in (None, ''):
            return _envelope_error('缺少 {0}_id'.format(object_type))
        from meta.core.bo_framework import bo_framework
        payload = {'id': record_id}
        if extra:
            payload.update(extra)
        result = bo_framework.execute(object_type, action, payload)
        if not getattr(result, 'success', False):
            return _envelope_error(
                getattr(result, 'message', None) or '提交未生效',
                getattr(result, 'error', None),
            )
        return {'success': True, 'data': getattr(result, 'data', None),
                'message': '{0} 已提交'.format(object_type)}

    return handler


SUBMIT_HANDLERS: Dict[str, Callable[..., Dict[str, Any]]] = {
    # 采购订单 / 销售订单无独立 submit 动作，提交即状态推进
    'purchase_order': _submit_via_bo(
        'purchase_order', 'crud_update', {'status': _STATUS_SUBMITTED}),
    'sales_order': _submit_via_bo(
        'sales_order', 'crud_update', {'status': _STATUS_SUBMITTED}),
    'customer_invoice': _submit_via_bo('customer_invoice', 'submit'),
    'vendor_invoice': _submit_via_bo('vendor_invoice', 'submit'),
    'sales_quotation': _submit_via_bo('sales_quotation', 'submit'),
    'transfer_order': _submit_via_bo('transfer_order', 'submit'),
}


class ApprovalFlow:
    """审批编排门面：submit / decide / withdraw 三条路径的唯一入口。"""

    def __init__(self, data_source):
        self.ds = data_source

    def submit(self, object_type: str, record_id: Any, *, actor: str = '',
               reason: str = '') -> Dict[str, Any]:
        handler = SUBMIT_HANDLERS.get(str(object_type or ''))
        if handler is None:
            raise ApprovalFlowUnsupported(
                '单据类型 {0} 未注册提交处理器'.format(object_type))
        return handler(self.ds, record_id, actor=actor, reason=reason)

    def decide(self, approval_task_id: Any, decision: str, *, actor: str = '',
               reason: str = '', **kwargs) -> Dict[str, Any]:
        from meta.core.decision_effect import decide_and_apply
        return decide_and_apply(
            self.ds, approval_task_id, decision=decision,
            comment=reason, actor=actor, **kwargs)

    def withdraw(self, object_type: str, record_id: Any, *, actor: str = '',
                 reason: str = '') -> Dict[str, Any]:
        handler = WITHDRAW_HANDLERS.get(str(object_type or ''))
        if handler is None:
            raise ApprovalWithdrawUnsupported(
                '单据类型 {0} 未提供撤回回退处理器'.format(object_type))
        return handler(self.ds, record_id, actor=actor, reason=reason)