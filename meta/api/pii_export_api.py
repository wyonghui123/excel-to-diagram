# -*- coding: utf-8 -*-
"""L3 PII 导出闸门接口（子规格 D-PII-09 / §8）。

路由:
  · ``POST /api/v2/person/pii/export``                      发起 L3 导出申请；
  · ``POST /api/v2/person/pii/export-requests/<id>/decision`` 审批（四眼）；
  · ``GET  /api/v2/person/pii/export/<token>``              一次性下载（水印文件）。

契约:
  · L4 字段一律硬阻断（403 ``PII_EXPORT_L4_FORBIDDEN``），不走审批；
  · L3 导出必须审批通过并签发 24h 一次性下载令牌；
  · 下载文件带水印（user_id/用户名 + 导出时间 + 用途码 + request_id + 有效期）；
  · 每次下载写一条 ``access_audit_logs``（action=export，含行数与 SHA-256）；
  · 成功与拒绝审计都写；成功响应禁止缓存。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from flask import Blueprint, Response, g, request

from meta.api._response_contract import error_response, ok
from meta.core.permission_gate import evaluate_code
from meta.core.pii_access_audit import (
    EXPORT_ACTION,
    PURPOSE_CODES,
    write_audit,
)
from meta.core.pii_export_token import (
    CODE_EXPIRED as TOKEN_EXPIRED,
    CODE_FORBIDDEN as TOKEN_FORBIDDEN,
    CODE_REQUIRED as TOKEN_REQUIRED,
    CODE_USED as TOKEN_USED,
    check_export_token,
    consume_export_token,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.auth_middleware import login_required
from meta.services.pii_export_service import (
    CODE_BACKFILL_IN_PROGRESS,
    CODE_CLOSED,
    CODE_DECISION_INVALID,
    CODE_DECRYPT_FAILED,
    CODE_FIELD_INVALID,
    CODE_FORBIDDEN,
    CODE_FORMAT_INVALID,
    CODE_FOUR_EYES,
    CODE_INVALID,
    CODE_L4_FORBIDDEN,
    CODE_NOT_FOUND,
    CODE_NO_FIELDS,
    CODE_STATE_CONFLICT,
    PERM_EXPORT,
    SUPPORTED_FORMATS,
    build_export_file,
    classify_export_fields,
    create_export_request,
    decide_export_request,
    validate_export_filters,
)

logger = logging.getLogger(__name__)

pii_export_bp = Blueprint('pii_export', __name__,
                          url_prefix='/api/v2/person/pii')

_data_source = None


def init_pii_export_api(data_source=None) -> None:
    """注入应用数据源（app_builder 调用）；未注入时回落到元数据库。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _request_meta() -> Dict[str, str]:
    return {
        'ip_address': request.remote_addr or '',
        'user_agent': request.headers.get('User-Agent', ''),
        'trace_id': str(getattr(g, 'trace_id', '') or ''),
        'request_id': request.headers.get('X-Request-ID', ''),
    }


def _current_identity():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        user = {}
    user_id = user.get('user_id')
    user_name = str(user.get('name') or user.get('username') or '')
    return user, user_id, user_name


def _normalize_columns(raw: Any) -> List[str]:
    if raw in (None, ''):
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    columns: List[str] = []
    for item in raw:
        text = str(item or '').strip()
        if text and text not in columns:
            columns.append(text)
    return columns


def _audit_deny(ds, tenant_id: int, user_id: Any, user_name: str,
                object_type: str, field_name: str, purpose_code: str,
                reason: str, code: str, meta: Dict[str, str],
                approval_instance_id: Optional[int] = None):
    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=object_type, object_id=None, field_name=field_name,
        purpose_code=purpose_code, reason=reason, result='denied',
        deny_reason=code, approval_instance_id=approval_instance_id,
        action=EXPORT_ACTION, **meta)


@pii_export_bp.route('/export', methods=['POST'])
@login_required
def create_pii_export_request():
    """发起 L3 PII 导出申请（L4 硬阻断）。"""
    payload = request.get_json(silent=True) or {}
    object_type = str(payload.get('object_type') or '').strip()
    columns = _normalize_columns(payload.get('columns'))
    filters = payload.get('filters') or {}
    fmt = str(payload.get('format') or 'csv').strip().lower()
    purpose_code = str(payload.get('purpose_code') or '').strip()
    reason = str(payload.get('reason') or '').strip()

    user, user_id, user_name = _current_identity()
    tenant_id = current_tenant_id()
    ds = _get_data_source()
    meta = _request_meta()
    field_name = ','.join(columns)

    if not object_type:
        return error_response('object_type 不能为空',
                              error_code=CODE_INVALID, status=400)
    if not isinstance(filters, dict):
        return error_response('filters 必须是对象',
                              error_code=CODE_FIELD_INVALID, status=400)
    if fmt not in SUPPORTED_FORMATS:
        return error_response('导出格式仅支持 csv 或 xlsx',
                              error_code=CODE_FORMAT_INVALID, status=400)
    if purpose_code not in PURPOSE_CODES:
        return error_response('用途码非法或缺失',
                              error_code='PII_PURPOSE_INVALID', status=400)
    if not reason:
        return error_response('导出申请必须填写原因',
                              error_code='PII_REASON_REQUIRED', status=400)

    classified = classify_export_fields(object_type, columns)
    if not classified['ok']:
        code = classified['code'] or CODE_INVALID
        _audit_deny(ds, tenant_id, user_id, user_name, object_type,
                    field_name, purpose_code, reason, code, meta)
        return error_response('导出对象或字段不受支持',
                              error_code=code, status=400)

    if classified['level'] == 'L4':
        _audit_deny(ds, tenant_id, user_id, user_name, object_type,
                    field_name, purpose_code, reason,
                    CODE_L4_FORBIDDEN, meta)
        return error_response('L4 高敏字段禁止导出',
                              error_code=CODE_L4_FORBIDDEN, status=403)
    if classified['level'] != 'L3':
        _audit_deny(ds, tenant_id, user_id, user_name, object_type,
                    field_name, purpose_code, reason, CODE_NO_FIELDS, meta)
        return error_response('所选字段不包含 L3 敏感字段',
                              error_code=CODE_NO_FIELDS, status=400)

    if not validate_export_filters(object_type, filters):
        _audit_deny(ds, tenant_id, user_id, user_name, object_type,
                    field_name, purpose_code, reason,
                    CODE_FIELD_INVALID, meta)
        return error_response('过滤条件包含未声明字段或非标量值',
                              error_code=CODE_FIELD_INVALID, status=400)

    if not evaluate_code(user, PERM_EXPORT):
        _audit_deny(ds, tenant_id, user_id, user_name, object_type,
                    field_name, purpose_code, reason, CODE_FORBIDDEN, meta)
        return error_response('您没有 L3 敏感数据导出权限',
                              error_code=CODE_FORBIDDEN, status=403)

    result = create_export_request(
        ds, user_id=user_id, user_name=user_name, object_type=object_type,
        columns=columns, filters=filters, fmt=fmt,
        purpose_code=purpose_code, reason=reason,
        level=classified['level'])
    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=object_type, object_id=None, field_name=field_name,
        purpose_code=purpose_code, reason=reason, result='denied',
        deny_reason='requested', approval_instance_id=None,
        action=EXPORT_ACTION, **meta)
    return ok({
        'task_id': result['task_id'],
        'status': result['status'],
        'created': result['created'],
        'level': classified['level'],
    })


_DECISION_MESSAGES = {
    CODE_NOT_FOUND: '导出申请不存在',
    CODE_INVALID: '导出申请类型不正确',
    CODE_CLOSED: '导出申请已结束，无法重复审批',
    CODE_FOUR_EYES: '申请人不得审批自己的申请（四眼原则）',
    CODE_FORBIDDEN: '您没有 L3 导出审批权限',
    CODE_DECISION_INVALID: '审批结论必须是 approve 或 reject',
    CODE_STATE_CONFLICT: '审批状态冲突，请刷新后重试',
}

_DECISION_STATUS = {
    CODE_NOT_FOUND: 404,
    CODE_FORBIDDEN: 403,
    CODE_FOUR_EYES: 403,
    CODE_CLOSED: 409,
    CODE_STATE_CONFLICT: 409,
    CODE_DECISION_INVALID: 400,
    CODE_INVALID: 400,
}


@pii_export_bp.route('/export-requests/<task_id>/decision', methods=['POST'])
@login_required
def decide_pii_export_request(task_id: str):
    """审批 L3 导出申请；通过后返回 24h 一次性 ``download_token``。"""
    payload = request.get_json(silent=True) or {}
    decision = str(payload.get('decision') or '').strip().lower()
    comment = str(payload.get('comment') or '').strip()

    user, user_id, user_name = _current_identity()
    tenant_id = current_tenant_id()
    ds = _get_data_source()
    meta = _request_meta()

    result = decide_export_request(
        ds, task_id, decision=decision, comment=comment,
        approver_id=user_id, approver_user=user, tenant_id=tenant_id)
    if not result['ok']:
        code = result['code']
        inputs = result.get('inputs') or {}
        _audit_deny(
            ds, tenant_id, user_id, user_name,
            str(inputs.get('object_type') or ''),
            ','.join(str(col) for col in (inputs.get('columns') or [])),
            str(inputs.get('purpose_code') or ''),
            str(inputs.get('reason') or ''), code, meta,
            approval_instance_id=task_id)
        return error_response(
            _DECISION_MESSAGES.get(code, '审批失败'),
            error_code=code, status=_DECISION_STATUS.get(code, 400))

    inputs = result['inputs']
    approved = decision == 'approve'
    field_name = ','.join(str(col) for col in (inputs.get('columns') or []))
    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=str(inputs.get('object_type') or ''), object_id=None,
        field_name=field_name,
        purpose_code=str(inputs.get('purpose_code') or ''),
        reason=str(inputs.get('reason') or ''),
        result='success' if approved else 'denied',
        deny_reason='approved' if approved else 'rejected',
        approval_instance_id=task_id, action=EXPORT_ACTION, **meta)

    body = {
        'task_id': str(task_id),
        'status': 'done' if approved else 'failed',
        'decision': 'approve' if approved else 'reject',
    }
    token = result.get('token')
    if token:
        body['download_token'] = token['token']
        body['expires_in'] = token['expires_in']
        body['expires_at'] = token['expires_at']
    response = ok(body)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Pragma'] = 'no-cache'
    return response


_TOKEN_MESSAGES = {
    TOKEN_REQUIRED: '下载令牌无效或不存在',
    TOKEN_FORBIDDEN: '下载令牌与当前用户或租户不匹配',
    TOKEN_EXPIRED: '下载令牌已过期，请重新申请导出',
    TOKEN_USED: '下载令牌已被使用（一次性）',
}

_TOKEN_STATUS = {
    TOKEN_REQUIRED: 403,
    TOKEN_FORBIDDEN: 403,
    TOKEN_EXPIRED: 410,
    TOKEN_USED: 409,
}

_BUILD_STATUS = {
    CODE_L4_FORBIDDEN: 403,
    CODE_DECRYPT_FAILED: 500,
    CODE_BACKFILL_IN_PROGRESS: 409,
}


def _download_response(file: Dict[str, Any]) -> Response:
    filename = str(file.get('filename') or 'pii_export.csv')
    fmt = 'xlsx' if filename.endswith('.xlsx') else 'csv'
    mimetype = ('application/vnd.openxmlformats-officedocument'
                '.spreadsheetml.sheet' if fmt == 'xlsx' else 'text/csv')
    response = Response(file['content'], mimetype=mimetype)
    response.headers['Content-Disposition'] = (
        'attachment; filename="%s"' % filename)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Pragma'] = 'no-cache'
    return response


@pii_export_bp.route('/export/<token>', methods=['GET'])
@login_required
def download_pii_export(token: str):
    """下载已审批的 L3 导出文件（一次性）。"""
    user, user_id, user_name = _current_identity()
    tenant_id = current_tenant_id()
    ds = _get_data_source()
    meta = _request_meta()

    checked = check_export_token(
        ds, token, tenant_id=tenant_id, user_id=user_id)
    if not checked['ok']:
        code = checked['code']
        row = checked.get('row') or {}
        _audit_deny(
            ds, tenant_id, user_id, user_name,
            str(row.get('object_type') or ''),
            '', str(row.get('purpose_code') or ''), '', code, meta,
            approval_instance_id=row.get('approval_instance_id'))
        return error_response(
            _TOKEN_MESSAGES.get(code, '下载令牌无效'),
            error_code=code, status=_TOKEN_STATUS.get(code, 403))

    row = checked['row']
    try:
        file = build_export_file(ds, row, token, tenant_id=tenant_id)
    except ValueError as exc:
        code = str(exc) or CODE_INVALID
        _audit_deny(
            ds, tenant_id, user_id, user_name,
            str(row.get('object_type') or ''),
            '', str(row.get('purpose_code') or ''), '', code, meta,
            approval_instance_id=row.get('approval_instance_id'))
        return error_response(
            '导出文件生成失败', error_code=code,
            status=_BUILD_STATUS.get(code, 400))

    consumed = consume_export_token(
        ds, token, tenant_id=tenant_id, user_id=user_id)
    if not consumed['ok']:
        code = consumed['code']
        _audit_deny(
            ds, tenant_id, user_id, user_name,
            str(row.get('object_type') or ''),
            '', str(row.get('purpose_code') or ''), '', code, meta,
            approval_instance_id=row.get('approval_instance_id'))
        return error_response(
            _TOKEN_MESSAGES.get(code, '下载令牌无效'),
            error_code=code, status=_TOKEN_STATUS.get(code, 409))

    payload = {}
    try:
        import json as _json
        payload = _json.loads(str(row.get('payload') or '{}'))
    except (TypeError, ValueError):
        payload = {}
    # 导出的 request_id 以一次性下载令牌为准（覆盖请求头里的追踪号）
    meta['request_id'] = token
    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=str(row.get('object_type') or ''), object_id=None,
        field_name=str(file.get('field_names') or ''),
        purpose_code=str(row.get('purpose_code') or ''),
        reason='rows=%d;sha256=%s;reason=%s' % (
            int(file.get('row_count') or 0), file.get('sha256') or '',
            str(payload.get('reason') or '')),
        result='success', deny_reason='exported',
        approval_instance_id=row.get('approval_instance_id'),
        action=EXPORT_ACTION, **meta)
    return _download_response(file)