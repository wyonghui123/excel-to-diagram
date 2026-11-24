# -*- coding: utf-8 -*-
"""采购订单审批撤回回退（withdraw）。

[G-B2 2026-11-24] `purchase_order.approve` / `.reject` 已收敛为 `action_runtime`
声明（`framework_update: true` + `bo_status`），经 BO 框架推进状态，R-PO-8 /
R-PO-12 服务层守卫照常生效；本模块只保留任务撤回的单据回退副作用。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'purchase_order'


def _po_table() -> str:
    """采购订单表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_table_name('purchase_order') or 'purchase_orders'


_STATUS_SUBMITTED = 'submitted'
_STATUS_DRAFT = 'draft'
_APPROVAL_NOT_REQUIRED = 'not_required'
# [D-SU-18] 提交人撤回：区别于 not_required（本就免审批），保住"曾进入审批"的事实
_APPROVAL_WITHDRAWN = 'withdrawn'


def _envelope_error(message: str, code: str = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    return payload


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _set_user_context():
    """写入审计日志的用户上下文（无请求上下文时静默跳过）。"""
    return inject_user_context()


# ─────────────────────────────────────────────────────────────────────────────
# 撤回（withdraw）：任务侧 POST /tasks/{id}/withdraw 的单据回退副作用
# ─────────────────────────────────────────────────────────────────────────────

def withdraw_approval(object_type: str, record_id: Any) -> Dict[str, Any]:
    """撤回审批：单据回退到草稿（幂等：已在草稿 → 同值 no-op success）。

    只有采购订单提供回退处理器；其余可审批单据 fail-closed（返回
    `WITHDRAW_NOT_SUPPORTED`），由任务侧拒绝撤回，避免「任务已取消但单据
    仍挂 submitted」的悬挂。回执沿用决策信封（`success` + `data.new_status`）。
    """
    if str(object_type or '') != OBJECT_TYPE:
        return _envelope_error(
            '单据类型 {0} 未提供撤回回退处理器'.format(object_type),
            'WITHDRAW_NOT_SUPPORTED',
        )
    if record_id in (None, ''):
        return _envelope_error('缺少 purchase_order_id')

    _set_user_context()
    table = _po_table()
    try:
        ds = _get_ds()
        rows = ds.query(
            'SELECT id, status, approval_status FROM {0} WHERE id = ?'.format(table),
            [record_id])
        if not rows:
            return _envelope_error('采购订单不存在: {0}'.format(record_id), 'NOT_FOUND')
        current_status = str(rows[0].get('status') or '')
        if current_status == _STATUS_DRAFT:
            # 同值 no-op：重复撤回不重复推进（幂等）
            return {
                'success': True,
                'data': {
                    'new_status': _STATUS_DRAFT,
                    'purchase_order_id': record_id,
                    'approval_status': (rows[0].get('approval_status')
                                        or _APPROVAL_NOT_REQUIRED),
                    'idempotent': True,
                },
                'message': '采购订单已撤回（重复请求）',
            }
        if current_status != _STATUS_SUBMITTED:
            return _envelope_error(
                '当前状态 {0} 不允许撤回（只接受 submitted）'.format(current_status),
                'INVALID_STATUS',
            )

        from meta.core.bo_framework import bo_framework
        result = bo_framework.execute(OBJECT_TYPE, 'crud_update', {
            'id': record_id,
            'status': _STATUS_DRAFT,
            'approval_status': _APPROVAL_WITHDRAWN,
        })
    except Exception as error:  # noqa: BLE001 - 统一转为失败信封
        logger.exception('[document_approval] 采购订单撤回失败: %s', error)
        return _envelope_error('撤回失败: {0}'.format(error))

    if not getattr(result, 'success', False):
        return _envelope_error(
            getattr(result, 'message', None) or '撤回未生效',
            getattr(result, 'error', None),
        )

    # 复核落库结果（与决策同口径，不只信返回值）
    sql, sql_params = apply_tenant_scope(
        'SELECT status FROM {0} WHERE id = ?'.format(table), [record_id], table,
        data_source=ds)
    rows = ds.query(sql, sql_params)
    actual_status = rows[0].get('status') if rows else None
    if str(actual_status) != _STATUS_DRAFT:
        return _envelope_error(
            '撤回未生效（单据状态仍为 {0}）'.format(actual_status),
            'EFFECT_NOT_APPLIED',
        )

    return {
        'success': True,
        'data': {
            'new_status': _STATUS_DRAFT,
            'purchase_order_id': record_id,
            'approval_status': _APPROVAL_WITHDRAWN,
        },
        'message': '采购订单已撤回审批',
    }
