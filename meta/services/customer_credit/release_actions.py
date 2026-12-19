# -*- coding: utf-8 -*-
"""客户信用特批 action_runtime handlers（create/cancel/approve/reject）。

路由声明见 meta/schemas/customer_credit_release_request.yaml `action_runtime`；
审批通过/驳回由平台审批任务 decision_actions 触发同名动作。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.action_handler import (
    resolve_actor,
    resolve_int_param,
    run_handler,
)
from meta.services.customer_credit.common import jsonable
from meta.services.customer_credit.release_service import ReleaseService


def _actor_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> Optional[int]:
    raw = (params or {}).get('actor_id')
    if raw in (None, ''):
        raw = resolve_actor(context)
    if isinstance(raw, dict):
        raw = raw.get('id') or raw.get('user_id')
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _request_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> int:
    return int(resolve_int_param(params, context, ['id', 'request_id'],
                                 name='特批申请 id'))


def create_request_handler(params, context=None):
    def _run(ds, p, c):
        service = ReleaseService(ds)
        row = service.create_request(
            p.get('source_doc_type'), p.get('source_doc_id'), p.get('reason'),
            actor_id=_actor_id(p, c), valid_until=p.get('valid_until'),
            as_of_date=p.get('as_of_date'))
        return jsonable(row)
    return run_handler(_run, params, context, success_message='特批申请已创建')


def cancel_request_handler(params, context=None):
    def _run(ds, p, c):
        service = ReleaseService(ds)
        row = service.cancel_request(
            _request_id(p, c), actor_id=_actor_id(p, c), reason=p.get('reason'))
        return jsonable(row)
    return run_handler(_run, params, context, success_message='特批申请已撤销')


def approve_handler(params, context=None):
    def _run(ds, p, c):
        service = ReleaseService(ds)
        row = service.on_approved(
            _request_id(p, c), approver_id=_actor_id(p, c),
            task_id=p.get('task_id') or (c or {}).get('task_id'),
            comment=p.get('comment'))
        return jsonable(row)
    return run_handler(_run, params, context, success_message='特批已批准')


def reject_handler(params, context=None):
    def _run(ds, p, c):
        service = ReleaseService(ds)
        reason = p.get('reason') or p.get('reject_reason') or p.get('comment')
        row = service.on_rejected(
            _request_id(p, c), reject_reason=reason,
            approver_id=_actor_id(p, c),
            task_id=p.get('task_id') or (c or {}).get('task_id'))
        return jsonable(row)
    return run_handler(_run, params, context, success_message='特批已驳回')


__all__ = [
    'create_request_handler', 'cancel_request_handler',
    'approve_handler', 'reject_handler',
]
