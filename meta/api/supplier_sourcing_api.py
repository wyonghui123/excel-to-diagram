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

from flask import Blueprint, request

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
from meta.services.supplier_award_service import (
    award as award_service,
    reopen_award,
)
from meta.services.supplier_compare_service import build_comparison
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    cancel as cancel_negotiation,
    close as close_negotiation,
    convert_to_rfq,
    create_from_requisition,
    publish as publish_negotiation,
    start_evaluation,
)
from meta.services.supplier_response_service import (
    submit_response,
    withdraw_response,
)
from meta.services.supplier_sourcing_import_service import (
    LINE_OBJECT,
    SUPPLIER_OBJECT,
    cleanup_upload,
    import_children,
    save_upload,
)

supplier_sourcing_bp = Blueprint(
    'supplier_sourcing', __name__, url_prefix='/api/v2/supplier-sourcing')

#: 请购转寻源的薄适配蓝图（spec §19.1）。
requisition_sourcing_bp = Blueprint(
    'requisition_sourcing', __name__, url_prefix='/api/v2/requisitions')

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


def _optional_text(value, field: str, limit: int = 200) -> str:
    """可选文本参数：空白归空串，超长报 400。"""
    if _is_blank(value):
        return ''
    text = str(value).strip()
    if len(text) > limit:
        raise _ParamError('{0} 不能超过 {1} 个字符'.format(field, limit))
    return text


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
    """关闭谈判：published → bidding_closed（无中标结论与原因写入审计）。

    请求体（可空）：
        conclusion  选填  关闭结论（≤200 字符）
        reason      选填  关闭原因
    """
    try:
        body = _json_body()
        conclusion = _optional_text(body.get('conclusion'), 'conclusion')
        reason = _optional_text(body.get('reason'), 'reason')
        return ok(close_negotiation(
            _ds(), negotiation_id, user_id=_user_id(),
            conclusion=conclusion, reason=reason))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/evaluation/start', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:update')
def start_negotiation_evaluation(negotiation_id: int):
    """开始评估：bidding_closed → evaluating；可选把指定响应置 shortlisted。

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
    """取消谈判（头 + 行置 cancelled，审计记录结论/原因）。

    请求体（可空）：
        conclusion  选填  取消结论（≤200 字符）
        reason      选填  取消原因
    """
    try:
        body = _json_body()
        conclusion = _optional_text(body.get('conclusion'), 'conclusion')
        reason = _optional_text(body.get('reason'), 'reason')
        return ok(cancel_negotiation(
            _ds(), negotiation_id, user_id=_user_id(),
            reason=reason, conclusion=conclusion))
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


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/award/reopen', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:award')
def reopen_award_route(negotiation_id: int):
    """撤销授标：awarded → evaluating（下游单据须已 draft/cancelled）。

    请求体（可空）：
        reason  选填  撤销原因
    """
    try:
        reason = _optional_text(_json_body().get('reason'), 'reason')
        return ok(reopen_award(
            _ds(), negotiation_id, user_id=_user_id(), reason=reason))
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


# ----------------------------------------------------------------------
# 受限 Excel 导入（spec §16.2 / §19.3）
# ----------------------------------------------------------------------
def _run_import(negotiation_id: int, object_type: str):
    """公共导入流程：保存临时文件 → 校验/写入 → 清理。"""
    path = None
    try:
        path = save_upload(request.files.get('file'))
        return ok(import_children(
            _ds(), negotiation_id, object_type, path,
            mode=(request.form.get('mode') or 'preview'),
            conflict_strategy=(request.form.get('conflict_strategy')
                               or 'upsert'),
            user_id=_user_id()))
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)
    finally:
        cleanup_upload(path)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/lines/import', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:update')
def import_lines(negotiation_id: int):
    """导入谈判需求行（仅草稿；`mode=preview|execute`）。"""
    return _run_import(negotiation_id, LINE_OBJECT)


@supplier_sourcing_bp.route(
    '/negotiations/<int:negotiation_id>/suppliers/import', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:update')
def import_suppliers(negotiation_id: int):
    """导入受邀供应商（仅草稿；`mode=preview|execute`）。"""
    return _run_import(negotiation_id, SUPPLIER_OBJECT)


# ----------------------------------------------------------------------
# 请购转寻源（薄适配：转调供应商寻源服务）
# ----------------------------------------------------------------------
@requisition_sourcing_bp.route(
    '/<int:requisition_id>/to-sourcing', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:create')
def to_sourcing(requisition_id: int):
    """把已批准请购的选定行转为一张 draft 询价单。

    请求体：
        line_ids         必填  请购行 id 数组
        buyer_user_id    必填  采购员用户 id
        due_at           必填  报价截止时间
        negotiation_type 选填  rfq（默认）/ rfi
        supplier_ids     选填  受邀供应商 id 数组
        visibility_mode  选填  open / blind / sealed
        title / currency_id / award_outcome / remarks  选填
    """
    try:
        body = _json_body()
        line_ids = body.get('line_ids')
        if not isinstance(line_ids, list) or not line_ids:
            raise _ParamError('line_ids 必须为非空数组')
        line_ids = [_as_int(v, 'line_ids') for v in line_ids]
        _req_int(body, 'buyer_user_id')
        if _is_blank(body.get('due_at')):
            raise _ParamError('due_at 不能为空')

        payload = dict(body)
        payload['line_ids'] = line_ids
        payload['requisition_id'] = requisition_id
        data = create_from_requisition(
            _ds(), payload, user_id=_user_id())
        return ok({
            'negotiation_ids': [data['negotiation_id']],
            'negotiation_id': data['negotiation_id'],
            'negotiation_no': data['negotiation_no'],
            'line_ids': data['line_ids'],
            'supplier_ids': data['supplier_ids'],
            'status': data['status'],
            'requisition_id': data['requisition_id'],
        })
    except (SupplierSourcingError, _ParamError) as exc:
        return _fail(exc)
