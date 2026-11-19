# -*- coding: utf-8 -*-
"""BO Action: sales_quotation.approve / .approval_reject

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §4.8 / R-SQ-8:
  · 审批任务决策经 decision_effect 按 executor_config.decision_actions 调回本模块；
  · 报价有 submitted 中间态：提交时 status=submitted、approval_status=pending；
  · approve：状态保持 submitted，仅写 approval_status=approved（接受前置条件）；
  · reject ：状态保持 submitted，写 approval_status=rejected，可修改后重新提交；
  · 回执 data.new_status 供任务归位（默认键）。
"""

import logging
from typing import Any, Dict

from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'sales_quotation'
TABLE = 'sales_quotations'

STATUS_SUBMITTED = 'submitted'
APPROVAL_PENDING = 'pending'
APPROVAL_APPROVED = 'approved'
APPROVAL_REJECTED = 'rejected'


def _envelope_error(message: str, code: str = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    return payload


def _record_id(params: Dict[str, Any]):
    p = params or {}
    value = p.get('sales_quotation_id')
    for key in ('source_doc_id', 'quote_id', 'id'):
        if value not in (None, ''):
            break
        value = p.get(key)
    return value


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


def _decide(params: Dict[str, Any], *, approval_status: str,
            message: str) -> Dict[str, Any]:
    quote_id = _record_id(params)
    if quote_id in (None, ''):
        return _envelope_error('缺少 sales_quotation_id')

    _set_user_context()
    try:
        ds = _get_ds()
        read_sql, read_params = apply_tenant_scope(
            'SELECT id, status, approval_status FROM {0} WHERE id = ?'
            .format(TABLE), [quote_id], TABLE, data_source=ds)
        rows = ds.query(read_sql, read_params)
        if not rows:
            return _envelope_error(
                '销售报价不存在: {0}'.format(quote_id), 'NOT_FOUND')
        current_status = str(rows[0].get('status') or '')
        current_approval = str(rows[0].get('approval_status') or '')

        if current_status == STATUS_SUBMITTED and current_approval == approval_status:
            return {
                'success': True,
                'data': {'new_status': current_status,
                         'sales_quotation_id': quote_id,
                         'approval_status': approval_status},
                'message': message,
            }
        if current_status != STATUS_SUBMITTED:
            return _envelope_error(
                '当前状态 {0} 不允许审批决策（只接受 submitted）'.format(
                    current_status or '空'), 'INVALID_STATUS')
        if current_approval != APPROVAL_PENDING:
            return _envelope_error(
                '当前审批状态 {0} 不允许决策（只接受 pending）'.format(
                    current_approval or '空'), 'INVALID_STATUS')

        payload = {
            'id': quote_id,
            'status': STATUS_SUBMITTED,
            'approval_status': approval_status,
        }
        if approval_status == APPROVAL_REJECTED:
            reason = str((params or {}).get('comment') or '').strip()
            if reason:
                payload['reject_reason'] = reason

        from meta.core.bo_framework import bo_framework
        result = bo_framework.execute(OBJECT_TYPE, 'crud_update', payload)
        if not getattr(result, 'success', False):
            return _envelope_error(
                getattr(result, 'message', None) or '审批决策未生效',
                getattr(result, 'error', None))

        verify_sql, verify_params = apply_tenant_scope(
            'SELECT status, approval_status FROM {0} WHERE id = ?'.format(TABLE),
            [quote_id], TABLE, data_source=ds)
        actual = ds.query(verify_sql, verify_params)
        actual_status = actual[0].get('status') if actual else None
        actual_approval = actual[0].get('approval_status') if actual else None
        if (str(actual_status) != STATUS_SUBMITTED
                or str(actual_approval) != approval_status):
            return _envelope_error(
                '审批决策未生效（当前 {0}/{1}）'.format(
                    actual_status, actual_approval),
                'EFFECT_NOT_APPLIED')

        return {
            'success': True,
            'data': {'new_status': actual_status,
                     'sales_quotation_id': quote_id,
                     'approval_status': actual_approval},
            'message': message,
        }
    except Exception as error:  # noqa: BLE001 - 统一失败信封
        logger.exception('[sales_quotation] 审批决策失败: %s', error)
        return _envelope_error('审批决策失败: {0}'.format(error))


def sales_quotation_approve_handler(params: Dict[str, Any],
                                    context: Dict[str, Any] = None
                                    ) -> Dict[str, Any]:
    return _decide(params, approval_status=APPROVAL_APPROVED,
                   message='报价审批已通过')


def sales_quotation_reject_handler(params: Dict[str, Any],
                                   context: Dict[str, Any] = None
                                   ) -> Dict[str, Any]:
    return _decide(params, approval_status=APPROVAL_REJECTED,
                   message='报价审批已驳回')
