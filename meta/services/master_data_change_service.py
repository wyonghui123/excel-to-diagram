# -*- coding: utf-8 -*-
"""主数据关键字段变更事件（``masterdata.changed.v1``）与按组织分发游标。

FR-006：
- 关键字段变更复用既有「事件到处置」通道（``change_events``）发布事件，
  不引入消息中间件；
- 事件载荷固定包含 ``{entity, id, version, changed_fields, org_id}``；
- 分发清单只读、按 ``entity:id:version`` 幂等去重，可重放供边缘节点拉取。
"""

import json
import logging
from typing import Any, Dict, Iterable, List, Optional

from meta.services.change_notification_service import (
    ChangeEventRequest,
    ChangeNotificationService,
)

logger = logging.getLogger(__name__)

#: 事件类型（跨阶段契约名，勿改）
MASTERDATA_CHANGED_EVENT = 'masterdata.changed.v1'

#: 主数据对象 → 关键字段；只有这些字段变化才需要向边缘 / 订阅方分发
MASTER_DATA_KEY_FIELDS: Dict[str, tuple] = {
    'party': ('code', 'name', 'party_type', 'status', 'org_id'),
    'customer_account': ('relation_id', 'status', 'credit_limit', 'payment_term_id'),
    'vendor_account': ('relation_id', 'status', 'payment_term_id'),
    'item': ('code', 'name', 'item_type', 'status', 'uom_id'),
    'location': ('code', 'name', 'location_type', 'status', 'parent_id'),
    'uom': ('code', 'name', 'status'),
    'currency': ('code', 'name', 'status'),
    'tax': ('code', 'name', 'rate', 'status'),
}


def is_master_data_entity(entity: Any) -> bool:
    return entity in MASTER_DATA_KEY_FIELDS


def changed_key_fields(entity: str, old_data: Optional[dict],
                       new_data: Optional[dict]) -> List[str]:
    """返回本次写入变化的关键字段（不存在于新旧行的字段忽略）。"""
    keys = MASTER_DATA_KEY_FIELDS.get(entity) or ()
    changed: List[str] = []
    for field in keys:
        old = (old_data or {}).get(field)
        new = (new_data or {}).get(field)
        if field in (new_data or {}) or field in (old_data or {}):
            if old != new:
                changed.append(field)
    return changed


def publish_masterdata_changed(ds, entity: str, object_id: Any, version: Any,
                               changed_fields: Iterable[str],
                               org_id: Any = None,
                               old_values: Optional[dict] = None,
                               new_values: Optional[dict] = None) -> bool:
    """发布 ``masterdata.changed.v1``；无变化字段时零写入。"""
    fields = list(changed_fields or [])
    if not fields:
        return False

    payload: Dict[str, Any] = {
        'entity': entity,
        'id': object_id,
        'version': version,
        'changed_fields': fields,
        'org_id': org_id,
    }
    if old_values is not None:
        payload['old'] = old_values
    if new_values is not None:
        payload['new'] = new_values

    request = ChangeEventRequest(
        object_type=entity,
        object_id=str(object_id),
        event_type=MASTERDATA_CHANGED_EVENT,
        payload=payload,
        changed_fields=fields,
        idempotency_key='%s:%s:%s' % (entity, object_id, version),
        channels=['in_app'],
        force=True,
    )
    ChangeNotificationService(ds).publish_event(request)
    return True


def _event_key(payload: Dict[str, Any], row: Dict[str, Any]) -> str:
    key = row.get('idempotency_key')
    if key:
        return str(key)
    return '%s:%s:%s' % (
        payload.get('entity'), payload.get('id'), payload.get('version'))


def pending_distribution(ds, org_id: Any = None, after_key: Optional[str] = None,
                         limit: int = 200) -> Dict[str, Any]:
    """按组织返回「待分发」主数据变更，键 ``entity:id:version`` 幂等去重。

    ``after_key`` 为上一批返回的 ``next_cursor``；同一游标重复调用返回同一批
    （可重放，不产生重复分发项）。
    """
    rows = ds.query(
        'SELECT id, object_type, object_id, payload, idempotency_key, '
        'status, created_at FROM change_events WHERE event_type = ? '
        'ORDER BY id', [MASTERDATA_CHANGED_EVENT])

    items: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        raw = row.get('payload')
        if isinstance(raw, str):
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                payload = {}
        else:
            payload = dict(raw or {})
        if org_id is not None and str(payload.get('org_id')) != str(org_id):
            continue
        key = _event_key(payload, row)
        if key in seen:
            continue
        seen.add(key)
        items.append({
            'key': key,
            'event_id': row.get('id'),
            'entity': payload.get('entity') or row.get('object_type'),
            'id': payload.get('id', row.get('object_id')),
            'version': payload.get('version'),
            'org_id': payload.get('org_id'),
            'changed_fields': payload.get('changed_fields') or [],
            'status': row.get('status'),
            'created_at': row.get('created_at'),
        })

    if after_key:
        keys = [item['key'] for item in items]
        if after_key in keys:
            items = items[keys.index(after_key) + 1:]

    items = items[:max(int(limit), 0)]
    return {
        'org_id': org_id,
        'items': items,
        'count': len(items),
        'next_cursor': items[-1]['key'] if items else after_key,
    }