# -*- coding: utf-8 -*-
"""客服工作台 API（cs_case_view 只读查询投影 + 详情侧栏）。

依据: docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
      §5.2 / §7 / §9 T7

路由（v1）:
  GET /api/v1/cs/workbench/cases        工作台列表（筛选 / 多键排序 / 分页 / 关键字）
  GET /api/v1/cs/workbench/cases/<id>   详情 + 侧栏（订单 / 售后 / 证据 / 知识占位）

权限: cs_workbench:view；租户隔离 + 店铺数据范围（allowed_shop_ids）。
委托动作（claim / assign / reply 等）在 T8 接入，本模块只读。
"""
from __future__ import annotations

from functools import wraps

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok, ok_list
from meta.services.auth_middleware import login_required, require_permission
from meta.services.omni_common import as_int
from meta.services.omni_cs_action_service import (
    CsActionError,
    CsActionService,
)
from meta.services.omni_cs_workbench_service import CaseWorkbenchService

cs_workbench_bp = Blueprint('cs_workbench', __name__)

_data_source = None

_RESERVED_PARAMS = ('page', 'page_size', 'keyword', 'ordering')


def init_cs_workbench_api(data_source=None) -> None:
    """注入应用数据源（app_builder / server 调用）。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _handle(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as exc:
            return error_response(str(exc), code='CS_WORKBENCH_INVALID_PARAM',
                                  status=400)

    return wrapper


def _allowed_shop_ids():
    """沿用既有店铺数据范围口径（与 omni 读模型一致）。"""
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_shop_ids', 'manageable_shop_ids', 'shop_ids',
                'data_scope_channel_shop_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    return None


@cs_workbench_bp.route('/api/v1/cs/workbench/cases', methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def list_workbench_cases():
    filters = {
        key: value for key, value in request.args.items()
        if key not in _RESERVED_PARAMS
    }
    result = CaseWorkbenchService(_get_data_source()).list_cases(
        filters=filters,
        keyword=request.args.get('keyword'),
        page=request.args.get('page', 1),
        page_size=request.args.get('page_size', 20),
        ordering=request.args.get('ordering'),
        allowed_shop_ids=_allowed_shop_ids(),
    )
    return ok_list(result['items'], total=result['total'],
                   page=result['page'], page_size=result['page_size'])


@cs_workbench_bp.route('/api/v1/cs/workbench/cases/<int:case_id>',
                       methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def get_workbench_case(case_id: int):
    detail = CaseWorkbenchService(_get_data_source()).get_case_detail(
        case_id, allowed_shop_ids=_allowed_shop_ids())
    if detail is None:
        return error_response('案例不存在或无权访问',
                              code='CS_CASE_NOT_FOUND', status=404)
    return ok(detail)


# ---------------------------------------------------------------- T8 委托动作
def _permissions():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return []
    perms = user.get('permissions')
    if isinstance(perms, (list, tuple, set)):
        return list(perms)
    return []


def _actor():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return ''
    return str(user.get('username') or user.get('user_id') or '')


def _json_body():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/actions/<action>',
    methods=['POST'])
@login_required
def submit_workbench_action(case_id: int, action: str):
    try:
        result = CsActionService(_get_data_source()).submit_action(
            case_id, action, _json_body(),
            actor=_actor(), permissions=_permissions(),
            allowed_shop_ids=_allowed_shop_ids())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(result)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/actions',
    methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
def list_workbench_actions(case_id: int):
    items = CsActionService(_get_data_source()).list_actions(case_id)
    return ok({'items': items, 'total': len(items), 'read_only': True})


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/case-actions/<int:action_id>/approve',
    methods=['POST'])
@login_required
def approve_workbench_action(action_id: int):
    body = _json_body()
    try:
        row = CsActionService(_get_data_source()).approve_action(
            action_id, actor=_actor(),
            comment=str(body.get('comment') or ''), permissions=_permissions())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(row)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/case-actions/<int:action_id>/reject',
    methods=['POST'])
@login_required
def reject_workbench_action(action_id: int):
    body = _json_body()
    try:
        row = CsActionService(_get_data_source()).reject_action(
            action_id, actor=_actor(),
            comment=str(body.get('comment') or ''), permissions=_permissions())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(row)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/case-actions/<int:action_id>/execute',
    methods=['POST'])
@login_required
def execute_workbench_action(action_id: int):
    body = _json_body()
    try:
        row = CsActionService(_get_data_source()).execute_approved(
            action_id, body.get('payload') or body,
            actor=_actor(), permissions=_permissions())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(row)
