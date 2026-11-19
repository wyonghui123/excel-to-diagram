# -*- coding: utf-8 -*-
"""BO Action: purchase_contract.approve / .reject（Wave A）

依据 `docs/specs/spec-purchase-contract-object-model-2026-11-16.md` §5.2：
  · 审批任务决策经 `decision_effect` 按 `executor_config.decision_actions`
    调回本模块的 BO Action；
  · 合同没有 submitted 中间态：提交审批时状态保持 draft、`approval_status=pending`
    （见 `purchase_contract_guard_interceptor._resolve_submit_approval`）；
  · approve：draft / closed → active（重开合同 C-PC-12 同样重走审批），同时写
    `approval_status='approved'` 与 `approved_by / approved_at`（C-PC-5 要求
    approved 时审批人 / 时间非空）；
  · reject：状态保持 draft，仅写 `approval_status='rejected'`，可修改后重新提交；
  · 回执 `data.new_status` 是决策-生效协议的任务归位依据（默认键）。
"""

import logging
from datetime import datetime
from typing import Any, Dict

from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'purchase_contract'
TABLE = 'purchase_contracts'

_STATUS_DRAFT = 'draft'
_STATUS_ACTIVE = 'active'
_STATUS_CLOSED = 'closed'
_APPROVAL_PENDING = 'pending'
_APPROVAL_APPROVED = 'approved'
_APPROVAL_REJECTED = 'rejected'


def _envelope_error(message: str, code: str = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    return payload


def _record_id(params: Dict[str, Any]):
    p = params or {}
    record_id = p.get('purchase_contract_id')
    if record_id in (None, ''):
        record_id = p.get('id')
    return record_id


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _set_user_context():
    try:
        from flask import request
        from meta.services.auth_middleware import get_current_user
        from meta.core.bo_framework import bo_framework
        current_user = get_current_user()
        bo_framework.set_user_context(
            user_id=current_user.get('user_id'),
            user_name=current_user.get(
                'display_name', current_user.get('username', 'unknown')),
            ip_address=request.remote_addr,
        )
    except Exception:  # noqa: BLE001 - 无请求上下文（任务链路）时跳过审计用户
        pass


def _approver_of(params: Dict[str, Any], context: Dict[str, Any]):
    """审批人优先取显式 approved_by，其次决策上下文 actor / run_as。"""
    value = (params or {}).get('approved_by')
    if value in (None, ''):
        ctx = context or {}
        value = ctx.get('actor') or ctx.get('run_as')
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _execute_update(record_id: Any, status: str, approval_status: str,
                    approver: Any = None, approved_at: str = None):
    """经 BO 框架走 crud_update，让 YAML 状态机与守卫同时生效。"""
    from meta.core.bo_framework import bo_framework
    payload = {
        'id': record_id,
        'status': status,
        'approval_status': approval_status,
    }
    if approval_status == _APPROVAL_APPROVED:
        payload['approved_by'] = approver
        payload['approved_at'] = approved_at
    return bo_framework.execute(OBJECT_TYPE, 'crud_update', payload)


def _decide(params: Dict[str, Any], context: Dict[str, Any], *, target_status: str,
            approval_status: str, message: str) -> Dict[str, Any]:
    record_id = _record_id(params)
    if record_id in (None, ''):
        return _envelope_error('缺少 purchase_contract_id')

    _set_user_context()

    try:
        ds = _get_ds()
        read_sql, read_params = apply_tenant_scope(
            'SELECT id, status, approval_status FROM {0} WHERE id = ?'.format(TABLE),
            [record_id], TABLE, data_source=ds)
        rows = ds.query(read_sql, read_params)
        if not rows:
            return _envelope_error('采购合同不存在: {0}'.format(record_id), 'NOT_FOUND')
        current_status = str(rows[0].get('status') or '')
        current_approval = str(rows[0].get('approval_status') or '')

        if current_status == target_status and current_approval == approval_status:
            # 同值 no-op success：重复决策不重复推进，回执仍需 new_status
            return {
                'success': True,
                'data': {
                    'new_status': target_status,
                    'purchase_contract_id': record_id,
                    'approval_status': approval_status,
                },
                'message': message,
            }
        if current_approval != _APPROVAL_PENDING:
            return _envelope_error(
                '当前审批状态 {0} 不允许决策（只接受 pending）'.format(
                    current_approval or '空'),
                'INVALID_STATUS',
            )
        if target_status == _STATUS_ACTIVE \
                and current_status not in (_STATUS_DRAFT, _STATUS_CLOSED):
            return _envelope_error(
                '当前状态 {0} 不允许审批生效（只接受 draft / closed）'.format(
                    current_status or '空'),
                'INVALID_STATUS',
            )

        approver = None
        approved_at = None
        if approval_status == _APPROVAL_APPROVED:
            approver = _approver_of(params, context)
            if approver is None:
                return _envelope_error('缺少审批人（approved_by）', 'APPROVER_REQUIRED')
            approved_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        result = _execute_update(record_id, target_status, approval_status,
                                 approver, approved_at)
    except Exception as error:  # noqa: BLE001 - 统一转为失败信封
        logger.exception('[purchase_contract] 审批决策失败: %s', error)
        return _envelope_error('审批决策失败: {0}'.format(error))

    if not getattr(result, 'success', False):
        return _envelope_error(
            getattr(result, 'message', None) or '审批决策未生效',
            getattr(result, 'error', None),
        )

    # 复核落库结果：框架对未知动作会返回默认 success=True，不能只信返回值
    verify_sql, verify_params = apply_tenant_scope(
        'SELECT status, approval_status FROM {0} WHERE id = ?'.format(TABLE),
        [record_id], TABLE, data_source=ds)
    rows = ds.query(verify_sql, verify_params)
    actual_status = rows[0].get('status') if rows else None
    actual_approval = rows[0].get('approval_status') if rows else None
    if str(actual_status) != target_status:
        return _envelope_error(
            '审批决策未生效（合同状态仍为 {0}）'.format(actual_status),
            'EFFECT_NOT_APPLIED',
        )

    return {
        'success': True,
        'data': {
            'new_status': target_status,
            'purchase_contract_id': record_id,
            'approval_status': actual_approval or approval_status,
        },
        'message': message,
    }


def purchase_contract_approve_handler(params: Dict[str, Any],
                                      context: Dict[str, Any]) -> Dict[str, Any]:
    """合同审批通过：draft → active，approval_status=approved + 审批人 / 时间。"""
    return _decide(params, context, target_status=_STATUS_ACTIVE,
                   approval_status=_APPROVAL_APPROVED,
                   message='采购合同审批通过')


def purchase_contract_reject_handler(params: Dict[str, Any],
                                     context: Dict[str, Any]) -> Dict[str, Any]:
    """合同审批驳回：保持 draft，approval_status=rejected。"""
    return _decide(params, context, target_status=_STATUS_DRAFT,
                   approval_status=_APPROVAL_REJECTED,
                   message='采购合同已驳回')
