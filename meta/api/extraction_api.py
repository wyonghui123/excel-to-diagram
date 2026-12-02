# -*- coding: utf-8 -*-
"""[文档抽取] API：10 个端点（plan §5.2）

路由：
    POST   /api/v1/attachments/<id>/extractions
    GET    /api/v1/attachments/<id>/extractions
    GET    /api/v1/extractions/metrics
    GET    /api/v1/extractions/<id>
    GET    /api/v1/extractions/<id>/fields
    PATCH  /api/v1/extractions/<id>/fields/<field_id>
    POST   /api/v1/extractions/<id>/cancel
    POST   /api/v1/extractions/<id>/verification
    POST   /api/v1/extractions/verification/import
    POST   /api/v1/extractions/<id>/draft
"""

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok, ok_list
from meta.services import attachment_service
from meta.services.attachment_service import AttachmentError
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.document_extraction import api_service
from meta.services.document_extraction.api_service import ExtractionApiError
from meta.services.document_extraction import metrics
from meta.services.document_extraction.queue import QueueError

extraction_bp = Blueprint('extractions', __name__, url_prefix='/api/v1')


# --------------------------------------------------------------------- helpers

def _user():
    info = get_current_user() or {}
    return {
        'user_id': info.get('user_id') or info.get('id'),
        'user_name': (info.get('username') or info.get('user_name')
                      or info.get('display_name')),
        'is_admin': bool(info.get('is_admin')) or _is_admin(info),
    }


def _is_admin(info):
    try:
        from meta.services.auth_middleware import is_admin
        return is_admin(info)
    except Exception:
        return False


def _fail(exc):
    return error_response(exc.message, exc.code, exc.status)


def _body():
    data = request.get_json(silent=True)
    return data if data is not None else {}


def _flag(value) -> bool:
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


# --------------------------------------------------------------------- routes

@extraction_bp.route('/attachments/<int:attachment_id>/extractions',
                     methods=['POST'])
@login_required
def enqueue_extraction(attachment_id):
    try:
        result = api_service.enqueue_for_attachment(
            attachment_id, user=_user(), force=_flag(_body().get('force')))
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok(result), (202 if result.get('created') else 200)


@extraction_bp.route('/attachments/<int:attachment_id>/extractions',
                     methods=['GET'])
@login_required
def list_extractions(attachment_id):
    try:
        items = api_service.list_for_attachment(attachment_id, user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok_list(items)


@extraction_bp.route('/extractions/metrics', methods=['GET'])
@login_required
def extraction_metrics():
    data = metrics.summary(
        attachment_service._ds(),
        tenant_id=None,
        date_from=request.args.get('date_from'),
        date_to=request.args.get('date_to'))
    return ok(data)


@extraction_bp.route('/extractions/<int:extraction_id>', methods=['GET'])
@login_required
def get_extraction(extraction_id):
    try:
        data = api_service.detail(extraction_id, user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok(data)


@extraction_bp.route('/extractions/<int:extraction_id>/fields',
                     methods=['GET'])
@login_required
def list_extraction_fields(extraction_id):
    try:
        items = api_service.list_fields(extraction_id, user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok_list(items)


@extraction_bp.route('/extractions/<int:extraction_id>/fields/<int:field_id>',
                     methods=['PATCH'])
@login_required
def patch_extraction_field(extraction_id, field_id):
    try:
        data = api_service.patch_field(
            extraction_id, field_id, _body(), user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok(data)


@extraction_bp.route('/extractions/<int:extraction_id>/cancel',
                     methods=['POST'])
@login_required
def cancel_extraction(extraction_id):
    try:
        data = api_service.cancel(extraction_id, user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok(data)


@extraction_bp.route('/extractions/<int:extraction_id>/verification',
                     methods=['POST'])
@login_required
def verify_extraction(extraction_id):
    try:
        data = api_service.record_verification(
            extraction_id, _body(), user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok(data)


@extraction_bp.route('/extractions/verification/import',
                     methods=['POST'])
@login_required
def import_verification():
    try:
        data = api_service.import_verification(_body(), user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    return ok(data)


@extraction_bp.route('/extractions/<int:extraction_id>/draft',
                     methods=['POST'])
@login_required
def create_draft(extraction_id):
    try:
        data = api_service.create_draft(extraction_id, user=_user())
    except (ExtractionApiError, QueueError, AttachmentError) as exc:
        return _fail(exc)
    # 幂等：已有草稿返回 200，新建返回 201
    return ok(data), (201 if data.get('created') else 200)