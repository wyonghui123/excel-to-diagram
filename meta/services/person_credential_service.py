# -*- coding: utf-8 -*-
"""人员证件到期扫描（HCM P0-1）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.1 `person_identification`、§5.1 证件到期、§7.2 事件表。

口径:
  · 只处理 ``status='active'`` 且 ``expiry_date`` 非空的证件；``revoked`` /
    ``lost`` 不参与到期判定。
  · ``expiry_date < 业务日`` → 置 ``expired`` 并发 ``person.identification_expired``。
  · ``0 <= 剩余天数 <= 90`` → 保持 active，仅在跨过 90/60/30 阈值时发
    ``person.identification_expiring``；事件以 (证件, 到期日, 阈值) 为幂等键，
    同一阈值不重复提醒。
  · 每个租户独立扫描，调用方负责枚举租户；本模块不做跨租户聚合。
"""
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.event_names import (
    PERSON_IDENTIFICATION_EXPIRED,
    PERSON_IDENTIFICATION_EXPIRING,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)

TABLE = 'person_identifications'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'person_identification'

#: 到期提醒阈值（天），只在这些边界各提醒一次
EXPIRY_THRESHOLDS = (30, 60, 90)


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def _threshold_for(days_left: int) -> Optional[int]:
    """返回命中的最小提醒阈值（30 优先于 60/90）。"""
    for threshold in EXPIRY_THRESHOLDS:
        if days_left <= threshold:
            return threshold
    return None


def _contract(name: str) -> PublisherContract:
    return PublisherContract(
        app_id=EVENT_APP_ID,
        name=name,
        entity=EVENT_ENTITY,
        trigger='scheduled',
    )


def _emit(data_source, event_name: str, row: Dict[str, Any],
          expiry_text: str, days_left: int, status: str,
          fingerprint: str) -> None:
    payload = {
        'person_identification_id': row.get('id'),
        'person_id': row.get('person_id'),
        'id_type': row.get('id_type'),
        'expiry_date': expiry_text,
        'days_left': days_left,
        'status': status,
    }
    enqueue_event(
        data_source,
        _contract(event_name),
        entity_id=row.get('id'),
        payload=payload,
        transaction_id='person_credential_expiry:%s:%s:%s:%s'
                       % (row.get('id'), expiry_text, status, fingerprint),
        dedupe_key=build_dedupe_key(
            event_name, EVENT_ENTITY, row.get('id'), fingerprint),
    )


def expire_due_identifications(data_source, *, tenant_id: int,
                               as_of: Optional[str] = None) -> Dict[str, Any]:
    """扫描单租户证件：过期置态 + 临近到期提醒事件。

    Args:
        data_source: 具备 ``find`` / ``update`` / ``execute`` 的数据源。
        tenant_id: 租户 id（必填，显式隔离）。
        as_of: 业务日 YYYY-MM-DD，缺省取系统当天。

    Returns:
        ``{'tenant_id', 'scanned', 'expired', 'expiring', 'expired_ids'}``
    """
    as_of_date = _parse_date(as_of) or date.today()
    rows = data_source.find(
        TABLE,
        {'tenant_id': tenant_id, 'status': 'active'},
        order_by='id ASC',
    )
    scanned = 0
    expired_ids: List[Any] = []
    expiring_ids: List[Any] = []

    for row in rows:
        expiry = _parse_date(row.get('expiry_date'))
        if expiry is None:
            continue
        scanned += 1
        expiry_text = expiry.isoformat()
        days_left = (expiry - as_of_date).days

        if days_left < 0:
            data_source.update(TABLE, row.get('id'), {'status': 'expired'})
            _emit(data_source, PERSON_IDENTIFICATION_EXPIRED, row,
                  expiry_text, days_left, 'expired', expiry_text)
            expired_ids.append(row.get('id'))
            continue

        threshold = _threshold_for(days_left)
        if threshold is None:
            continue
        _emit(data_source, PERSON_IDENTIFICATION_EXPIRING, row,
              expiry_text, days_left, 'active',
              '%s:%s' % (expiry_text, threshold))
        expiring_ids.append(row.get('id'))

    return {
        'tenant_id': tenant_id,
        'scanned': scanned,
        'expired': len(expired_ids),
        'expiring': len(expiring_ids),
        'expired_ids': expired_ids,
        'expiring_ids': expiring_ids,
    }