# -*- coding: utf-8 -*-
"""领料出库单 BO Action（声明见 `meta/schemas/inventory_issue.yaml`）。

`action_runtime:` 共 7 个 handler，模块内必须同名存在（启动期校验
`register_declared_actions` 会 import 本模块并 getattr，缺失即
DeclarationError）：

  · `inventory_issue.create_from_allocation_handler`
  · `inventory_issue.submit_handler`
  · `inventory_issue.approve_handler`
  · `inventory_issue.issue_handler`
  · `inventory_issue.close_handler`
  · `inventory_issue.cancel_handler`
  · `inventory_issue.reverse_handler`

口径与 ``receipt_actions`` 对齐：
  · ``inject_user_context`` 把请求用户塞进 BO 框架上下文（审计依赖）；
  · 参数统一取 ``inventory_issue_id`` 或 ``id``；
  · 返回 ``{success, data, message, code}``，业务异常翻译为 ``code``；
  · 事务边界在服务层（``with ds.transaction()``），handler 不再包裹。
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.services.inventory_issue_service import (
    InventoryIssueError,
    InventoryIssueService,
)

logger = logging.getLogger(__name__)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _issue_id(params: Dict[str, Any]) -> Any:
    return params.get('inventory_issue_id') or params.get('id')


def _actor(params: Dict[str, Any], context: Any = None) -> Any:
    for source in (params, getattr(context, 'params', None) or {},
                   getattr(context, 'user', None) or {}):
        if isinstance(source, dict):
            for key in ('actor', 'user_id', 'operator', 'created_by'):
                if not _blank(source.get(key)):
                    return source.get(key)
    return None


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _service() -> InventoryIssueService:
    return InventoryIssueService()


def create_from_allocation_handler(params: Dict[str, Any],
                                   context: Any = None) -> Dict[str, Any]:
    """BO Action：active 需求分配 → 草稿出库单（幂等）。"""
    inject_user_context()
    allocation_id = params.get('allocation_id') or params.get('demand_allocation_id')
    if _blank(allocation_id):
        return _fail('缺少 allocation_id', 'INVALID_ARGUMENT')
    service = _service()
    try:
        result = service.create_from_allocation(
            allocation_id,
            issue_date=params.get('issue_date') or None,
            location_id=params.get('location_id') or None,
            remark=params.get('remark'),
            lines=params.get('lines'),
            requested_by=params.get('requested_by') or _actor(params, context),
            document_type_id=params.get('document_type_id') or None,
        )
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    return _ok(result, '已生成领料出库单 %s' % result.get('issue_no'))


def submit_handler(params: Dict[str, Any],
                   context: Any = None) -> Dict[str, Any]:
    """BO Action：draft → submitted。"""
    inject_user_context()
    issue_id = _issue_id(params)
    if _blank(issue_id):
        return _fail('缺少 inventory_issue_id', 'INVALID_ARGUMENT')
    try:
        result = _service().submit(issue_id, actor=_actor(params, context))
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    return _ok(result, '领料出库单 %s 已提交' % result.get('issue_no'))


def approve_handler(params: Dict[str, Any],
                    context: Any = None) -> Dict[str, Any]:
    """BO Action：submitted → approved。"""
    inject_user_context()
    issue_id = _issue_id(params)
    if _blank(issue_id):
        return _fail('缺少 inventory_issue_id', 'INVALID_ARGUMENT')
    try:
        result = _service().approve(
            issue_id, approved_by=params.get('approved_by') or _actor(params, context),
            actor=_actor(params, context))
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    return _ok(result, '领料出库单 %s 已审批' % result.get('issue_no'))


def issue_handler(params: Dict[str, Any],
                  context: Any = None) -> Dict[str, Any]:
    """BO Action：approved → issued（过账 / 序列 / 分配 / 建卡，幂等）。"""
    inject_user_context()
    issue_id = _issue_id(params)
    if _blank(issue_id):
        return _fail('缺少 inventory_issue_id', 'INVALID_ARGUMENT')
    try:
        result = _service().issue(issue_id, actor=_actor(params, context))
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    return _ok(result, '领料出库单 %s 已出库' % result.get('issue_no'))


def close_handler(params: Dict[str, Any],
                  context: Any = None) -> Dict[str, Any]:
    """BO Action：issued → closed。"""
    inject_user_context()
    issue_id = _issue_id(params)
    if _blank(issue_id):
        return _fail('缺少 inventory_issue_id', 'INVALID_ARGUMENT')
    try:
        result = _service().close(issue_id, actor=_actor(params, context))
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    return _ok(result, '领料出库单 %s 已关闭' % result.get('issue_no'))


def cancel_handler(params: Dict[str, Any],
                   context: Any = None) -> Dict[str, Any]:
    """BO Action：draft / submitted / approved → cancelled。"""
    inject_user_context()
    issue_id = _issue_id(params)
    if _blank(issue_id):
        return _fail('缺少 inventory_issue_id', 'INVALID_ARGUMENT')
    try:
        result = _service().cancel(
            issue_id, remark=params.get('remark'), actor=_actor(params, context))
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    return _ok(result, '领料出库单 %s 已取消' % result.get('issue_no'))


def reverse_handler(params: Dict[str, Any],
                    context: Any = None) -> Dict[str, Any]:
    """BO Action：issued → reversed（红字单 + REVERSAL + 序列回库）。"""
    inject_user_context()
    issue_id = _issue_id(params)
    if _blank(issue_id):
        return _fail('缺少 inventory_issue_id', 'INVALID_ARGUMENT')
    try:
        result = _service().reverse(
            issue_id, remark=params.get('remark'), actor=_actor(params, context))
    except InventoryIssueError as error:
        return _fail(str(error), error.code)
    red = (result or {}).get('red_letter') or {}
    return _ok(result, '已生成红字出库单 %s' % red.get('issue_no'))
