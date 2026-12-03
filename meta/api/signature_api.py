# -*- coding: utf-8 -*-
"""[电子签署 P0] API：请求编排 + 回调 + 服务商配置。

路由：
    POST   /api/v1/signature_requests
    GET    /api/v1/signature_requests
    GET    /api/v1/signature_requests/<id>
    POST   /api/v1/signature_requests/<id>/submit
    POST   /api/v1/signature_requests/<id>/cancel
    GET    /api/v1/signature/providers
    POST   /api/v1/signature/providers
    POST   /api/v1/signature_callbacks/<provider_code>   （厂商回调，不走登录态）

P0 边界：签署页、证据包下载、外部托管导入在 P1。
"""

import json

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok, ok_list
from meta.core.tenant_context import current_tenant_id
from meta.services import attachment_service
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.signature import providers as provider_registry
from meta.services.signature import service
from meta.services.signature.providers.base import CallbackVerificationError, ProviderError
from meta.services.signature.service import SignatureError

signature_bp = Blueprint('signature', __name__, url_prefix='/api/v1')


def _ds():
    return attachment_service._ds()


def _tid():
    return int(current_tenant_id())


def _user_name():
    info = get_current_user() or {}
    return info.get('username') or info.get('user_name') or info.get('display_name') or 'system'


def _body():
    data = request.get_json(silent=True)
    return data if data is not None else {}


def _fail(exc):
    return error_response(exc.message, exc.code, exc.status)


# ------------------------------------------------------------------ requests

@signature_bp.route('/signature_requests', methods=['POST'])
@login_required
def create_signature_request():
    body = _body()
    payload = body.get('request') or body
    payload.setdefault('requested_by', _user_name())
    participants = body.get('participants') or payload.pop('participants', []) or []
    documents = body.get('documents') or payload.pop('documents', []) or []
    try:
        result = service.create_draft(_ds(), payload, participants, documents,
                                      tenant_id=_tid())
    except SignatureError as exc:
        return _fail(exc)
    return ok(result), (201 if result.get('created') else 200)


@signature_bp.route('/signature_requests', methods=['GET'])
@login_required
def list_signature_requests():
    try:
        items = service.list_requests(
            _ds(), tenant_id=_tid(),
            status=request.args.get('status') or None,
            business_object_type=request.args.get('business_object_type') or None,
            limit=min(int(request.args.get('limit') or 50), 200))
    except SignatureError as exc:
        return _fail(exc)
    return ok_list(items)


@signature_bp.route('/signature_requests/<int:request_id>', methods=['GET'])
@login_required
def get_signature_request(request_id):
    try:
        return ok(service.get_request_detail(_ds(), request_id, tenant_id=_tid()))
    except SignatureError as exc:
        return _fail(exc)


@signature_bp.route('/signature_requests/<int:request_id>/submit', methods=['POST'])
@login_required
def submit_signature_request(request_id):
    body = _body()
    try:
        result = service.submit_request(
            _ds(), request_id, tenant_id=_tid(),
            provider_id=body.get('provider_id'))
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result)


@signature_bp.route('/signature_requests/<int:request_id>/cancel', methods=['POST'])
@login_required
def cancel_signature_request(request_id):
    try:
        result = service.cancel_request(
            _ds(), request_id, tenant_id=_tid(),
            reason=_body().get('reason'))
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result)


# ------------------------------------------------------------------ providers

@signature_bp.route('/signature/providers', methods=['GET'])
@login_required
def list_signature_providers():
    rows = _ds().find(service.TABLE_PROVIDER, {'tenant_id': _tid()},
                      order_by='id ASC')
    return ok_list(rows)


@signature_bp.route('/signature/providers', methods=['POST'])
@login_required
def create_signature_provider():
    body = _body()
    for key in ('code', 'name', 'adapter'):
        if not body.get(key):
            return error_response('缺少必填字段: %s' % key, 'SIGNATURE_INVALID', 400)
    capabilities = body.get('capabilities_json') or []
    if isinstance(capabilities, str):
        try:
            capabilities = json.loads(capabilities)
        except ValueError:
            return error_response('capabilities_json 非法 JSON', 'SIGNATURE_INVALID', 400)
    try:
        provider_registry.validate_capabilities(body['adapter'], capabilities)
    except ProviderError as exc:
        return error_response(str(exc), 'SIGNATURE_INVALID_PROVIDER', 400)

    now = service._now()
    row_id = _ds().insert(service.TABLE_PROVIDER, {
        'created_at': now,
        'created_by': _user_name(),
        'code': body['code'],
        'name': body['name'],
        'adapter': body['adapter'],
        'endpoint': body.get('endpoint'),
        'credential_ref': body.get('credential_ref'),
        'capabilities_json': json.dumps(capabilities),
        'compliance_json': json.dumps(body.get('compliance_json') or []),
        'region': body.get('region') or 'CN',
        'deployment': body.get('deployment') or 'cloud',
        'is_active': int(body.get('is_active', 1)),
        'tenant_id': _tid(),
    })
    return ok(_ds().find_by_id(service.TABLE_PROVIDER, row_id)), 201


# ------------------------------------------------------------------ callback

@signature_bp.route('/signature_callbacks/<provider_code>', methods=['POST'])
def signature_callback(provider_code):
    """厂商回调：验签失败 401，重复投递 200 且 duplicate=True。"""
    try:
        result = service.handle_callback(
            _ds(), provider_code, request.headers, request.get_data(),
            tenant_id=_tid())
    except CallbackVerificationError as exc:
        return error_response(str(exc), 'SIGNATURE_CALLBACK_UNAUTHORIZED', 401)
    except SignatureError as exc:
        return _fail(exc)
    except ProviderError as exc:
        return error_response(str(exc), 'SIGNATURE_INVALID_PROVIDER', 400)
    return ok(result)


def _provider_fail(exc):
    if isinstance(exc, SignatureError):
        return _fail(exc)
    return error_response(str(exc), 'SIGNATURE_PROVIDER_ERROR', 400)