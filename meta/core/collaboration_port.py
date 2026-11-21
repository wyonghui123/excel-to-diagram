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
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Dict, Mapping, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

#: 业务受理结论（与投递状态机 status 分离）
BUSINESS_STATES = ('none', 'accepted', 'disputed', 'rejected', 'in_progress')
BUSINESS_NONE = 'none'
BUSINESS_ACCEPTED = 'accepted'
BUSINESS_DISPUTED = 'disputed'
BUSINESS_REJECTED = 'rejected'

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

    def receive(self, document: OutboundDocument) -> SendResult:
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

    def receive(self, document: OutboundDocument) -> SendResult:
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

    def receive(self, document: OutboundDocument) -> SendResult:
        self._validate(document)
        return self._receiver.receive(document)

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


class B2bTransport:
    """跨实例真实传输占位：连接门禁已实现，HTTP/HMAC 发送待落地。"""

    def __init__(self, gate: Optional[ConnectionGate] = None) -> None:
        self._gate = gate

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
        raise NotImplementedError(
            'B2bTransport 尚未实现 HTTP/HMAC 发送（见 spec §14）'
        )

    def receive(self, document: OutboundDocument) -> SendResult:
        raise NotImplementedError(
            'B2bTransport 尚未实现入站验签（见 spec §14）'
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

        return OutboundDocument(
            message_id=str(delivery.get('message_id') or delivery.get('id')),
            uid=str(uid),
            object_type=str(object_type),
            doc_version=int(snapshot.get('version') or 0),
            action=str(action),
            payload=snapshot,
            sender_instance=str(uid).split('-')[0],
        )
