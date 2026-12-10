# -*- coding: utf-8 -*-
"""HCM 员工自助：审批通过后同事务履约（T4）。

审批决策链（`ApprovalFlow.decide` → `decision_effect` →
`registry.call('service_request.approve')` → 声明式 `apply_state`）**不经过**
BO 拦截器，因此履约挂两个入口，且都要求在同一事务内完成：

  1. `wrap_service_request_approve()`：包住声明式 approve handler。状态落到
     approved 后调用 `fulfill_request`（仅 HR 自助目录项），并把回执
     `new_status` 修正为 completed。异常上抛 → `decision_effect` 判定未生效 →
     决策回滚、任务保持待办（G2）。
  2. `SelfServiceFulfillInterceptor`：覆盖 BO 框架 crud_update 路径（通用 API /
     后台改状态 / 免审批直落），after_action 同事务履约，异常同样上抛回滚。

幂等：`fulfill_request` 对 completed 直接返回 already_completed；拦截器只在
`old_data.status ∉ (approved, completed)` 且目标为 approved 时触发。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Optional

from meta.core.interceptors.base import Interceptor
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

APPROVE_ACTION = 'service_request.approve'
SERVICE_REQUEST_OBJECT = 'service_request'
_STATUS_APPROVED = 'approved'
_STATUS_COMPLETED = 'completed'

_WRAP_FLAG = '_self_service_fulfill_wrapped'


def _scoped_query(ds, sql: str, params, table: str):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=ds)
    return ds.query(scoped_sql, scoped_params)


def _scoped_one(ds, sql: str, params, table: str) -> Optional[Dict[str, Any]]:
    rows = _scoped_query(ds, sql, params, table)
    return rows[0] if rows else None


def hr_catalog_code(ds, request_id: int) -> Optional[str]:
    """返回请求命中的 HR 自助目录 code；非 HR 请求返回 None。"""
    from meta.services.self_service_handlers import HANDLERS

    lines = _scoped_query(
        ds,
        'SELECT catalog_item_id FROM service_request_lines WHERE request_id = ?',
        [int(request_id)], 'service_request_lines')
    for line in lines:
        catalog = _scoped_one(
            ds, 'SELECT code FROM service_catalog_items WHERE id = ?',
            [line.get('catalog_item_id')], 'service_catalog_items') or {}
        code = catalog.get('code')
        if code in HANDLERS:
            return code
    return None


def fulfill_approved_request(ds, request_id: int, *,
                             approved_at: Optional[date] = None
                             ) -> Optional[Dict[str, Any]]:
    """审批通过后履约；非 HR 目录项直接跳过并返回 None。"""
    if hr_catalog_code(ds, request_id) is None:
        return None
    from meta.services.employee_self_service_service import fulfill_request

    return fulfill_request(
        ds, int(request_id), approved_at=approved_at or date.today())


def _request_id(params: Optional[Dict[str, Any]]) -> Optional[int]:
    for key in ('id', 'service_request_id', 'request_id'):
        value = (params or {}).get(key)
        if value in (None, ''):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    return None


def wrap_service_request_approve(registry) -> bool:
    """把履约挂到声明式 approve 动作之后；重复调用幂等。"""
    meta = registry.get(APPROVE_ACTION)
    if meta is None or getattr(meta, _WRAP_FLAG, False):
        return False
    original = meta.handler

    def handler(params, context=None):
        result = original(params, context)
        if not isinstance(result, dict) or not result.get('success'):
            return result
        data = result.get('data')
        if not isinstance(data, dict) or data.get('dry_run'):
            return result
        request_id = _request_id(params or {})
        if request_id is None:
            return result
        from meta.core.action_audit import resolve_action_data_source

        ds = resolve_action_data_source()
        if ds is None:
            return result
        outcome = fulfill_approved_request(ds, request_id)
        if outcome is not None:
            data['new_status'] = outcome.get('status') or _STATUS_COMPLETED
        return result

    meta.handler = handler
    setattr(meta, _WRAP_FLAG, True)
    return True


class SelfServiceFulfillInterceptor(Interceptor):
    """BO 框架写路径：status 落 approved 后同事务履约。"""

    @property
    def priority(self) -> int:
        # 低于 PersistenceInterceptor(95)：after 阶段先持久化再履约；
        # 略晚于需求入口(52)，保证免审批直落已改写 status。
        return 53

    def should_execute(self, context) -> bool:
        if getattr(context.meta_object, 'id', None) != SERVICE_REQUEST_OBJECT:
            return False
        return context.action == 'crud_update'

    def before_action(self, context) -> None:
        return None

    def after_action(self, context) -> None:
        result = getattr(context, 'result', None)
        if result is not None and not getattr(result, 'success', True):
            return
        params = dict(getattr(context, 'params', None) or {})
        if params.get('status') != _STATUS_APPROVED:
            return
        old = getattr(context, 'old_data', None) or {}
        if old.get('status') in (_STATUS_APPROVED, _STATUS_COMPLETED):
            return
        request_id = _request_id(params)
        if request_id is None:
            return
        # 异常上抛：由 BO 事务回滚，避免「已审批但未履约」的悬挂态。
        fulfill_approved_request(context.data_source, request_id)