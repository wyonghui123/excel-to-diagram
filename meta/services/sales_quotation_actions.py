# -*- coding: utf-8 -*-
"""BO Action: sales_quotation.submit / .accept / .reject / .withdraw / .cancel

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4:
  · §5.1 状态机：draft → submitted → accepted / rejected；
    submitted → draft（撤回）；draft / submitted → cancelled；expired 只由 submitted 进入
  · §15.3 详情动作：提交 / 接受 / 拒绝（原因必填）/ 撤回 / 取消
  · R-SQ-17 撤回仅审批未通过（pending / rejected / not_required），并作废在途审批任务

实现口径:
  所有状态推进经 BO 框架 `crud_update`，让 YAML 状态机与守卫同时生效；
  落库后复核实际状态，框架默认 success=True 不作为生效依据。
"""

import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'sales_quotation'
TABLE = 'sales_quotations'

STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_ACCEPTED = 'accepted'
STATUS_REJECTED = 'rejected'
STATUS_CANCELLED = 'cancelled'

APPROVAL_NOT_REQUIRED = 'not_required'
APPROVAL_APPROVED = 'approved'

TERMINAL_TASK_STATUSES = ('done', 'failed', 'cancelled', 'skipped', 'dead')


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
    except Exception:  # noqa: BLE001 - 无请求上下文时跳过审计用户
        pass


def _load(ds, quote_id):
    rows = ds.query(
        'SELECT id, quote_no, status, approval_status FROM {0} WHERE id = ?'
        .format(TABLE), [quote_id])
    return rows[0] if rows else None


def _close_tasks(ds, quote_id, target_status='cancelled'):
    """作废该单在途审批任务（R-SQ-17）。"""
    try:
        placeholders = ', '.join('?' * len(TERMINAL_TASK_STATUSES))
        ds.execute(
            "UPDATE tasks SET status = ? WHERE type = 'approval' AND doc_ref = ? "
            'AND status NOT IN ({0})'.format(placeholders),
            [target_status, str(quote_id)] + list(TERMINAL_TASK_STATUSES))
    except Exception as error:  # noqa: BLE001 - 任务表缺失不阻断状态推进
        logger.warning('[sales_quotation] 归位审批任务失败（跳过）: %s', error)


def _transition(params: Dict[str, Any], *, target: str,
                allowed: List[str], message: str,
                extra: Dict[str, Any] = None,
                close_tasks: bool = False) -> Dict[str, Any]:
    quote_id = _record_id(params)
    if quote_id in (None, ''):
        return _envelope_error('缺少 sales_quotation_id')

    _set_user_context()
    try:
        ds = _get_ds()
        quote = _load(ds, quote_id)
        if not quote:
            return _envelope_error(
                '销售报价不存在: {0}'.format(quote_id), 'NOT_FOUND')
        current = str(quote.get('status') or '')
        if current == target:
            return {
                'success': True,
                'data': {'new_status': target, 'sales_quotation_id': quote_id},
                'message': message,
            }
        if current not in allowed:
            return _envelope_error(
                '当前状态 {0} 不允许该操作'.format(current or '空'),
                'SQ_ERR_STATE_TRANSITION')

        payload = {'id': quote_id, 'status': target}
        if extra:
            payload.update(extra)

        from meta.core.bo_framework import bo_framework
        result = bo_framework.execute(OBJECT_TYPE, 'crud_update', payload)
        if not getattr(result, 'success', False):
            return _envelope_error(
                getattr(result, 'message', None) or '状态推进未生效',
                getattr(result, 'error', None))

        if close_tasks:
            _close_tasks(ds, quote_id)

        actual = _load(ds, quote_id)
        if not actual or str(actual.get('status') or '') != target:
            return _envelope_error(
                '状态推进未生效（当前仍为 {0}）'.format(
                    (actual or {}).get('status')),
                'EFFECT_NOT_APPLIED')

        return {
            'success': True,
            'data': {
                'new_status': target,
                'sales_quotation_id': quote_id,
                'approval_status': actual.get('approval_status'),
            },
            'message': message,
        }
    except Exception as error:  # noqa: BLE001 - 统一失败信封
        logger.exception('[sales_quotation] 状态推进失败: %s', error)
        return _envelope_error('状态推进失败: {0}'.format(error))


def submit_quotation_handler(params: Dict[str, Any],
                             context: Dict[str, Any] = None) -> Dict[str, Any]:
    return _transition(
        params, target=STATUS_SUBMITTED, allowed=[STATUS_DRAFT],
        message='报价已提交')


def accept_quotation_handler(params: Dict[str, Any],
                             context: Dict[str, Any] = None) -> Dict[str, Any]:
    return _transition(
        params, target=STATUS_ACCEPTED, allowed=[STATUS_SUBMITTED],
        message='报价已接受')


def reject_quotation_handler(params: Dict[str, Any],
                             context: Dict[str, Any] = None) -> Dict[str, Any]:
    quote_id = _record_id(params)
    if quote_id in (None, ''):
        return _envelope_error('缺少 sales_quotation_id')
    reason = str((params or {}).get('reason') or '').strip()
    if not reason:
        return _envelope_error('拒绝原因必填', 'SQ_ERR_REJECT_REASON_REQUIRED')
    return _transition(
        params, target=STATUS_REJECTED, allowed=[STATUS_SUBMITTED],
        message='报价已拒绝', extra={'reject_reason': reason})


def withdraw_quotation_handler(params: Dict[str, Any],
                               context: Dict[str, Any] = None) -> Dict[str, Any]:
    quote_id = _record_id(params)
    if quote_id in (None, ''):
        return _envelope_error('缺少 sales_quotation_id')
    try:
        ds = _get_ds()
        quote = _load(ds, quote_id)
    except Exception as error:  # noqa: BLE001
        return _envelope_error('读取报价失败: {0}'.format(error))
    if not quote:
        return _envelope_error(
            '销售报价不存在: {0}'.format(quote_id), 'NOT_FOUND')
    if (quote.get('approval_status') or APPROVAL_NOT_REQUIRED) == APPROVAL_APPROVED:
        return _envelope_error(
            '审批已通过的报价不能撤回', 'SQ_ERR_WITHDRAW_APPROVED')
    return _transition(
        params, target=STATUS_DRAFT, allowed=[STATUS_SUBMITTED],
        message='报价已撤回',
        extra={'approval_status': APPROVAL_NOT_REQUIRED},
        close_tasks=True)


def cancel_quotation_handler(params: Dict[str, Any],
                             context: Dict[str, Any] = None) -> Dict[str, Any]:
    return _transition(
        params, target=STATUS_CANCELLED,
        allowed=[STATUS_DRAFT, STATUS_SUBMITTED],
        message='报价已取消', close_tasks=True)
