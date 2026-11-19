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

from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'sales_quotation'
LINE_OBJECT = 'sales_quotation_line'
TABLE = 'sales_quotations'
LINE_TABLE = 'sales_quotation_lines'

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
    sql, params = apply_tenant_scope(
        'SELECT id, quote_no, status, approval_status FROM {0} WHERE id = ?'
        .format(TABLE), [quote_id], TABLE, data_source=ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def _close_tasks(ds, quote_id, target_status='cancelled'):
    """作废该单在途审批任务（R-SQ-17）。"""
    try:
        placeholders = ', '.join('?' * len(TERMINAL_TASK_STATUSES))
        sql, params = apply_tenant_scope(
            "UPDATE tasks SET status = ? WHERE type = 'approval' AND doc_ref = ? "
            'AND status NOT IN ({0})'.format(placeholders),
            [target_status, str(quote_id)] + list(TERMINAL_TASK_STATUSES),
            'tasks', data_source=ds)
        ds.execute(sql, params)
    except Exception as error:  # noqa: BLE001 - 任务表缺失不阻断状态推进
        logger.warning('[sales_quotation] 归位审批任务失败（跳过）: %s', error)


def _is_validate(params: Dict[str, Any]) -> bool:
    """动作预检模式（Spec FR-P02）：只校验、不写库。"""
    params = params or {}
    return str(params.get('mode') or '').strip().lower() == 'validate' \
        or bool(params.get('validate'))


def _validate_transition(ds, quote_id, target: str) -> Dict[str, Any]:
    """复用守卫做只读预检，返回与执行态同构的信封（不推进状态）。"""
    from meta.services.sales_quotation_guard_service import (
        SalesQuotationGuardError, SalesQuotationGuardService)

    old = SalesQuotationGuardService(ds).load_quote(quote_id) or {}
    try:
        SalesQuotationGuardService(ds).validate_header_write(
            {'id': quote_id, 'status': target}, old=old, quote_id=quote_id)
    except SalesQuotationGuardError as error:
        return _envelope_error(error.message, error.rule)
    return {
        'success': True,
        'data': {
            'valid': True,
            'dry_run': True,
            'sales_quotation_id': quote_id,
            'current_status': old.get('status'),
            'new_status': target,
            'approval_status': old.get('approval_status'),
        },
        'message': '预检通过（未写库）',
    }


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

        if _is_validate(params):
            return _validate_transition(ds, quote_id, target)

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


# ---------------------------------------------------------------- P2 行级拒绝
def _line_id(params: Dict[str, Any]):
    p = params or {}
    for key in ('sales_quotation_line_id', 'line_id', 'source_doc_id', 'id'):
        value = p.get(key)
        if value not in (None, ''):
            return value
    return None


def reject_line_handler(params: Dict[str, Any],
                        context: Dict[str, Any] = None) -> Dict[str, Any]:
    """行级拒绝（ABGRU）：置行 cancelled 并落 reject_reason。"""
    line_id = _line_id(params)
    if line_id in (None, ''):
        return _envelope_error('缺少 sales_quotation_line_id')
    reason = str((params or {}).get('reason') or '').strip()
    if not reason:
        return _envelope_error('拒绝原因必填', 'SQ_ERR_REJECT_REASON_REQUIRED')

    _set_user_context()
    try:
        ds = _get_ds()
        line_sql, line_params = apply_tenant_scope(
            'SELECT id, quote_id, line_no, status FROM {0} WHERE id = ?'
            .format(LINE_TABLE), [line_id], LINE_TABLE, data_source=ds)
        rows = ds.query(line_sql, line_params)
        line = rows[0] if rows else None
        if not line:
            return _envelope_error(
                '报价行不存在: {0}'.format(line_id), 'NOT_FOUND')
        quote = _load(ds, line.get('quote_id'))
        if not quote:
            return _envelope_error('报价行所属报价不存在', 'NOT_FOUND')
        if line.get('status') == STATUS_CANCELLED:
            return {
                'success': True,
                'data': {'new_status': STATUS_CANCELLED,
                         'sales_quotation_line_id': line_id},
                'message': '报价行已是取消状态',
            }
        if str(quote.get('status') or '') not in (
                STATUS_DRAFT, STATUS_SUBMITTED):
            return _envelope_error(
                '报价当前状态 {0} 禁止拒绝行'.format(quote.get('status')),
                'SQ_ERR_LINE_LOCKED')

        from meta.core.bo_framework import bo_framework
        result = bo_framework.execute(LINE_OBJECT, 'crud_update', {
            'id': line_id, 'status': STATUS_CANCELLED,
            'reject_reason': reason,
        })
        if not getattr(result, 'success', False):
            return _envelope_error(
                getattr(result, 'message', None) or '行状态推进未生效',
                getattr(result, 'error', None))

        verify_sql, verify_params = apply_tenant_scope(
            'SELECT status, reject_reason FROM {0} WHERE id = ?'
            .format(LINE_TABLE), [line_id], LINE_TABLE, data_source=ds)
        actual = ds.query(verify_sql, verify_params)
        current = actual[0] if actual else {}
        if str(current.get('status') or '') != STATUS_CANCELLED:
            return _envelope_error(
                '行状态推进未生效（当前仍为 {0}）'.format(current.get('status')),
                'EFFECT_NOT_APPLIED')
        return {
            'success': True,
            'data': {'new_status': STATUS_CANCELLED,
                     'sales_quotation_line_id': line_id,
                     'reject_reason': current.get('reject_reason')},
            'message': '报价行已拒绝',
        }
    except Exception as error:  # noqa: BLE001 - 统一失败信封
        logger.exception('[sales_quotation] 行拒绝失败: %s', error)
        return _envelope_error('行拒绝失败: {0}'.format(error))


# ------------------------------------------------------------ P2 批量过期 / 毛利
def expire_stale_handler(params: Dict[str, Any],
                         context: Dict[str, Any] = None) -> Dict[str, Any]:
    """批量惰性过期：submitted 且 valid_to < today → expired（支持 dry_run）。"""
    from meta.services.sales_quotation_guard_service import (
        SalesQuotationGuardService,
    )

    params = params or {}
    dry_run = str(params.get('dry_run') or '').strip().lower() in (
        '1', 'true', 'yes', 'y', 'on')
    try:
        limit = int(params.get('limit') or 500)
    except (TypeError, ValueError):
        limit = 500

    _set_user_context()
    try:
        guard = SalesQuotationGuardService(_get_ds())
        today = guard._today_date().strftime('%Y-%m-%d')
        stale_sql, stale_params = apply_tenant_scope(
            'SELECT id, quote_no FROM {0} WHERE status = ? AND valid_to < ? '
            'ORDER BY id LIMIT ?'.format(TABLE),
            [STATUS_SUBMITTED, today, limit], TABLE, data_source=guard.ds)
        rows = guard._query(stale_sql, stale_params)
        if dry_run:
            return {
                'success': True,
                'data': {'dry_run': True, 'count': len(rows),
                         'quotes': rows},
                'message': '待过期报价 {0} 张'.format(len(rows)),
            }
        expired = []
        for row in rows:
            if guard.expire_if_stale(row.get('id')):
                expired.append(row)
        return {
            'success': True,
            'data': {'dry_run': False, 'count': len(expired),
                     'quotes': expired},
            'message': '已过期 {0} 张报价'.format(len(expired)),
        }
    except Exception as error:  # noqa: BLE001 - 统一失败信封
        logger.exception('[sales_quotation] 批量过期失败: %s', error)
        return _envelope_error('批量过期失败: {0}'.format(error))


def margin_preview_handler(params: Dict[str, Any],
                           context: Dict[str, Any] = None) -> Dict[str, Any]:
    """毛利预览（只读）：成本读 calc_result(result_semantic=cost)。"""
    from meta.services.sales_quotation_guard_service import (
        SalesQuotationGuardService,
    )

    quote_id = _record_id(params)
    if quote_id in (None, ''):
        return _envelope_error('缺少 sales_quotation_id')
    try:
        guard = SalesQuotationGuardService(_get_ds())
        quote = guard.load_quote(quote_id)
        if not quote:
            return _envelope_error(
                '销售报价不存在: {0}'.format(quote_id), 'NOT_FOUND')
        costs = guard.line_costs(quote_id)
        rows = []
        total_revenue = 0.0
        total_cost = 0.0
        for line in guard.quote_lines(quote_id):
            line_type = guard.load_type(line.get('line_type_id'), 'line')
            if (line_type or {}).get('line_category') == 'text':
                continue
            if line.get('item_id') in (None, ''):
                continue
            try:
                revenue = float(line.get('qty')) * float(line.get('unit_price'))
            except (TypeError, ValueError):
                revenue = 0.0
            cost = costs.get(line.get('id'))
            minimum = guard.min_margin_percent(quote, line.get('line_type_id'))
            margin = None
            if cost is not None and revenue > 0:
                margin = (revenue - cost) / revenue * 100
            rows.append({
                'line_id': line.get('id'),
                'line_no': line.get('line_no'),
                'revenue': round(revenue, 4),
                'cost': None if cost is None else round(cost, 4),
                'margin_percent': None if margin is None else round(margin, 4),
                'min_margin_percent': minimum,
                'below_min': (margin is not None and minimum is not None
                              and margin + 1e-9 < minimum),
            })
            total_revenue += revenue
            total_cost += cost or 0.0
        total_margin = ((total_revenue - total_cost) / total_revenue * 100
                        if total_revenue > 0 else None)
        return {
            'success': True,
            'data': {
                'quote_id': quote_id,
                'quote_no': quote.get('quote_no'),
                'lines': rows,
                'total_revenue': round(total_revenue, 4),
                'total_cost': round(total_cost, 4),
                'total_margin_percent': (
                    None if total_margin is None else round(total_margin, 4)),
            },
            'message': '毛利预览',
        }
    except Exception as error:  # noqa: BLE001 - 统一失败信封
        logger.exception('[sales_quotation] 毛利预览失败: %s', error)
        return _envelope_error('毛利预览失败: {0}'.format(error))
