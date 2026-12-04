# -*- coding: utf-8 -*-
"""[电子签署 P0] API：请求编排 + 回调 + 服务商配置。

路由：
    POST   /api/v1/signature_requests
    GET    /api/v1/signature_requests
    GET    /api/v1/signature_requests/<id>
    PATCH  /api/v1/signature_requests/<id>              （编辑草稿）
    POST   /api/v1/signature_requests/import            （导入外部托管）
    POST   /api/v1/signature_requests/<id>/submit
    POST   /api/v1/signature_requests/<id>/cancel
    POST   /api/v1/signature_requests/<id>/fail              （人工置失败）
    POST   /api/v1/signature_requests/<id>/remind              （催办）
    POST   /api/v1/signature_requests/<id>/evidence    （生成证据包）
    GET    /api/v1/signature_evidence/<id>/download    （下载证据包）
    GET    /api/v1/signature/providers
    POST   /api/v1/signature/providers
    POST   /api/v1/signature_callbacks/<provider_code>   （厂商回调，不走登录态）
    GET    /api/v1/signature/sign/<token>                （外部签署页，不走登录态）
    POST   /api/v1/signature/sign/<token>                （外部签署动作，不走登录态）

P0 边界：外部托管导入在 P1。
"""

import json
from urllib.parse import quote

from flask import Blueprint, Response, request, send_file

from meta.api._response_contract import error_response, ok, ok_list
from meta.api.decorators import require_permission
from meta.core.permission_gate import evaluate_code
from meta.core.tenant_context import current_tenant_id
from meta.services import attachment_service
from meta.services.attachment_service import AttachmentError
from meta.services.attachment_storage import get_storage
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.signature import evidence
from meta.services.signature import profile as profile_registry
from meta.services.signature import providers as provider_registry
from meta.services.signature import service
from meta.services.signature import ui as signature_ui
from meta.services.signature.profile import ProfileError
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


def _user():
    """附件下载鉴权用（与 attachment_api 同口径）。"""
    info = get_current_user() or {}
    is_admin = bool(info.get('is_admin'))
    if not is_admin:
        try:
            from meta.services.auth_middleware import is_admin as _is_admin
            is_admin = bool(_is_admin(info))
        except Exception:  # noqa: BLE001 - 鉴权辅助不可用按非管理员
            is_admin = False
    return {
        'user_id': info.get('user_id') or info.get('id'),
        'user_name': (info.get('username') or info.get('user_name')
                      or info.get('display_name')),
        'is_admin': is_admin,
        'ip_address': _client_ip(),
        'user_agent': request.headers.get('User-Agent'),
    }


def _body():
    data = request.get_json(silent=True)
    return data if data is not None else {}


def _client_ip():
    forwarded = request.headers.get('X-Forwarded-For') or ''
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.remote_addr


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
    """列表：支持 offset / q / scene / origin / 多值 status，返回 total。"""
    statuses = request.args.getlist('status')
    if len(statuses) == 1 and ',' in statuses[0]:
        statuses = [s.strip() for s in statuses[0].split(',') if s.strip()]
    limit = min(int(request.args.get('limit') or 50), 200)
    # 非正整数视为未传（AC-A5.2：忽略而非报错）
    bo_id = None
    raw_bo_id = (request.args.get('business_object_id') or '').strip()
    if raw_bo_id:
        try:
            parsed = int(raw_bo_id)
            bo_id = parsed if parsed > 0 else None
        except (TypeError, ValueError):
            bo_id = None
    try:
        items, total = service.list_requests(
            _ds(), tenant_id=_tid(),
            statuses=statuses or None,
            scene=request.args.get('scene') or None,
            origin=request.args.get('origin') or None,
            q=(request.args.get('q') or '').strip() or None,
            business_object_type=request.args.get('business_object_type') or None,
            business_object_id=bo_id,
            offset=max(int(request.args.get('offset') or 0), 0),
            limit=limit)
        signature_ui.inject_actions(
            _ds(), items, tenant_id=_tid(), is_admin=_user()['is_admin'],
            can_fail=evaluate_code(_user(), 'signature_request:fail'))
    except SignatureError as exc:
        return _fail(exc)
    return ok_list(items, total=total, page_size=limit)


@signature_bp.route('/signature_requests/import', methods=['POST'])
@login_required
def import_signature_request():
    """导入外部托管签署（ERP 推送）；平台只同步不发起。"""
    body = _body()
    payload = body.get('request') or body
    payload.setdefault('requested_by', _user_name())
    participants = body.get('participants') or payload.pop('participants', []) or []
    documents = body.get('documents') or payload.pop('documents', []) or []
    try:
        result = service.import_external(
            _ds(), payload, participants, documents, tenant_id=_tid())
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result), (201 if result.get('created') else 200)


@signature_bp.route('/signature_requests/<int:request_id>', methods=['PATCH'])
@login_required
def update_signature_request(request_id):
    """编辑草稿；参与方/文件传了就整体替换（任务重建）。"""
    body = _body()
    payload = body.get('request') or body
    participants = body.get('participants')
    documents = body.get('documents')
    try:
        result = service.update_draft(
            _ds(), request_id, payload,
            participants=participants, documents=documents,
            tenant_id=_tid())
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result)


@signature_bp.route('/signature_requests/<int:request_id>', methods=['GET'])
@login_required
def get_signature_request(request_id):
    try:
        detail = service.get_request_detail(_ds(), request_id, tenant_id=_tid())
        detail['allowed_actions'] = signature_ui.allowed_actions(
            _ds(), detail['request'], tenant_id=_tid(),
            is_admin=_user()['is_admin'],
            can_fail=evaluate_code(_user(), 'signature_request:fail'))
        return ok(detail)
    except SignatureError as exc:
        return _fail(exc)


@signature_bp.route('/signature_requests/<int:request_id>/events', methods=['GET'])
@login_required
def list_signature_request_events(request_id):
    """事件时间线（哈希链顺序，payload 已解析）。"""
    try:
        events = service.list_events(_ds(), request_id, tenant_id=_tid())
        return ok({'events': events})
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


@signature_bp.route('/signature_requests/<int:request_id>/fail', methods=['POST'])
@login_required
@require_permission('signature_request:fail')
def fail_signature_request(request_id):
    body = _body()
    try:
        result = service.fail_request(_ds(), request_id, tenant_id=_tid(),
                                      reason=body.get('reason'))
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result)


@signature_bp.route('/signature_requests/<int:request_id>/remind', methods=['POST'])
@login_required
def remind_signature_request(request_id):
    try:
        result = service.remind_request(_ds(), request_id, tenant_id=_tid())
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result)


@signature_bp.route('/signature_requests/<int:request_id>/rebuild', methods=['POST'])
@login_required
def rebuild_signature_request(request_id):
    """管理员重建：以事件流为真源覆盖物化状态（spec §6）。"""
    if not _user()['is_admin']:
        return error_response('仅管理员可重建签署状态', 'SIGNATURE_FORBIDDEN', 403)
    try:
        result = service.rebuild_status(_ds(), request_id, tenant_id=_tid())
    except SignatureError as exc:
        return _fail(exc)
    return ok(result)


# ------------------------------------------------------------------ evidence

@signature_bp.route('/signature_requests/<int:request_id>/evidence', methods=['POST'])
@login_required
def create_signature_evidence(request_id):
    """同步生成证据包；失败落 failed 行并返回 500（可重试）。"""
    try:
        result = evidence.create_bundle(
            _ds(), request_id, tenant_id=_tid(),
            requested_by=_user_name())
    except (SignatureError, AttachmentError) as exc:
        return _fail(exc)
    if result.get('status') != 'ready':
        return error_response('证据包生成失败',
                              'SIGNATURE_EVIDENCE_FAILED', 500)
    return ok(result), 201


@signature_bp.route('/signature_evidence/<int:bundle_id>/download', methods=['GET'])
@login_required
def download_signature_evidence(bundle_id):
    """下载证据包：复用附件下载鉴权（挂接 BO 读权限）。"""
    try:
        bundle = evidence.get_bundle(_ds(), bundle_id, tenant_id=_tid())
        if bundle.get('status') != 'ready' or not bundle.get('attachment_id'):
            raise SignatureError('SIGNATURE_CONFLICT',
                                 '证据包不可下载: %s' % bundle.get('status'), 409)
        request_row = service._request_or_404(
            _ds(), bundle['request_id'], _tid())
        meta, path = attachment_service.open_content(
            bundle['attachment_id'],
            target_type=request_row['business_object_type'],
            target_id=request_row['business_object_id'],
            user=_user())
    except (SignatureError, AttachmentError) as exc:
        return _fail(exc)

    file_name = 'evidence-%s.zip' % (request_row.get('request_no')
                                     or request_row['id'])
    if meta['size_bytes'] <= 2 * 1024 * 1024:
        data = b''.join(get_storage().iter_chunks(meta['storage_key']))
        resp = Response(data, mimetype=meta['mime_type'])
    else:
        resp = send_file(path, mimetype=meta['mime_type'], as_attachment=True,
                         download_name=file_name, conditional=True)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Cache-Control'] = 'private, max-age=0'
    resp.headers['Content-Disposition'] = _disposition(file_name)
    return resp


def _disposition(file_name: str, disposition: str = 'attachment') -> str:
    fallback = (file_name or 'download').encode('ascii', 'ignore').decode()
    fallback = fallback.replace('"', '').replace('\\', '') or 'download'
    encoded = quote(file_name or 'download', safe='')
    return '%s; filename="%s"; filename*=UTF-8\'\'%s' % (
        disposition, fallback, encoded)


def _serve_document(document, request_row, *, user=None, inline=False,
                    variant=None):
    """输出签署文件字节：登录态走附件读权限；签署页由 token 授权（user=None）。

    ``variant``：``source`` 强制原始件，``signed`` 强制已签件（无回流则 404），
    缺省沿用「已签优先、回退原始」。
    """
    if variant == 'signed':
        attachment_id = document.get('signed_attachment_id')
    elif variant == 'source':
        attachment_id = document.get('source_attachment_id')
    else:
        attachment_id = (document.get('signed_attachment_id')
                         or document.get('source_attachment_id'))
    if not attachment_id:
        return error_response('签署文件不可用', 'SIGNATURE_FILE_MISSING', 404)

    file_name = document.get('file_name') or ('document-%s' % document['id'])
    if user is not None:
        meta, path = attachment_service.open_content(
            attachment_id,
            target_type=request_row['business_object_type'],
            target_id=request_row['business_object_id'],
            user=user)
    else:
        meta = attachment_service._get_attachment(int(attachment_id))
        if not meta or meta.get('status') == 'deleted':
            return error_response('签署文件不可用', 'SIGNATURE_FILE_MISSING', 404)
        try:
            path = get_storage().local_path(meta['storage_key'])
        except Exception:  # noqa: BLE001 - 存储异常统一按文件缺失返回
            path = None
        if path is None:
            return error_response('签署文件已缺失', 'SIGNATURE_FILE_MISSING', 410)

    if meta['size_bytes'] <= 2 * 1024 * 1024:
        data = b''.join(get_storage().iter_chunks(meta['storage_key']))
        resp = Response(data, mimetype=meta['mime_type'])
    else:
        resp = send_file(path, mimetype=meta['mime_type'],
                         as_attachment=not inline,
                         download_name=file_name, conditional=True)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Cache-Control'] = 'private, max-age=0'
    resp.headers['Content-Disposition'] = _disposition(
        file_name, 'inline' if inline else 'attachment')
    return resp


@signature_bp.route('/signature_documents/<int:document_id>/content', methods=['GET'])
@login_required
def download_signature_document(document_id):
    """签署文件预览/下载（登录态，沿用挂接业务对象的读权限）。"""
    variant = (request.args.get('variant') or '').strip().lower() or None
    if variant not in (None, 'signed', 'source'):
        return error_response('variant 仅支持 signed / source',
                              'SIGNATURE_INVALID', 400)
    try:
        document, request_row = service.get_document(
            _ds(), document_id, tenant_id=_tid())
        return _serve_document(document, request_row, user=_user(),
                               variant=variant)
    except (SignatureError, AttachmentError) as exc:
        return _fail(exc)


# ------------------------------------------------------------------ providers

@signature_bp.route('/signature/scenes', methods=['GET'])
@login_required
def list_signature_scenes():
    """场景下拉：由 profile 档案派生（新增场景只改 YAML，不改前端）。"""
    try:
        profiles = profile_registry.load_all()
    except ProfileError as exc:
        return error_response(str(exc), 'SIGNATURE_PROFILE_INVALID', 500)

    items = []
    for prof in profiles:
        name = prof.scene
        description = ''
        try:
            from meta.core.models import registry
            obj = registry.get(prof.business_object)
            if obj is not None:
                name = getattr(obj, 'name', None) or name
                description = getattr(obj, 'description', None) or ''
        except Exception:  # noqa: BLE001 - 元数据不可用时回退场景编码
            pass
        items.append({
            'code': prof.scene,
            'name': name,
            'description': description,
            'default_auth_level': prof.auth_level,
            'expires_days': prof.expiry_days,
            'participant_roles': sorted({p.role for p in prof.participants}),
            # P1：驱动「详情页挂载 + 创建页预填」的 additive 字段
            'business_object': prof.business_object,
            'require_approved': prof.require_approved,
            'participants': [
                {'role': p.role, 'party_type': p.party_type,
                 'order_no': p.order_no, 'auth_level': p.auth_level}
                for p in prof.participants],
            'documents': [
                {'source': d.source, 'attachment_role': d.attachment_role}
                for d in prof.documents],
        })
    return ok_list(items)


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


# ------------------------------------------------------------------ sign page

@signature_bp.route('/signature/sign/<token>', methods=['GET'])
def signature_sign_view(token):
    """外部签署页：token 哈希比对 + 未过期 + 任务未终结（不走登录态）。"""
    try:
        return ok(service.get_sign_task(_ds(), token))
    except SignatureError as exc:
        return _fail(exc)


@signature_bp.route('/signature/sign/<token>/documents/<int:document_id>',
                    methods=['GET'])
def signature_sign_document(token, document_id):
    """签署页文件内联预览：token 即授权（任务未终结 + 文件归属同一请求）。"""
    try:
        task = service._task_by_token(_ds(), token)
        document, request_row = service.get_document(
            _ds(), document_id, tenant_id=task.get('tenant_id'))
        if str(document.get('request_id')) != str(task.get('request_id')):
            return error_response('文件不属于该签署请求',
                                  'SIGNATURE_FORBIDDEN', 403)
        return _serve_document(document, request_row, user=None, inline=True)
    except (SignatureError, AttachmentError) as exc:
        return _fail(exc)


@signature_bp.route('/signature/sign/<token>', methods=['POST'])
def signature_sign_action(token):
    """外部签署动作；IP / UA 随事件留痕（不走登录态）。"""
    body = _body()
    try:
        result = service.submit_sign_action(
            _ds(), token, body.get('action'),
            reason=body.get('reason'),
            ip=_client_ip(),
            user_agent=request.headers.get('User-Agent'))
    except SignatureError as exc:
        return _fail(exc)
    return ok(result)


def _provider_fail(exc):
    if isinstance(exc, SignatureError):
        return _fail(exc)
    return error_response(str(exc), 'SIGNATURE_PROVIDER_ERROR', 400)