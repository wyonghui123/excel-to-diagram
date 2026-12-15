# -*- coding: utf-8 -*-
"""[B6-T6 2026-12-15] 服务台代理侧接口（消息时间线 / 回复 / 内部备注）。

与 /api/v1/self/help/*（员工自助）分域：
  · GET  /api/v1/helpdesk/cases/<id>/messages
      需要 case_message:read；INTERNAL 消息仅 case_message:read_internal 可见。
  · POST /api/v1/helpdesk/cases/<id>/messages
      需要 case_message:create；写 PUBLIC 回复或 INTERNAL 备注统一走
      HelpdeskService.post_message（首响/阶段联动在服务层唯一处理）。
"""
from __future__ import annotations

from functools import wraps

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.core.permission_gate import evaluate_code
from meta.services.auth_middleware import login_required
from meta.services.helpdesk import HelpdeskService, HelpdeskServiceError
from meta.services.kb_article_service import (
    KbArticleService,
    KbArticleServiceError,
)

helpdesk_bp = Blueprint('helpdesk', __name__)

_data_source = None

_SERVICE_ERROR_STATUS = {
    'HELPDESK_CASE_NOT_FOUND': 404,
    'HELPDESK_ELIGIBILITY_DENIED': 403,
    'KB_ARTICLE_NOT_FOUND': 404,
}

_INTERNAL_PERMISSION = 'case_message:read_internal'


def init_helpdesk_api(data_source=None) -> None:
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
        except HelpdeskServiceError as exc:
            return error_response(
                exc.message,
                code=exc.code,
                status=_SERVICE_ERROR_STATUS.get(exc.code, 400))
        except KbArticleServiceError as exc:
            return error_response(
                exc.message,
                code=exc.code,
                status=_SERVICE_ERROR_STATUS.get(exc.code, 400))
        except ValueError as exc:
            return error_response(str(exc), code='HELPDESK_INVALID_PARAM',
                                  status=400)

    return wrapper


def _current_user() -> dict:
    return getattr(g, 'current_user', None) or {}


def _actor_id(user: dict) -> str:
    value = user.get('user_id') if isinstance(user, dict) else None
    return str(value) if value not in (None, '') else ''


def _actor_name(user: dict) -> str:
    if not isinstance(user, dict):
        return ''
    return str(user.get('name') or user.get('username') or
               user.get('display_name') or '')


@helpdesk_bp.route(
    '/api/v1/helpdesk/cases/<int:case_id>/messages', methods=['GET'])
@login_required
@require_permission('case_message:read')
@_handle
def get_case_messages(case_id: int):
    user = _current_user()
    can_internal = bool(evaluate_code(user, _INTERNAL_PERMISSION))
    items = HelpdeskService(_get_data_source()).list_messages(
        case_id, include_internal=can_internal)
    return ok({'items': items, 'can_internal': can_internal})


@helpdesk_bp.route(
    '/api/v1/helpdesk/cases/<int:case_id>/messages', methods=['POST'])
@login_required
@require_permission('case_message:create')
@_handle
def post_case_message(case_id: int):
    user = _current_user()
    body = request.get_json(silent=True) or {}
    visibility = str(body.get('visibility') or 'PUBLIC').strip().upper()
    if visibility == 'INTERNAL' and not evaluate_code(
            user, _INTERNAL_PERMISSION):
        return error_response('无内部备注权限', code='forbidden', status=403)
    message = HelpdeskService(_get_data_source()).post_message(
        case_id, body.get('body') or '', visibility=visibility,
        actor=_actor_id(user), author_name=_actor_name(user))
    return ok({'message': message}, '消息已发送')


@helpdesk_bp.route(
    '/api/v1/kb/articles/<int:article_id>/feedback', methods=['GET'])
@login_required
@require_permission('kb_article:read')
@_handle
def get_kb_article_feedback(article_id: int):
    return ok(KbArticleService(_get_data_source()).list_feedback(article_id))


def register_helpdesk_blueprint(app) -> None:
    app.register_blueprint(helpdesk_bp)
