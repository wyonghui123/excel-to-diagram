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
from meta.services.omni_cs_workbench_service import CaseWorkbenchService
from meta.services.omni_common import as_int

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
