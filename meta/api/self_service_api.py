# -*- coding: utf-8 -*-
"""员工自助门户 HTTP API（T5，P0）。

统一前缀 /api/v1/self，仅挂 login_required：
  身份由 resolve_self_context 一次解析后下传服务层，服务内不二次解析。
"""
import logging
from functools import wraps
from typing import Any, Dict

from flask import Blueprint, Response, g, request, stream_with_context

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import login_required
from meta.services.employee_self_service_service import (
    SelfServiceError,
    cancel_request,
    document_for_download,
    list_catalog,
    list_requests,
    profile_snapshot,
    request_detail,
    resolve_self_context,
    submit_request,
)

logger = logging.getLogger(__name__)

self_service_bp = Blueprint('self_service', __name__)

_data_source = None


def init_self_service_api(data_source=None) -> None:
    """注入应用数据源（app_builder 调用）；未注入时回落到元数据库。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _current_context(ds):
    user = getattr(g, 'current_user', None) or {}
    user_id = user.get('user_id') if isinstance(user, dict) else None
    if not user_id:
        raise SelfServiceError('登录态缺少用户标识', 'SELF_NO_USER', 401)
    return resolve_self_context(ds, int(user_id))


def _handle(fn):
    """SelfServiceError → 统一错误信封；参数错误 → 400。"""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except SelfServiceError as exc:
            return error_response(str(exc), code=exc.code,
                                  status=exc.status_code)
        except ValueError as exc:
            return error_response(str(exc), code='SELF_INVALID_PARAM',
                                  status=400)

    return wrapper


@self_service_bp.route('/api/v1/self/catalog', methods=['GET'])
@login_required
@_handle
def get_catalog():
    ds = _get_data_source()
    _current_context(ds)
    return ok({'items': list_catalog(ds)})


@self_service_bp.route('/api/v1/self/profile', methods=['GET'])
@login_required
@_handle
def get_profile():
    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok(profile_snapshot(ds, ctx))


@self_service_bp.route('/api/v1/self/requests', methods=['POST'])
@login_required
@_handle
def post_request():
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    result = submit_request(
        ds, ctx, body.get('catalog_code'), {
            'title': body.get('title'),
            'description': body.get('description'),
            'need_date': body.get('need_date'),
            'changes': body.get('changes'),
        })
    return ok(result, '申请已提交')


@self_service_bp.route('/api/v1/self/requests', methods=['GET'])
@login_required
@_handle
def get_my_requests():
    ds = _get_data_source()
    ctx = _current_context(ds)
    cursor = request.args.get('cursor')
    limit = request.args.get('limit')
    result = list_requests(
        ds, ctx,
        status=request.args.get('status') or None,
        cursor=int(cursor) if cursor else None,
        limit=int(limit) if limit else 20)
    return ok(result)


@self_service_bp.route(
    '/api/v1/self/requests/<int:request_id>', methods=['GET'])
@login_required
@_handle
def get_request_detail(request_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok(request_detail(ds, ctx, request_id))


@self_service_bp.route(
    '/api/v1/self/requests/<int:request_id>/cancel', methods=['POST'])
@login_required
@_handle
def post_cancel_request(request_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    result = cancel_request(ds, ctx, request_id)
    return ok(result, '申请已撤销')


# P0 无签名 URL 基础设施：归属校验通过后受控流式返回（不走公共静态目录）。
@self_service_bp.route(
    '/api/v1/self/requests/<int:request_id>/documents/'
    '<int:document_id>/download', methods=['GET'])
@login_required
@_handle
def download_document(request_id: int, document_id: int):
    from meta.services import attachment_storage

    ds = _get_data_source()
    ctx = _current_context(ds)
    document = document_for_download(ds, ctx, request_id, document_id)
    storage = attachment_storage.get_storage()
    key = document['document_ref']
    if not storage.exists(key):
        raise SelfServiceError('文书文件不存在', 'SELF_DOCUMENT_NOT_FOUND', 404)
    filename = 'employment-certificate-%s.html' % (
        document.get('document_no') or document_id)
    return Response(
        stream_with_context(storage.iter_chunks(key)),
        mimetype='text/html; charset=utf-8',
        headers={
            'Content-Disposition': 'attachment; filename="%s"' % filename,
            'Cache-Control': 'no-store',
        })


def register_self_service_blueprint(app) -> None:
    app.register_blueprint(self_service_bp)