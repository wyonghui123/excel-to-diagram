# -*- coding: utf-8 -*-
"""e签宝适配器（P0 桩实现）。

边界说明（务必保持诚实）：
- 本文件**不发起任何真实网络请求**；``create_request`` 只返回确定性桩 ID，
  用于打通编排、事件落库与幂等测试。
- ``verify_callback`` 已完成 HMAC-SHA256 验签与中立事件解析，可直接用于
  回调幂等测试；密钥来自环境变量 ``ESIGN_CN_CALLBACK_SECRET``。
- P1 接入真实 OpenAPI 时，仅替换本文件的网络实现，平台其余代码不动。
"""

import hashlib
import hmac
import json
import os
from datetime import datetime
from typing import Iterable, List, Optional, Set

from meta.services.signature import constants as C
from meta.services.signature.providers.base import (
    CallbackEvent,
    CallbackVerificationError,
    NotSupported,
    RateLimit,
    SignatureProviderAdapter,
    _field,
)

_ACTION_EVENT = {
    'SENT': 'task.sent',
    'VIEWED': 'task.viewed',
    'SIGNED': 'task.signed',
    'DECLINED': 'task.declined',
    'EXPIRED': 'task.expired',
}


class EsignCnAdapter(SignatureProviderAdapter):
    NAME = 'esign_cn'

    def capabilities(self) -> Set[str]:
        # e签宝具备存证、催办、嵌签能力；批量签署本阶段不启用
        return {'evidence', 'remind', 'embedded'}

    def rate_limit(self) -> RateLimit:
        return RateLimit(per_hour=3000, burst_per_30s=500, retry_after=2)

    # ------------------------------------------------------------ 发起侧

    def create_request(self, ds, request, participants: Iterable, documents: Iterable,
                       *, tenant_id) -> str:
        self._reject_external(request)
        request_no = _field(request, 'request_no') or ''
        if not request_no:
            raise ValueError('create_request 需要 request_no')
        # 桩：确定性 ID，保证同一 request_no 重试得到同一结果
        return ('mock-esign-%s' % request_no)[:128]

    def cancel_request(self, ds, request, *, tenant_id) -> None:
        self._reject_external(request)
        # 桩：真实实现需调用厂商撤销接口

    def remind(self, ds, request, *, tenant_id) -> None:
        self._reject_external(request)

    def query_status(self, ds, request, *, tenant_id) -> List[CallbackEvent]:
        # P0 只依赖回调；兜底轮询在 P1 接入
        return []

    def download_signed(self, ds, request, document, *, tenant_id) -> bytes:
        raise NotSupported('P0 未接入签署件下载')

    def download_evidence(self, ds, request, *, tenant_id) -> Optional[bytes]:
        raise NotSupported('P0 未接入存证下载')

    # ------------------------------------------------------------ 回调侧

    def verify_callback(self, headers, body) -> CallbackEvent:
        raw = body.encode('utf-8') if isinstance(body, str) else body
        if not isinstance(raw, (bytes, bytearray)):
            raise CallbackVerificationError('回调 body 必须是 bytes 或 str')

        secret = os.environ.get('ESIGN_CN_CALLBACK_SECRET')
        if not secret:
            raise CallbackVerificationError('未配置 ESIGN_CN_CALLBACK_SECRET')

        provided = _header(headers, 'x-esign-signature')
        expected = hmac.new(secret.encode('utf-8'), raw, hashlib.sha256).hexdigest()
        if not provided or not hmac.compare_digest(provided, expected):
            raise CallbackVerificationError('回调签名不匹配')

        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise CallbackVerificationError('回调 body 不是合法 JSON')

        action = str(data.get('action') or '').upper()
        event_type = _ACTION_EVENT.get(action) or data.get('eventType')
        if event_type not in C.EVENT_TYPES:
            raise CallbackVerificationError('未知事件类型: %r' % (event_type,))

        provider_event_id = data.get('eventId')
        if not provider_event_id:
            raise CallbackVerificationError('缺少 eventId（幂等键）')

        occurred_at = _parse_time(data.get('occurredAt'))
        return CallbackEvent(
            event_type=event_type,
            provider_event_id=str(provider_event_id)[:128],
            occurred_at=occurred_at,
            payload=data,
            provider_request_id=_maybe_str(data.get('requestId')),
            provider_task_id=_maybe_str(data.get('taskId')),
            decline_reason=_maybe_str(data.get('reason')),
            sign_ip=_maybe_str(data.get('ip')),
            sign_user_agent=_maybe_str(data.get('userAgent')),
        )


def _header(headers, name):
    """大小写不敏感地取 header。"""
    if not headers:
        return None
    getter = getattr(headers, 'get', None)
    if getter is not None:
        value = getter(name)
        if value:
            return value
    lowered = {str(k).lower(): v for k, v in dict(headers).items()}
    return lowered.get(name.lower())


def _maybe_str(value):
    return None if value is None else str(value)


def _parse_time(value) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value)
    if isinstance(value, str) and value:
        text = value.replace('Z', '+00:00')
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            pass
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y/%m/%d %H:%M:%S'):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
    return datetime.utcnow()