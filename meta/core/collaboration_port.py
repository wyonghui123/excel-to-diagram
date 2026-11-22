# -*- coding: utf-8 -*-
"""跨实例投递端口（S4 骨架）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §12.3 两层幂等 / §12.5 送达凭证 / §13 S4

边界:
- 不新建表。业务变更在 ``change_events``，投递与回执在 ``notification_deliveries``，
  跨实例消耗边在 ``doc_flow_edges``；本模块只做「搬运 + 结论回写」。
- 传输级幂等 = ``message_id``（默认取投递行 id，重试复用）；
  业务级幂等 = ``(uid, doc_version, action)`` + ``payload_hash``。
- ``InstanceExchangePort``：Local 与 B2B 共用同一份契约；本期只实现 Local。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Dict, Mapping, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

#: 业务受理结论（与投递状态机 status 分离）
BUSINESS_STATES = ('none', 'accepted', 'disputed', 'rejected', 'in_progress')
BUSINESS_NONE = 'none'
BUSINESS_ACCEPTED = 'accepted'
BUSINESS_DISPUTED = 'disputed'
BUSINESS_REJECTED = 'rejected'
#: 已收到且校验通过、业务待处理（S8：hold 暂存 / 功能确认）
BUSINESS_IN_PROGRESS = 'in_progress'

#: 投递已终态，重复投递直接返回首次结论
CLOSED_STATUSES = frozenset({'delivered', 'skipped'})

TRANSPORT_RECEIVED = 'received'


class CollaborationError(Exception):
    """跨实例投递的基础异常。"""


class UnknownDelivery(CollaborationError):
    """投递记录不存在。"""


class InvalidPayload(CollaborationError):
    """报文不可序列化或来源对象不可解析。"""


class IdempotencyConflict(CollaborationError):
    """同幂等键但报文不同（对应 409）。"""


class VersionConflict(CollaborationError):
    """``doc_version`` 落后于本地现值（对应 409 / If-Match 不符）。"""


def payload_hash(payload: Mapping[str, Any]) -> str:
    """规范化 JSON 的 sha256；不可序列化抛 :class:`InvalidPayload`。"""
    try:
        canonical = json.dumps(
            payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False
        )
    except (TypeError, ValueError) as exc:
        raise InvalidPayload('payload 不可 JSON 序列化: %s' % exc)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class OutboundDocument:
    """一次跨实例投递的报文（全量快照，非增量）。"""

    message_id: str
    uid: str
    object_type: str
    doc_version: int
    action: str
    payload: Mapping[str, Any]
    sender_instance: str = ''


@dataclass(frozen=True)
class SendResult:
    """接收侧结论：传输确认 + 业务受理，两段分离。"""

    transport_ack: str
    business_state: str
    receipt_id: Optional[str] = None
    detail: str = ''


@dataclass(frozen=True)
class InboundContext:
    """接收端上下文（部署事实 + 传输标识），由传输层注入。

    ``tenant_id`` 只来自连接行（单一事实），接收端不得自行猜测租户。
    """

    connection_id: int = 0
    peer_instance_code: str = ''
    tenant_id: int = 0
    message_id: str = ''
    sender_instance: str = ''


@dataclass(frozen=True)
class DeliveryOutcome:
    """``deliver`` 的最终结果（对应投递行回写后的状态）。"""

    status: str
    business_state: str
    message_id: str
    detail: str = ''


@runtime_checkable
class DeliveryStore(Protocol):
    """投递事实的读写与报文构建（DB 实现见 :class:`SQLDeliveryStore`）。"""

    def get_delivery(self, delivery_id: int) -> Optional[Mapping[str, Any]]:
        ...

    def update_delivery(self, delivery_id: int, **fields: Any) -> None:
        ...

    def build_document(self, delivery: Mapping[str, Any]) -> OutboundDocument:
        ...


@runtime_checkable
class ExchangeReceiver(Protocol):
    """接收侧：``receive`` 幂等、按版本判新旧，不在此做业务落库。"""

    def receive(self, document: OutboundDocument,
                context: Optional[InboundContext] = None) -> SendResult:
        ...


class InMemoryReceiver:
    """Local 同进程接收端（契约测试基线）。

    去重顺序与规范一致：``message_id`` → ``(uid, doc_version, action)``
    → 版本单调性（旧版本 accepted 但不采信）。
    """

    def __init__(self) -> None:
        self._by_message: Dict[str, tuple] = {}
        self._by_key: Dict[tuple, tuple] = {}
        self._versions: Dict[str, int] = {}
        self.received: list = []

    def receive(self, document: OutboundDocument,
                context: Optional[InboundContext] = None) -> SendResult:
        digest = payload_hash(document.payload)

        cached = self._by_message.get(document.message_id)
        if cached is not None:
            if cached[0] != digest:
                return SendResult(
                    TRANSPORT_RECEIVED, BUSINESS_DISPUTED, None,
                    '同 message_id 不同报文',
                )
            return cached[1]

        key = (document.uid, document.doc_version, document.action)
        previous = self._by_key.get(key)
        if previous is not None:
            result = SendResult(
                TRANSPORT_RECEIVED, BUSINESS_DISPUTED, None,
                '同幂等键不同报文',
            ) if previous[0] != digest else replace(previous[1])
            self._by_message[document.message_id] = (digest, result)
            return result

        latest = self._versions.get(document.uid)
        if latest is not None and document.doc_version < latest:
            result = SendResult(
                TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, 'local:%s' % document.message_id,
                'stale version: %s < %s' % (document.doc_version, latest),
            )
            self._by_message[document.message_id] = (digest, result)
            return result

        result = SendResult(
            TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, 'local:%s' % document.message_id,
        )
        self._by_key[key] = (digest, result)
        self._by_message[document.message_id] = (digest, result)
        self._versions[document.uid] = max(document.doc_version, latest or 0)
        self.received.append(document)
        return result


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class LocalTransport:
    """本地同进程传输：读投递行 → 构建报文 → 接收端 → 回写投递事实。"""

    def __init__(self, store: DeliveryStore,
                 receiver: Optional[ExchangeReceiver] = None) -> None:
        self._store = store
        self._receiver = receiver or InMemoryReceiver()

    @property
    def receiver(self) -> ExchangeReceiver:
        return self._receiver

    def deliver(self, delivery_id: int) -> DeliveryOutcome:
        delivery = self._store.get_delivery(delivery_id)
        if delivery is None:
            raise UnknownDelivery('投递记录不存在: %s' % delivery_id)

        message_id = str(delivery.get('message_id') or delivery_id)
        status = delivery.get('status')
        if status in CLOSED_STATUSES:
            return DeliveryOutcome(
                status=status,
                business_state=delivery.get('business_state') or BUSINESS_NONE,
                message_id=message_id,
                detail='已终态，幂等返回',
            )

        attempts = int(delivery.get('attempts') or 0) + 1
        try:
            document = self._store.build_document(delivery)
            if document.message_id != message_id:
                document = replace(document, message_id=message_id)
            self._validate(document)
            digest = payload_hash(document.payload)
        except CollaborationError as exc:
            self._store.update_delivery(
                delivery_id, status='failed', last_error=str(exc),
                attempts=attempts,
            )
            return DeliveryOutcome('failed', BUSINESS_NONE, message_id, str(exc))

        result = self._receiver.receive(document)
        fields: Dict[str, Any] = {
            'status': 'delivered',
            'business_state': result.business_state,
            'message_id': message_id,
            'payload_hash': digest,
            'attempts': attempts,
        }
        if result.business_state in (BUSINESS_ACCEPTED, BUSINESS_DISPUTED,
                                     BUSINESS_REJECTED):
            fields['received_at'] = _now()
        if result.business_state == BUSINESS_ACCEPTED:
            fields['delivered_at'] = _now()
        self._store.update_delivery(delivery_id, **fields)
        return DeliveryOutcome(
            'delivered', result.business_state, message_id, result.detail,
        )

    def receive(self, document: OutboundDocument,
                context: Optional[InboundContext] = None) -> SendResult:
        self._validate(document)
        return self._receiver.receive(document, context)

    @staticmethod
    def _validate(document: OutboundDocument) -> None:
        from meta.core.uid import is_valid_uid

        if not is_valid_uid(document.uid):
            raise InvalidPayload('uid 格式非法: %r' % (document.uid,))
        if not isinstance(document.doc_version, int) or document.doc_version < 0:
            raise InvalidPayload('doc_version 非法: %r' % (document.doc_version,))
        if not document.action:
            raise InvalidPayload('action 不能为空')


class ConnectionDenied(CollaborationError):
    """连接级门禁拒绝：部署事实（连接行）不满足要求。"""

    def __init__(self, reason: str, detail: str = '') -> None:
        self.reason = reason
        super().__init__('%s: %s' % (reason, detail) if detail else reason)


@dataclass(frozen=True)
class ConnectionPolicy:
    """通过门禁后的连接策略（只读，不缓存）。"""

    connection_id: int
    code: str
    peer_instance_code: str
    direction: str
    exchange_scope: tuple = ()
    endpoint: str = ''
    auth_type: str = 'none'
    secret_ref: str = ''
    #: 入站验签允许的时钟偏差（秒）；0 = 不校验时间戳（兼容旧对端）
    signature_tolerance_seconds: int = 300
    timeout_ms: int = 15000
    header_template: Mapping[str, Any] = field(default_factory=dict)
    #: 部署事实：连接行所属租户（入站落库的唯一租户来源）
    tenant_id: int = 0


@runtime_checkable
class ConnectionStore(Protocol):
    def get_connection(self, connection_id: int) -> Optional[Mapping[str, Any]]:
        ...

    def find_connection_by_peer(
        self, peer_instance_code: str
    ) -> Optional[Mapping[str, Any]]:
        ...


def _scope_list(raw: Any) -> tuple:
    """解析 ``exchange_scope``：空 = 不额外收窄，非法直接拒绝。"""
    if raw is None or raw == '':
        return ()
    if isinstance(raw, (list, tuple)):
        return tuple(str(item) for item in raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise ConnectionDenied('invalid_scope', '不是合法 JSON: %r' % (raw,))
        if not isinstance(parsed, list):
            raise ConnectionDenied('invalid_scope', '应为数组: %r' % (raw,))
        return tuple(str(item) for item in parsed)
    raise ConnectionDenied('invalid_scope', '类型非法: %r' % (type(raw),))


def _header_template(raw: Any) -> Mapping[str, Any]:
    """解析 ``header_template``（JSON 对象）；空或非法返回空字典。"""
    if not raw:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    return {}


class ConnectionGate:
    """连接级门禁：``enabled × direction × peer × exchangeable × exchange_scope``。

    单一事实：方向权限只读 ``direction``，不引入 allow_inbound/allow_outbound；
    对象范围先看对象 YAML 的 ``exchangeable``，再由连接 ``exchange_scope`` 收窄。
    """

    _DIRECTIONS = {
        'outbound': frozenset({'outbound', 'both'}),
        'inbound': frozenset({'inbound', 'both'}),
    }

    def __init__(self, store: ConnectionStore) -> None:
        self._store = store

    def authorize_outbound(self, connection_id: int,
                           object_type: str) -> ConnectionPolicy:
        connection = self._store.get_connection(int(connection_id))
        if connection is None:
            raise ConnectionDenied('unknown_connection', str(connection_id))
        return self._authorize(connection, 'outbound', object_type)

    def authorize_inbound(self, sender_instance: str,
                          object_type: str) -> ConnectionPolicy:
        connection = self._store.find_connection_by_peer(str(sender_instance))
        if connection is None:
            raise ConnectionDenied('unknown_peer', str(sender_instance))
        return self._authorize(connection, 'inbound', object_type)

    def _authorize(self, connection: Mapping[str, Any], required: str,
                   object_type: str) -> ConnectionPolicy:
        if not int(connection.get('enabled') or 0):
            raise ConnectionDenied('disabled', str(connection.get('code')))
        peer = str(connection.get('peer_instance_code') or '')
        if not peer:
            raise ConnectionDenied('not_cross_instance', str(connection.get('code')))
        direction = str(connection.get('direction') or '')
        if direction not in self._DIRECTIONS[required]:
            raise ConnectionDenied(
                'direction_denied',
                '%s 不允许 %s' % (direction or '?', required),
            )
        self._ensure_object(connection, object_type)
        return ConnectionPolicy(
            connection_id=int(connection['id']),
            code=str(connection.get('code') or ''),
            peer_instance_code=peer,
            direction=direction,
            exchange_scope=_scope_list(connection.get('exchange_scope')),
            endpoint=str(connection.get('endpoint') or ''),
            auth_type=str(connection.get('auth_type') or 'none'),
            secret_ref=str(connection.get('secret_ref') or ''),
            signature_tolerance_seconds=_signature_tolerance(
                connection.get('signature_tolerance_seconds')),
            timeout_ms=int(connection.get('timeout_ms') or 15000),
            header_template=_header_template(connection.get('header_template')),
            tenant_id=int(connection.get('tenant_id') or 0),
        )

    @staticmethod
    def _ensure_object(connection: Mapping[str, Any], object_type: str) -> None:
        from meta import get_meta_object

        meta_object = get_meta_object(object_type)
        if meta_object is None:
            raise ConnectionDenied('unknown_object', object_type)
        if not getattr(meta_object, 'exchangeable', False):
            raise ConnectionDenied('not_exchangeable', object_type)
        scope = _scope_list(connection.get('exchange_scope'))
        if scope and object_type not in scope:
            raise ConnectionDenied('out_of_scope', object_type)


class SQLConnectionStore:
    """``integration_connection`` 的只读实现（部署事实，不缓存）。"""

    def __init__(self, data_source) -> None:
        self._data_source = data_source

    def _fetch(self, sql: str, params) -> Optional[Mapping[str, Any]]:
        cursor = self._data_source.execute(sql, params)
        row = cursor.fetchone()
        if not row:
            return None
        columns = [item[0] for item in cursor.description]
        return dict(zip(columns, row))

    def get_connection(self, connection_id: int) -> Optional[Mapping[str, Any]]:
        return self._fetch(
            'SELECT * FROM integration_connection WHERE id = ?', [int(connection_id)]
        )

    def find_connection_by_peer(
        self, peer_instance_code: str
    ) -> Optional[Mapping[str, Any]]:
        return self._fetch(
            'SELECT * FROM integration_connection '
            'WHERE peer_instance_code = ? AND enabled = 1',
            [str(peer_instance_code)],
        )


#: HTTP 传输头（入站出站共用）
INSTANCE_HEADER = 'X-Instance-Code'
MESSAGE_ID_HEADER = 'X-Message-Id'
TIMESTAMP_HEADER = 'X-Timestamp'
SIGNATURE_HEADER = 'X-Signature'
#: 允许的时钟偏差（秒），超出即拒（防重放）
MAX_CLOCK_SKEW_SECONDS = 300


class SignatureInvalid(CollaborationError):
    """入站签名 / 时间戳校验失败。"""


def _signature_tolerance(raw: Any) -> int:
    """连接级验签时间容差：未设置/非法回退平台默认；0 表示不校验时间戳。"""
    if raw is None or raw == '':
        return MAX_CLOCK_SKEW_SECONDS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return MAX_CLOCK_SKEW_SECONDS
    return value if value >= 0 else MAX_CLOCK_SKEW_SECONDS


def sign_body(secret: str, timestamp: str, body: bytes) -> str:
    """HMAC-SHA256(secret, ``timestamp + '.' + raw_body``)，返回十六进制。"""
    import hmac

    return hmac.new(
        str(secret).encode('utf-8'),
        str(timestamp).encode('ascii') + b'.' + body,
        hashlib.sha256,
    ).hexdigest()


def verify_body(secret: str, timestamp, body: bytes, signature: str,
                now: Optional[int] = None,
                tolerance: Optional[int] = None) -> None:
    """校验入站签名与时间偏差；失败抛 :class:`SignatureInvalid`。

    ``tolerance`` 为空时用平台默认 300 秒；连接上声明 0 表示**不校验时间戳**
    （仍是只有持有密钥的对端才能通过签名校验，但失去防重放窗口）。
    """
    import hmac

    if not secret or not signature:
        raise SignatureInvalid('缺少密钥或签名')
    try:
        issued_at = int(timestamp)
    except (TypeError, ValueError):
        raise SignatureInvalid('时间戳非法: %r' % (timestamp,))
    current = int(time.time()) if now is None else int(now)
    limit = MAX_CLOCK_SKEW_SECONDS if tolerance is None else int(tolerance)
    if limit > 0 and abs(current - issued_at) > limit:
        raise SignatureInvalid('时间戳超出允许偏差: %s' % issued_at)
    expected = sign_body(secret, str(issued_at), body)
    if not hmac.compare_digest(expected, str(signature).strip()):
        raise SignatureInvalid('签名不匹配')


def document_to_bytes(document: OutboundDocument) -> bytes:
    """报文序列化（排序键，签名与发送用同一份字节）。"""
    from dataclasses import asdict

    return json.dumps(
        asdict(document), sort_keys=True, separators=(',', ':'), ensure_ascii=False
    ).encode('utf-8')


def document_from_mapping(data: Mapping[str, Any]) -> OutboundDocument:
    """反序列化并做必填校验。"""
    required = ('message_id', 'uid', 'object_type', 'doc_version', 'action')
    missing = [key for key in required if not data.get(key)]
    if missing:
        raise InvalidPayload('报文缺字段: %s' % ','.join(missing))
    try:
        doc_version = int(data['doc_version'])
    except (TypeError, ValueError):
        raise InvalidPayload('doc_version 非法: %r' % (data.get('doc_version'),))
    payload = data.get('payload') or {}
    if not isinstance(payload, Mapping):
        raise InvalidPayload('payload 必须是对象')
    return OutboundDocument(
        message_id=str(data['message_id']),
        uid=str(data['uid']),
        object_type=str(data['object_type']),
        doc_version=doc_version,
        action=str(data['action']),
        payload=dict(payload),
        sender_instance=str(data.get('sender_instance') or ''),
    )


def _default_http_post(url: str, body: bytes, headers: Mapping[str, str],
                       timeout_s: float):
    """标准库 HTTP POST，返回 ``(status_code, response_body)``。"""
    request = urllib.request.Request(
        url, data=body, headers=dict(headers), method='POST'
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return int(getattr(response, 'status', 200)), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def _default_secret_resolver(secret_ref: str) -> str:
    """复用集成模块的密钥解析（只存引用，不存明文）。"""
    if not secret_ref:
        return ''
    from meta.services.integration_connection_service import resolve_secret

    return (resolve_secret(secret_ref) or '').strip()


def _parse_remote_result(status_code: int, raw: bytes):
    """把 HTTP 结果映射为 ``(business_state, detail)``；none 表示可重试。"""
    parsed: Mapping[str, Any] = {}
    try:
        candidate = json.loads(raw.decode('utf-8') or '{}')
        if isinstance(candidate, Mapping):
            parsed = candidate
    except (ValueError, UnicodeDecodeError):
        parsed = {}

    detail = str(parsed.get('detail') or '')
    state = str(parsed.get('business_state') or '')
    if 200 <= status_code < 300:
        return (state if state in BUSINESS_STATES else BUSINESS_ACCEPTED), detail
    if status_code in (408, 429) or status_code >= 500:
        return BUSINESS_NONE, detail or 'HTTP %s' % status_code
    if status_code == 409:
        return BUSINESS_DISPUTED, detail or 'HTTP 409'
    return BUSINESS_REJECTED, detail or 'HTTP %s' % status_code


class B2bTransport:
    """跨实例 HTTP + HMAC 传输（S4.6）。

    传输级幂等 = ``X-Message-Id``（投递行），业务级幂等由接收端判定。
    连接门禁（endpoint / secret_ref / timeout_ms / header_template）全部来自
    ``integration_connection`` 行，本类不保存任何对端配置。
    """

    def __init__(self, gate: Optional[ConnectionGate] = None,
                 store: Optional[DeliveryStore] = None,
                 receiver: Optional[ExchangeReceiver] = None,
                 http_post=None, secret_resolver=None) -> None:
        self._gate = gate
        self._store = store
        self._receiver = receiver
        self._http_post = http_post or _default_http_post
        self._resolve_secret = secret_resolver or _default_secret_resolver

    def authorize_outbound(self, connection_id: int,
                           object_type: str) -> ConnectionPolicy:
        if self._gate is None:
            raise NotImplementedError('B2bTransport 未配置 ConnectionGate')
        return self._gate.authorize_outbound(connection_id, object_type)

    def authorize_inbound(self, sender_instance: str,
                          object_type: str) -> ConnectionPolicy:
        if self._gate is None:
            raise NotImplementedError('B2bTransport 未配置 ConnectionGate')
        return self._gate.authorize_inbound(sender_instance, object_type)

    def deliver(self, delivery_id: int) -> DeliveryOutcome:
        if self._gate is None or self._store is None:
            raise NotImplementedError('B2bTransport 需要 gate 与 store')

        delivery = self._store.get_delivery(delivery_id)
        if delivery is None:
            raise UnknownDelivery('投递记录不存在: %s' % delivery_id)

        message_id = str(delivery.get('message_id') or delivery_id)
        status = delivery.get('status')
        if status in CLOSED_STATUSES:
            return DeliveryOutcome(
                status=status,
                business_state=delivery.get('business_state') or BUSINESS_NONE,
                message_id=message_id,
                detail='已终态，幂等返回',
            )

        attempts = int(delivery.get('attempts') or 0)
        # 调度器在真实投递前已置 sending 且 attempts+1，避免重复计数
        if str(status or '') != 'sending':
            attempts += 1
        try:
            document = self._store.build_document(delivery)
            document = replace(document, message_id=message_id)
            LocalTransport._validate(document)
            digest = payload_hash(document.payload)
            connection_id = delivery.get('connection_id')
            if not connection_id:
                raise InvalidPayload('投递记录缺少 connection_id')
            policy = self._gate.authorize_outbound(
                int(connection_id), document.object_type
            )
            if not policy.endpoint:
                raise InvalidPayload('连接未配置 endpoint: %s' % policy.code)
            body = document_to_bytes(document)
            secret = self._resolve_secret(policy.secret_ref)
            headers = self._build_headers(policy, secret, message_id, body)
            timeout_s = max(1, int(policy.timeout_ms or 15000)) / 1000.0
            status_code, raw = self._http_post(
                policy.endpoint, body, headers, timeout_s
            )
        except CollaborationError as exc:
            self._store.update_delivery(
                delivery_id, status='failed', last_error=str(exc),
                attempts=attempts,
            )
            return DeliveryOutcome('failed', BUSINESS_NONE, message_id, str(exc))
        except OSError as exc:
            self._store.update_delivery(
                delivery_id, status='failed', last_error='network: %s' % exc,
                attempts=attempts,
            )
            return DeliveryOutcome(
                'failed', BUSINESS_NONE, message_id, 'network: %s' % exc
            )

        business_state, detail = _parse_remote_result(status_code, raw)
        fields: Dict[str, Any] = {
            'message_id': message_id,
            'payload_hash': digest,
            'attempts': attempts,
        }
        if business_state == BUSINESS_NONE:
            fields.update(status='failed', last_error=detail)
        elif business_state == BUSINESS_REJECTED:
            # 非重试类失败：4xx 终态，避免无限重试
            fields.update(status='dead', business_state=business_state,
                          last_error=detail, received_at=_now())
        else:
            fields.update(status='delivered', business_state=business_state,
                          received_at=_now())
            if business_state == BUSINESS_ACCEPTED:
                fields['delivered_at'] = _now()
        self._store.update_delivery(delivery_id, **fields)
        return DeliveryOutcome(
            fields['status'], business_state, message_id, detail
        )

    def receive(self, document: OutboundDocument,
                context: Optional[InboundContext] = None) -> SendResult:
        if self._gate is None:
            raise NotImplementedError('B2bTransport 未配置 ConnectionGate')
        if not document.sender_instance:
            raise InvalidPayload('缺少 sender_instance')
        policy = self._gate.authorize_inbound(
            document.sender_instance, document.object_type
        )
        if self._receiver is None:
            raise NotImplementedError('B2bTransport 未配置 receiver')
        if context is None:
            context = InboundContext(
                connection_id=policy.connection_id,
                peer_instance_code=policy.peer_instance_code,
                tenant_id=policy.tenant_id,
                message_id=document.message_id,
                sender_instance=document.sender_instance,
            )
        return self._receiver.receive(document, context)

    def receive_http(self, raw_body: bytes, headers: Mapping[str, str],
                     receiver: Optional[ExchangeReceiver] = None) -> SendResult:
        """入站入口：连接门禁 → 验签 → 时间偏差 → 反序列化 → 接收端。"""
        if self._gate is None:
            raise NotImplementedError('B2bTransport 未配置 ConnectionGate')

        lowered = {str(key).lower(): str(value) for key, value in headers.items()}
        sender = lowered.get(INSTANCE_HEADER.lower(), '')
        if not sender:
            raise SignatureInvalid('缺少 %s' % INSTANCE_HEADER)
        try:
            data = json.loads(raw_body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise InvalidPayload('报文不是合法 JSON')
        if not isinstance(data, Mapping):
            raise InvalidPayload('报文必须是 JSON 对象')

        document = document_from_mapping(data)
        policy = self._gate.authorize_inbound(sender, document.object_type)
        secret = self._resolve_secret(policy.secret_ref)
        signature = lowered.get(SIGNATURE_HEADER.lower(), '')
        if signature.startswith('sha256='):
            signature = signature[len('sha256='):]
        verify_body(
            secret, lowered.get(TIMESTAMP_HEADER.lower()), raw_body, signature,
            tolerance=policy.signature_tolerance_seconds,
        )

        deliver_to = receiver or self._receiver
        if deliver_to is None:
            raise NotImplementedError('B2bTransport 未配置 receiver')
        if not document.sender_instance:
            document = replace(document, sender_instance=sender)
        context = InboundContext(
            connection_id=policy.connection_id,
            peer_instance_code=policy.peer_instance_code,
            tenant_id=policy.tenant_id,
            message_id=document.message_id,
            sender_instance=sender,
        )
        return deliver_to.receive(document, context)

    @staticmethod
    def _build_headers(policy: ConnectionPolicy, secret: str, message_id: str,
                       body: bytes) -> Dict[str, str]:
        headers = {'Content-Type': 'application/json'}
        for name, value in (policy.header_template or {}).items():
            headers[str(name)] = str(value).replace('${secret}', secret)
        headers[INSTANCE_HEADER] = os.environ.get('INSTANCE_CODE', '')
        headers[MESSAGE_ID_HEADER] = message_id
        timestamp = str(int(time.time()))
        if secret:
            headers[TIMESTAMP_HEADER] = timestamp
            headers[SIGNATURE_HEADER] = 'sha256=' + sign_body(
                secret, timestamp, body
            )
        return headers


def build_b2b_transport(data_source, receiver: Optional[ExchangeReceiver] = None,
                        http_post=None, secret_resolver=None) -> B2bTransport:
    """按数据源组装 B2bTransport（连接行 = 部署事实，不缓存）。"""
    return B2bTransport(
        gate=ConnectionGate(SQLConnectionStore(data_source)),
        store=SQLDeliveryStore(data_source),
        receiver=receiver,
        http_post=http_post,
        secret_resolver=secret_resolver,
    )


class SQLDeliveryStore:
    """``notification_deliveries`` + ``change_events`` 的事实读写实现。"""

    def __init__(self, data_source) -> None:
        self._data_source = data_source

    def get_delivery(self, delivery_id: int) -> Optional[Mapping[str, Any]]:
        cursor = self._data_source.execute(
            'SELECT * FROM notification_deliveries WHERE id = ?', [int(delivery_id)]
        )
        row = cursor.fetchone()
        if not row:
            return None
        columns = [item[0] for item in cursor.description]
        return dict(zip(columns, row))

    def update_delivery(self, delivery_id: int, **fields: Any) -> None:
        if not fields:
            return
        assignments = ', '.join('%s = ?' % name for name in fields)
        params = list(fields.values()) + [int(delivery_id)]
        self._data_source.execute(
            'UPDATE notification_deliveries SET %s WHERE id = ?' % assignments,
            params,
        )

    def build_document(self, delivery: Mapping[str, Any]) -> OutboundDocument:
        from meta.core import collab_ref

        event_id = delivery.get('event_id')
        if not event_id:
            raise InvalidPayload('投递记录缺少 event_id（消息来源暂不支持跨实例）')

        cursor = self._data_source.execute(
            'SELECT object_type, object_id, event_type, payload '
            'FROM change_events WHERE id = ?', [int(event_id)]
        )
        row = cursor.fetchone()
        if not row:
            raise InvalidPayload('change_events 不存在: %s' % event_id)
        object_type, object_id, event_type, event_payload = row

        table = collab_ref.table_for_object(object_type)
        if not table:
            raise InvalidPayload('对象类型未注册: %r' % (object_type,))

        snapshot_cursor = self._data_source.execute(
            'SELECT * FROM "%s" WHERE id = ?' % table, [int(object_id)]
        )
        snapshot_row = snapshot_cursor.fetchone()
        if not snapshot_row:
            raise InvalidPayload('来源对象不存在: %s#%s' % (object_type, object_id))
        columns = [item[0] for item in snapshot_cursor.description]
        snapshot = dict(zip(columns, snapshot_row))

        uid = snapshot.get('uid') or collab_ref.resolve_source_uid(
            self._data_source, object_type, object_id
        )
        if not uid:
            raise InvalidPayload('来源对象无 uid: %s#%s' % (object_type, object_id))

        action = event_type
        if isinstance(event_payload, Mapping) and event_payload.get('action'):
            action = str(event_payload['action'])

        from meta import get_meta_object

        profile = getattr(get_meta_object(object_type), 'document_profile', None)
        version_field = str(getattr(profile, 'version_field', '') or 'version')
        payload = dict(snapshot)
        # §12.16 行子表：只对声明了 document.line_object 的对象带出全量行快照
        lines = self._line_snapshot(profile, object_id)
        if lines is not None:
            payload['lines'] = lines

        return OutboundDocument(
            message_id=str(delivery.get('message_id') or delivery.get('id')),
            uid=str(uid),
            object_type=str(object_type),
            doc_version=int(snapshot.get(version_field) or 0),
            action=str(action),
            payload=payload,
            sender_instance=str(uid).split('-')[0],
        )

    def _line_snapshot(self, profile, parent_id: Any) -> Optional[list]:
        """按 document 声明读取行子表全量快照（未声明行对象返回 None）。"""
        line_object = str(getattr(profile, 'line_object', '') or '')
        parent_field = str(getattr(profile, 'line_parent_field', '') or '')
        if not line_object or not parent_field:
            return None
        from meta import get_meta_object

        child = get_meta_object(line_object)
        if child is None:
            return None
        seq_field = str(getattr(profile, 'line_sequence_field', '') or '')
        order = ' ORDER BY "%s"' % seq_field if seq_field else ''
        cursor = self._data_source.execute(
            'SELECT * FROM "%s" WHERE "%s" = ?%s'
            % (child.table_name, parent_field, order),
            [int(parent_id)],
        )
        columns = [item[0] for item in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
