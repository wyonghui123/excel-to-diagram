# -*- coding: utf-8 -*-
"""公开核验 API（通用 API 层）：``GET /api/v1/public/documents/verify/<code>``。

- 无需登录；响应零 PII（只透传 ``document_verification_service`` 白名单字段）；
- 限流复用 ``rate_limiter``（独立键 ``docverify``，连续未命中 → 429 + Retry-After）；
- 每次尝试写一条 ``access_audit_logs``（仅核验码哈希，不落明文）；
- 未装配注册表 → 503；不 import 任何 ``self_service_*`` / HCM 模块（P1-K17）。
"""

import logging

from flask import Blueprint, jsonify, request

from meta.core.pii_access_audit import token_hash
from meta.services import document_verification_service as verification
from meta.services.rate_limiter import LOGIN_LOCKOUT_DURATION_MINUTES, rate_limiter

logger = logging.getLogger(__name__)

public_verify_bp = Blueprint('public_verify', __name__)

#: 限流键（与登录失败计数隔离）
RATE_LIMIT_KEY = 'docverify'

_data_source = None


def init_public_verify_api(data_source=None) -> None:
    """注入应用数据源（装配期调用）；未注入时回落到元数据库。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _client_ip() -> str:
    forwarded = request.headers.get('X-Forwarded-For', '')
    return (forwarded.split(',')[0].strip() or request.remote_addr or 'unknown')


def _json(payload, status: int = 200, headers=None):
    response = jsonify(payload)
    response.status_code = status
    for key, value in (headers or {}).items():
        response.headers[key] = value
    return response


def _write_audit(data_source, ip: str, code: str, result: str) -> None:
    """写公开核验访问审计；审计失败只记日志，不影响核验结果。"""
    try:
        from meta.core.pii_access_audit import write_audit

        write_audit(
            data_source,
            tenant_id=0,  # 公开端点无租户上下文
            user_id=None,
            user_name='anonymous',
            object_type='issued_document',
            object_id=0,
            field_name='verify_code',
            purpose_code='public_verify',
            reason='sha256:' + token_hash(code)[:16],  # 仅码哈希，不落明文
            result=result,
            ip_address=ip,
            user_agent=request.headers.get('User-Agent', ''),
        )
    except Exception as exc:  # noqa: BLE001 - 审计不阻断核验
        logger.warning('[public_verify] 审计写入失败: %s', exc)


@public_verify_bp.route('/api/v1/public/documents/verify/<code>', methods=['GET'])
def verify_document(code: str):
    data_source = _get_data_source()
    ip = _client_ip()

    locked, message = rate_limiter.check_rate_limit(ip, RATE_LIMIT_KEY)
    if locked:
        retry_after = max(1, int(LOGIN_LOCKOUT_DURATION_MINUTES)) * 60
        return _json({'result': verification.RESULT_INVALID, 'message': message},
                     429, {'Retry-After': str(retry_after)})

    try:
        result = verification.verify(data_source, code)
    except verification.VerificationUnavailable:
        return _json({'error': '核验服务未装配', 'code': 'VERIFY_UNAVAILABLE'}, 503)

    if result['result'] in (verification.RESULT_INVALID,
                            verification.RESULT_NOT_FOUND):
        rate_limiter.record_failed_attempt(ip, RATE_LIMIT_KEY)
    else:
        rate_limiter.record_successful_attempt(ip, RATE_LIMIT_KEY)

    _write_audit(data_source, ip, code, result['result'])
    status = 404 if result['result'] == verification.RESULT_NOT_FOUND else 200
    return _json(result, status)