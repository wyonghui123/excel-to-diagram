# -*- coding: utf-8 -*-
"""
供应商寻源 API（Supplier Sourcing）
====================================

把供应商谈判 / 报价 / 比价 / 授标的命令端点暴露为 HTTP 接口：

    GET  /api/v2/supplier-sourcing/negotiations/<id>/comparison       比价矩阵
    POST /api/v2/supplier-sourcing/negotiations/<id>/publish          发布
    POST /api/v2/supplier-sourcing/negotiations/<id>/close            关闭
    POST /api/v2/supplier-sourcing/negotiations/<id>/evaluation/start 开始评估
    POST /api/v2/supplier-sourcing/negotiations/<id>/award            行级授标
    POST /api/v2/supplier-sourcing/negotiations/<id>/cancel           取消
    POST /api/v2/supplier-sourcing/negotiations/<id>/convert-to-rfq   转 RFQ
    POST /api/v2/supplier-sourcing/negotiations/<id>/responses        代录报价
    POST /api/v2/supplier-sourcing/responses/<id>/withdraw            撤回报价

[分层] api 层**只做参数校验与响应包装**，业务全在
`meta/services/supplier_*_service.py`（首参统一为 `ds`）。

[错误码映射] 服务层 `SupplierSourcingError` 自带 `code` / `status_code`，
直接取用；api 层参数错误（`_ParamError`）统一 400 `INVALID_PARAM`。

[注册] `meta/server.py` 与 `meta/core/app_builder.py` 两处启动路径均需登记。
"""
from typing import Optional

from flask import Blueprint

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.api.pricing_api import (
    _ParamError,
    _as_int,
    _is_blank,
    _json_body,
    _opt_int,
    _req_int,
)
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.supplier_award_service import award as award_service
from meta.services.supplier_compare_service import build_comparison
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    cancel as cancel_negotiation,
    close as close_negotiation,
    convert_to_rfq,
    publish as publish_negotiation,
    start_evaluation,
)
from meta.services.supplier_response_service import (
    submit_response,
    withdraw_response,
)

supplier_sourcing_bp = Blueprint(
    'supplier_sourcing', __name__, url_prefix='/api/v2/supplier-sourcing')

_data_source: Optional[object] = None


def init_supplier_sourcing_services(data_source=None):
    """初始化数据源。测试传入内存 / 临时数据源；生产懒取 meta 库。

    [WARNING] 数据库路径必须走 `get_meta_db_path()`，禁止相对路径。
    """
    global _data_source
    if data_source is not None:
        _data_source = data_source
    elif _data_source is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        _data_source = get_data_source(
            'sqlite', database=get_meta_db_path())
    return _data_source


def _ds():
    return init_supplier_sourcing_services()


def _user_id():
    user = get_current_user() or {}
    return user.get('user_id')


def _fail(exc: Exception):
    """参数 / 服务异常 → 契约错误响应。未识别异常继续上抛。"""
    if isinstance(exc, _ParamError):
        return error_response(str(exc), code='INVALID_PARAM', status=400)
    if isinstance(exc, SupplierSourcingError):
        return error_response(
            exc.message, code=exc.code, status=exc.status_code)
    raise exc


# ----------------------------------------------------------------------
# 比价
# ----------------------------------------------------------------------
@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/comparison', methods=['GET'])
@login_required
@require_permission('supplier_negotiation:read')
def get_comparison(negotiation_id: int):
    """构建比价矩阵；密封报价截止前返回 403 `SEALED_BEFORE_DUE`。"""
    try:
        return ok(build_comparison(
            _ds(), negotiation_id, user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


# ----------------------------------------------------------------------
# 状态流转
# ----------------------------------------------------------------------
@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/publish', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:publish')
def publish(negotiation_id: int):
    """发布谈判：draft → published（校验截止时间 / 行 / 受邀供应商）。"""
    try:
        return ok(publish_negotiation(
            _ds(), negotiation_id, user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/close', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:update')
def close(negotiation_id: int):
    """关闭谈判：published → closed。"""
    try:
        return ok(close_negotiation(
            _ds(), negotiation_id, user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/evaluation/start', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:update')
def start_negotiation_evaluation(negotiation_id: int):
    """开始评估：closed → evaluating；可选把指定响应置 shortlisted。

    请求体（可空）：
        response_ids  选填  要置为 shortlisted 的报价 id 数组
    """
    try:
        body = _json_body()
        response_ids = body.get('response_ids')
        if response_ids is not None:
            if not isinstance(response_ids, list):
                raise _ParamError('response_ids 必须为数组')
            response_ids = [_as_int(v, 'response_ids') for v in response_ids]
        return ok(start_evaluation(
            _ds(), negotiation_id, user_id=_user_id(),
            response_ids=response_ids))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/cancel', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:update')
def cancel(negotiation_id: int):
    """取消谈判（头 + 行置 cancelled，审计记录原因）。

    请求体（可空）：
        reason  选填  取消原因
    """
    try:
        reason = _json_body().get('reason')
        reason = '' if _is_blank(reason) else str(reason).strip()
        return ok(cancel_negotiation(
            _ds(), negotiation_id, user_id=_user_id(), reason=reason))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/convert-to-rfq', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:create')
def convert(negotiation_id: int):
    """复制为新 draft RFQ（parent_negotiation_id + revision_no+1，重新取号）。"""
    try:
        return ok(convert_to_rfq(
            _ds(), negotiation_id, user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


# ----------------------------------------------------------------------
# 授标
# ----------------------------------------------------------------------
@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/award', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:award')
def award(negotiation_id: int):
    """行级授标。

    请求体：
        awards:[{response_line_id, awarded_qty, award_reason}]  必填
        award_outcome      选填  po | price_only | contract（缺省取谈判头）
        reason             选填  授标原因（逐行未填时兜底）
        approval_task_id   选填  关联审批任务 id
    """
    try:
        body = _json_body()
        awards = body.get('awards')
        if not isinstance(awards, list) or not awards:
            raise _ParamError('awards 必须为非空数组')
        for index, item in enumerate(awards):
            if not isinstance(item, dict):
                raise _ParamError('awards[{0}] 必须为对象'.format(index))
            _req_int(item, 'response_line_id')
        return ok(award_service(
            _ds(), negotiation_id, awards,
            user_id=_user_id(),
            award_outcome=(body.get('award_outcome') or None),
            reason=(body.get('reason') or ''),
            approval_task_id=_opt_int(body, 'approval_task_id'),
        ))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


# ----------------------------------------------------------------------
# 报价
# ----------------------------------------------------------------------
@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/responses', methods=['POST'])
@login_required
@require_permission('supplier_response:create')
def submit_negotiation_response(negotiation_id: int):
    """代录 / 提交一份报价（自动生成下一修订号）。

    请求体：见 `supplier_response_service.submit_response`
    （`supplier_party_id`、`lines[]` 必填）。
    """
    try:
        body = _json_body()
        _req_int(body, 'supplier_party_id')
        lines = body.get('lines')
        if not isinstance(lines, list) or not lines:
            raise _ParamError('lines 必须为非空数组')
        for index, line in enumerate(lines):
            if not isinstance(line, dict):
                raise _ParamError('lines[{0}] 必须为对象'.format(index))
        return ok(submit_response(
            _ds(), negotiation_id, body, user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


@supplier_sourcing_bp.route(
    '/responses/<int:response_id>/withdraw', methods=['POST'])
@login_required
@require_permission('supplier_response:update')
def withdraw(response_id: int):
    """撤回报价：仅 submitted / shortlisted 可撤回。"""
    try:
        return ok(withdraw_response(
            _ds(), response_id, user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)
