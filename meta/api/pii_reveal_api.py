# -*- coding: utf-8 -*-
"""PII 单次揭示接口（子规格 D-PII-05 / §5.2）。

路由: ``POST /api/v2/person/pii/reveal``

契约:
  · 权限码按对象取 ``<bo>:decrypt``（单段式，v249 口径）；
  · 必须携带 ``purpose_code`` 与 ``reason``（``system_job`` 允许空原因）；
  · L4 对象在 P0 一律返回 ``PII_GRANT_REQUIRED``（授权签发在 P1）；
  · 成功与拒绝都写 ``access_audit_logs``；成功响应禁止缓存；
  · 明文只出现在本接口响应体，禁止批量揭示与在列表/导出中复用。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.core import pii_crypto
from meta.core.permission_gate import evaluate_code
from meta.core.pii_access_audit import (
    PURPOSE_CODES,
    RATE_LIMIT_PER_HOUR,
    is_l4_object,
    recent_reveal_count,
    resolve_target,
    write_audit,
)
from meta.core.pii_reveal_grant import consume_grant
from meta.services.pii_backfill_service import (
    CODE_BACKFILL_IN_PROGRESS,
    is_backfill_running,
)
from meta.services.pii_reveal_request_service import (
    CODE_CLOSED,
    CODE_DECISION_INVALID,
    CODE_FORBIDDEN,
    CODE_FOUR_EYES,
    CODE_INVALID,
    CODE_NOT_FOUND,
    CODE_STATE_CONFLICT,
    PERM_REQUEST,
    create_reveal_request,
    decide_reveal_request,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.auth_middleware import login_required

logger = logging.getLogger(__name__)

pii_reveal_bp = Blueprint('pii_reveal', __name__,
                          url_prefix='/api/v2/person/pii')

_data_source = None


def init_pii_reveal_api(data_source=None) -> None:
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


def _coerce_record_id(raw: Any) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _is_sensitive(row: Dict[str, Any]) -> bool:
    """判断文书是否标记为敏感（is_sensitive 兼容 1/true/yes）。"""
    value = row.get('is_sensitive')
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 't')


@pii_reveal_bp.route('/reveal', methods=['POST'])
@login_required
def reveal_pii_field():
    payload = request.get_json(silent=True) or {}
    object_type = str(payload.get('object_type') or '').strip()
    field = str(payload.get('field') or '').strip()
    purpose_code = str(payload.get('purpose_code') or '').strip()
    reason = str(payload.get('reason') or '').strip()
    record_id = _coerce_record_id(payload.get('record_id'))

    if record_id is None:
        return error_response('record_id 必须是正整数',
                              error_code='PII_FIELD_INVALID', status=400)
    target = resolve_target(object_type, field)
    if target is None:
        return error_response('不支持揭示的对象或字段',
                              error_code='PII_FIELD_INVALID', status=400)
    if purpose_code not in PURPOSE_CODES:
        return error_response('用途码非法或缺失',
                              error_code='PII_PURPOSE_INVALID', status=400)
    if purpose_code != 'system_job' and not reason:
        return error_response('揭示敏感字段必须填写原因',
                              error_code='PII_REASON_REQUIRED', status=400)

    user = getattr(g, 'current_user', None) or {}
    user_id = user.get('user_id')
    user_name = (str(user.get('name') or user.get('username') or '')
                 if isinstance(user, dict) else '')
    tenant_id = current_tenant_id()
    ds = _get_data_source()
    meta = _request_meta()

    def _deny(code: str, status: int, message: str):
        write_audit(
            ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
            object_type=object_type, object_id=record_id, field_name=field,
            purpose_code=purpose_code, reason=reason, result='denied',
            deny_reason=code, **meta)
        return error_response(message, error_code=code, status=status)

    if is_backfill_running(ds, target['table']):
        return _deny(CODE_BACKFILL_IN_PROGRESS, 409,
                     '该表正在加密回填，请稍后再试')

    if recent_reveal_count(ds, tenant_id, user_id) >= RATE_LIMIT_PER_HOUR:
        return error_response('揭示请求过于频繁，请稍后再试',
                              error_code='PII_RATE_LIMITED', status=429)

    if is_l4_object(object_type):
        # L4：先校验字段权限与授权令牌，再读取记录并消费授权
        if not evaluate_code(user, target['permission']):
            return _deny('PII_FORBIDDEN', 403, '您没有该字段的访问权限')

        grant_token = str(payload.get('grant_token') or '').strip()
        if not grant_token:
            return _deny('PII_GRANT_REQUIRED', 403,
                         '该字段属于 L4 高敏数据，需双人授权后单次揭示')

        row = ds.find_by_id(target['table'], record_id)
        if (not row
                or (row.get('tenant_id') is not None
                    and int(row['tenant_id']) != tenant_id)):
            return _deny('not_found', 404, '记录不存在')
        if (object_type == 'person_document'
                and not _is_sensitive(row)):
            return _deny('PII_NOT_SENSITIVE', 403,
                         '该文书未被标记为敏感，无需授权揭示')

        consumed = consume_grant(
            ds, grant_token, tenant_id=tenant_id, user_id=user_id,
            object_type=object_type, object_id=record_id, field_name=field)
        if not consumed['ok']:
            messages = {
                'PII_GRANT_REQUIRED': '授权无效或不存在',
                'PII_GRANT_FORBIDDEN': '授权与当前用户或对象不匹配',
                'PII_GRANT_EXPIRED': '授权已过期，请重新申请',
                'PII_GRANT_USED': '授权已被使用，请重新申请',
            }
            code = consumed['code']
            return _deny(code, 403, messages.get(code, '授权无效'))
    else:
        if not evaluate_code(user, target['permission']):
            return _deny('PII_FORBIDDEN', 403, '您没有该字段的解密权限')

        row = ds.find_by_id(target['table'], record_id)
        if (not row
                or (row.get('tenant_id') is not None
                    and int(row['tenant_id']) != tenant_id)):
            return _deny('not_found', 404, '记录不存在')

    if target['encrypted']:
        try:
            plaintext = pii_crypto.decrypt_field(
                row.get(target['column']), tenant_id=tenant_id,
                table=target['table'], column=target['column'],
                level=target['level'])
        except (pii_crypto.PiiDecryptError, pii_crypto.PiiConfigError):
            logger.warning('[PII] 揭示解密失败 object=%s id=%s field=%s',
                           object_type, record_id, field)
            return _deny('PII_DECRYPT_FAILED', 500, '解密失败，已阻断本次读取')
    else:
        plaintext = row.get(target['column'])
        if plaintext is None:
            plaintext = ''

    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=object_type, object_id=record_id, field_name=field,
        purpose_code=purpose_code, reason=reason, result='success', **meta)
    response = ok({'value': plaintext, 'expires_in': 0})
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Pragma'] = 'no-cache'
    return response


_DECISION_MESSAGES = {
    CODE_NOT_FOUND: '揭示申请不存在',
    CODE_INVALID: '揭示申请类型不正确',
    CODE_CLOSED: '揭示申请已结束，无法重复审批',
    CODE_FOUR_EYES: '申请人不得审批自己的申请（四眼原则）',
    CODE_FORBIDDEN: '您没有 L4 揭示审批权限',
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


@pii_reveal_bp.route('/reveal-requests', methods=['POST'])
@login_required
def create_pii_reveal_request():
    """发起 L4 揭示申请（双人授权第一步）。"""
    payload = request.get_json(silent=True) or {}
    object_type = str(payload.get('object_type') or '').strip()
    field = str(payload.get('field') or '').strip()
    purpose_code = str(payload.get('purpose_code') or '').strip()
    reason = str(payload.get('reason') or '').strip()
    record_id = _coerce_record_id(payload.get('record_id'))

    if record_id is None:
        return error_response('record_id 必须是正整数',
                              error_code='PII_FIELD_INVALID', status=400)
    if not is_l4_object(object_type):
        return error_response('仅 L4 高敏字段需要双人授权申请',
                              error_code='PII_NOT_L4', status=400)
    target = resolve_target(object_type, field)
    if target is None:
        return error_response('不支持揭示的对象或字段',
                              error_code='PII_FIELD_INVALID', status=400)
    if purpose_code not in PURPOSE_CODES:
        return error_response('用途码非法或缺失',
                              error_code='PII_PURPOSE_INVALID', status=400)
    if not reason:
        return error_response('揭示申请必须填写原因',
                              error_code='PII_REASON_REQUIRED', status=400)

    user = getattr(g, 'current_user', None) or {}
    user_id = user.get('user_id')
    user_name = (str(user.get('name') or user.get('username') or '')
                 if isinstance(user, dict) else '')
    tenant_id = current_tenant_id()
    ds = _get_data_source()

    if not evaluate_code(user, PERM_REQUEST):
        return error_response('您没有发起 L4 揭示申请的权限',
                              error_code='PII_FORBIDDEN', status=403)

    row = ds.find_by_id(target['table'], record_id)
    if (not row
            or (row.get('tenant_id') is not None
                and int(row['tenant_id']) != tenant_id)):
        return error_response('记录不存在', error_code='not_found', status=404)
    if object_type == 'person_document' and not _is_sensitive(row):
        return error_response('该文书未被标记为敏感，无需授权揭示',
                              error_code='PII_NOT_SENSITIVE', status=403)

    result = create_reveal_request(
        ds, user_id=user_id, user_name=user_name,
        object_type=object_type, record_id=record_id, field=field,
        purpose_code=purpose_code, reason=reason)
    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=object_type, object_id=record_id, field_name=field,
        purpose_code=purpose_code, reason=reason, result='denied',
        deny_reason='requested', approval_instance_id=None,
        **_request_meta())
    return ok({
        'task_id': result['task_id'],
        'status': result['status'],
        'created': result['created'],
    })


@pii_reveal_bp.route('/reveal-requests/<task_id>/decision', methods=['POST'])
@login_required
def decide_pii_reveal_request(task_id: str):
    """审批 L4 揭示申请；通过后返回一次性 ``grant_token``。"""
    payload = request.get_json(silent=True) or {}
    decision = str(payload.get('decision') or '').strip().lower()
    comment = str(payload.get('comment') or '').strip()

    user = getattr(g, 'current_user', None) or {}
    user_id = user.get('user_id') if isinstance(user, dict) else None
    user_name = (str(user.get('name') or user.get('username') or '')
                 if isinstance(user, dict) else '')
    tenant_id = current_tenant_id()
    ds = _get_data_source()
    meta = _request_meta()

    result = decide_reveal_request(
        ds, task_id, decision=decision, comment=comment,
        approver_id=user_id, approver_user=user if isinstance(user, dict) else {},
        tenant_id=tenant_id)
    if not result['ok']:
        code = result['code']
        inputs = result.get('inputs') or {}
        if inputs:
            write_audit(
                ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
                object_type=str(inputs.get('object_type') or ''),
                object_id=inputs.get('record_id'),
                field_name=str(inputs.get('field') or ''),
                purpose_code=str(inputs.get('purpose_code') or ''),
                reason=str(inputs.get('reason') or ''),
                result='denied', deny_reason=code, **meta)
        return error_response(
            _DECISION_MESSAGES.get(code, '审批失败'),
            error_code=code, status=_DECISION_STATUS.get(code, 400))

    inputs = result['inputs']
    approved = decision == 'approve'
    write_audit(
        ds, tenant_id=tenant_id, user_id=user_id, user_name=user_name,
        object_type=str(inputs.get('object_type') or ''),
        object_id=inputs.get('record_id'),
        field_name=str(inputs.get('field') or ''),
        purpose_code=str(inputs.get('purpose_code') or ''),
        reason=str(inputs.get('reason') or ''),
        result='success' if approved else 'denied',
        deny_reason='approved' if approved else 'rejected', **meta)

    body = {
        'task_id': str(task_id),
        'status': 'done' if approved else 'failed',
        'decision': 'approve' if approved else 'reject',
    }
    grant = result.get('grant')
    if grant:
        body['grant_token'] = grant['token']
        body['expires_in'] = grant['expires_in']
    response = ok(body)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Pragma'] = 'no-cache'
    return response