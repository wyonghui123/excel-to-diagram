# -*- coding: utf-8 -*-
"""跨实例入站暂存（S8-P0）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md §2
      docs/specs/spec-tenant-model-2026-11-17/spec-w1-inbound-hold-2026-11-22.md

单一事实:
- 暂存原始报文的**唯一**表是 ``collab_inbound_hold``；不复制投递行、不建回执副本；
- 报文以信封 ``{"action": ..., "payload": {...}}`` 存储：``action`` 是重放必需信息，
  不额外加列（``payload_hash`` 对完整信封取哈希）；
- 状态机 ``holding → replayed / discarded / expired``，后三者终态且操作幂等；
- 过期只写 1 条 ``collab.inbound_exception(reason=hold_expired)``，复用
  ``collab_receiver.exception_exists`` 的 7 天去重口径。

边界: 不做自动重排、不做字段级合并、不做多跳转发。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core.collaboration_port import (
    BUSINESS_ACCEPTED,
    InboundContext,
    OutboundDocument,
    payload_hash,
)
from meta.core.tenant_context import tenant_scope

logger = logging.getLogger(__name__)

__all__ = [
    'TABLE', 'STATUS_HOLDING', 'STATUS_REPLAYED', 'STATUS_DISCARDED',
    'STATUS_EXPIRED', 'HOLD_TTL_DAYS', 'EXPIRE_REASON',
    'REASON_POLICY_HOLD', 'payload_hash', 'create', 'get', 'list_holds',
    'replay', 'discard', 'expire',
]

TABLE = 'collab_inbound_hold'
STATUS_HOLDING = 'holding'
STATUS_REPLAYED = 'replayed'
STATUS_DISCARDED = 'discarded'
STATUS_EXPIRED = 'expired'
TERMINAL_STATUSES = (STATUS_REPLAYED, STATUS_DISCARDED, STATUS_EXPIRED)

#: 暂存默认存活天数（过期后写异常事件）
HOLD_TTL_DAYS = 7
#: 过期异常事件原因码
EXPIRE_REASON = 'hold_expired'
#: 策略命中暂存
REASON_POLICY_HOLD = 'policy_hold'

_TIME_FMT = '%Y-%m-%d %H:%M:%S'


def _now_str(value: Optional[datetime] = None) -> str:
    return (value or datetime.now()).strftime(_TIME_FMT)


def _envelope_row(row: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """从暂存行还原 (action, payload)；旧行/坏 JSON 退回 created + 空报文。"""
    raw = row.get('payload')
    parsed: Any = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw or '{}')
        except ValueError:
            parsed = {}
    if not isinstance(parsed, Mapping):
        return 'created', {}
    action = str(parsed.get('action') or 'created')
    body = parsed.get('payload')
    return action, dict(body) if isinstance(body, Mapping) else {}


def _exception_sender(uid: str) -> str:
    from meta.core.collab_receiver import UNKNOWN_SENDER
    from meta.core.uid import parse_uid

    try:
        return parse_uid(uid)[0] or UNKNOWN_SENDER
    except Exception:  # noqa: BLE001 - uid 不可解析
        return UNKNOWN_SENDER


def create(ds, *, connection_id: int, peer_message_id: str, uid: str,
           object_type: str, doc_version: int, action: str,
           payload: Mapping[str, Any], tenant_id: int,
           reason: str = REASON_POLICY_HOLD,
           ttl_days: int = HOLD_TTL_DAYS) -> Dict[str, Any]:
    """暂存一条入站报文；同 (租户, 连接, 传输 ID) 只落一行。

    返回：``{'id', 'status', 'payload_hash', 'created', 'conflict'}``。
    ``conflict=True`` 表示同传输 ID 但报文哈希不同（调用方应判
    ``disputed/replay_conflict``，不得覆盖既有暂存行）。
    """
    tenant_id = int(tenant_id or 0) or 1
    connection_id = int(connection_id or 0)
    peer_message_id = str(peer_message_id or '')
    envelope = {'action': str(action or ''), 'payload': dict(payload or {})}
    digest = payload_hash(envelope)

    existing = ds.find(
        TABLE,
        filters={
            'tenant_id': tenant_id,
            'connection_id': connection_id,
            'peer_message_id': peer_message_id,
        },
        limit=1,
    ) or []
    if existing:
        row = existing[0]
        return {
            'id': row.get('id'),
            'status': row.get('status'),
            'payload_hash': row.get('payload_hash'),
            'created': False,
            'conflict': str(row.get('payload_hash') or '') != digest,
        }

    now = datetime.now()
    data = {
        'tenant_id': tenant_id,
        'connection_id': connection_id,
        'peer_message_id': peer_message_id,
        'uid': str(uid or ''),
        'object_type': str(object_type or ''),
        'doc_version': int(doc_version or 0),
        'payload': json.dumps(envelope, sort_keys=True, ensure_ascii=False),
        'payload_hash': digest,
        'status': STATUS_HOLDING,
        'reason': str(reason or REASON_POLICY_HOLD),
        'received_at': _now_str(now),
        'expires_at': _now_str(now + timedelta(days=int(ttl_days))),
        'created_at': _now_str(now),
    }
    hold_id = ds.insert(TABLE, data)
    return {
        'id': hold_id,
        'status': STATUS_HOLDING,
        'payload_hash': digest,
        'created': True,
        'conflict': False,
    }


def get(ds, hold_id: int) -> Optional[Dict[str, Any]]:
    """按主键读取一行暂存。"""
    rows = ds.find(TABLE, filters={'id': int(hold_id)}, limit=1) or []
    return rows[0] if rows else None


def list_holds(ds, *, status: Optional[str] = None, connection_id: Optional[int] = None,
               uid: Optional[str] = None, page: int = 1,
               page_size: int = 20) -> Tuple[List[Dict[str, Any]], int]:
    """分页列出暂存行（按 id 倒序）。"""
    filters: Dict[str, Any] = {}
    if status:
        filters['status'] = str(status)
    if connection_id:
        filters['connection_id'] = int(connection_id)
    if uid:
        filters['uid'] = str(uid)
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 200)
    total = ds.count(TABLE, filters=filters or None)
    items = ds.find(
        TABLE, filters=filters or None, order_by='id DESC',
        limit=page_size, offset=(page - 1) * page_size) or []
    return items, int(total or 0)


def replay(ds, hold_id: int, receiver, *, tenant_id: int = 0) -> Dict[str, Any]:
    """人工重放：走正常受理路径；非 holding 直接返回首次结论（幂等）。"""
    row = get(ds, hold_id)
    if row is None:
        return {'ok': False, 'not_found': True, 'id': int(hold_id)}
    if row.get('status') != STATUS_HOLDING:
        return {
            'ok': True, 'idempotent': True, 'id': row.get('id'),
            'status': row.get('status'), 'detail': row.get('last_error') or '',
        }
    if receiver is None:
        raise RuntimeError('collab receiver 未初始化')

    action, body = _envelope_row(row)
    document = OutboundDocument(
        message_id=str(row.get('peer_message_id') or ''),
        uid=str(row.get('uid') or ''),
        object_type=str(row.get('object_type') or ''),
        doc_version=int(row.get('doc_version') or 0),
        action=action,
        payload=body,
    )
    context = InboundContext(
        connection_id=int(row.get('connection_id') or 0),
        tenant_id=int(tenant_id or row.get('tenant_id') or 0),
        message_id=str(row.get('peer_message_id') or ''),
    )
    result = receiver.receive(document, context, allow_hold=False)

    if result.business_state == BUSINESS_ACCEPTED:
        ds.update(TABLE, row.get('id'), {
            'status': STATUS_REPLAYED,
            'replayed_at': _now_str(),
            'last_error': None,
        })
        return {
            'ok': True, 'idempotent': False, 'id': row.get('id'),
            'status': STATUS_REPLAYED, 'detail': result.detail,
            'business_state': result.business_state,
        }

    ds.update(TABLE, row.get('id'), {
        'last_error': str(result.detail or result.business_state),
    })
    return {
        'ok': False, 'idempotent': False, 'id': row.get('id'),
        'status': STATUS_HOLDING, 'detail': result.detail,
        'business_state': result.business_state,
    }


def discard(ds, hold_id: int) -> Dict[str, Any]:
    """人工丢弃；非 holding 返回首次结论（幂等）。"""
    row = get(ds, hold_id)
    if row is None:
        return {'ok': False, 'not_found': True, 'id': int(hold_id)}
    if row.get('status') != STATUS_HOLDING:
        return {
            'ok': True, 'idempotent': True, 'id': row.get('id'),
            'status': row.get('status'),
        }
    ds.update(TABLE, row.get('id'), {'status': STATUS_DISCARDED})
    return {
        'ok': True, 'idempotent': False, 'id': row.get('id'),
        'status': STATUS_DISCARDED,
    }


def expire(ds, *, now: Optional[datetime] = None) -> Dict[str, int]:
    """把到期仍 holding 的行置为 expired，并各写 1 条过期异常事件。"""
    cutoff = _now_str(now)
    rows = ds.find(
        TABLE,
        filters={'status': STATUS_HOLDING, 'expires_at <=': cutoff},
        order_by='id ASC',
    ) or []

    expired = 0
    events = 0
    for row in rows:
        ds.update(TABLE, row.get('id'), {'status': STATUS_EXPIRED})
        expired += 1
        try:
            if _write_expired_exception(ds, row):
                events += 1
        except Exception as exc:  # noqa: BLE001 - 审计旁路，不影响过期终态
            logger.warning('[collab_hold] 过期异常事件写入失败 id=%s: %s',
                           row.get('id'), exc)
    return {'expired': expired, 'events': events}


def _write_expired_exception(ds, row: Mapping[str, Any]) -> bool:
    """过期异常事件（与 S7 入站异常同构，按 7 天窗口去重）。"""
    from meta import get_meta_object
    from meta.core.collab_receiver import (
        EXCEPTION_EVENT_TYPE, exception_exists,
    )
    from meta.services.change_notification_service import (
        ChangeEventRequest, ChangeNotificationService, reset_inbound_origin,
        set_inbound_origin,
    )

    uid = str(row.get('uid') or '')
    doc_version = int(row.get('doc_version') or 0)
    sender = _exception_sender(uid)
    if exception_exists(ds, uid, doc_version, EXPIRE_REASON, sender):
        return False

    object_type = str(row.get('object_type') or '')
    meta_object = get_meta_object(object_type)
    object_type = getattr(meta_object, 'id', None) or object_type
    object_id = 0
    if meta_object is not None:
        try:
            found = ds.find(meta_object.table_name, filters={'uid': uid}, limit=1)
            if found:
                object_id = found[0].get('id') or 0
        except Exception:  # noqa: BLE001 - 表不存在 / 旧库
            object_id = 0

    payload = {
        'uid': uid,
        'action': _envelope_row(row)[0],
        'business_state': 'rejected',
        'reason': EXPIRE_REASON,
        'doc_version': doc_version,
        'connection_id': int(row.get('connection_id') or 0),
        'hold_id': row.get('id'),
    }
    service = ChangeNotificationService(ds)
    tenant_id = int(row.get('tenant_id') or 0)

    def _publish() -> None:
        token = set_inbound_origin(sender)
        try:
            service.publish_event(ChangeEventRequest(
                object_type=object_type,
                object_id=object_id,
                event_type=EXCEPTION_EVENT_TYPE,
                payload=payload,
                channels=['in_app'],
                force=True,
            ))
        finally:
            reset_inbound_origin(token)

    if tenant_id > 0:
        with tenant_scope(tenant_id):
            _publish()
    else:
        _publish()
    return True
