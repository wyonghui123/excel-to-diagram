# -*- coding: utf-8 -*-
"""告警事件读模型（PTOM S1，唯一读入口；spec §15.4.2 + §16.3.3）。

白名单纪律：
  · ``FILTER_FIELDS`` / ``ORDER_FIELDS`` ⊆ schema 字段清单（§16.3.3 S1 验收）；
    未知过滤 / 排序抛 ``AlertEventError('INVALID_FILTER')``；
  · ``output_fields`` 由 schema 字段清单派生（不另抄列名）；
  · ``worklist`` LEFT JOIN ``alert_type_profiles`` 取 action_required/
    assignee_role（profile 缺行时中性输出）；``label`` 由
    ``alert_event.yaml`` 枚举元数据派生（``alert_type_label``，未知回退原码）。
"""

import json
from typing import Any, Dict, List, Optional

from meta.core.alert_type_profile import ALERT_TYPE_CODES, alert_type_label
from meta.core.coercion import is_blank
from meta.services.alert_event_service import AlertEventError
from meta.services.external_worker_account_service import _tenant_scoped_query

TABLE = 'alert_events'
PROFILE_TABLE = 'alert_type_profiles'

FILTER_FIELDS = frozenset({
    'alert_type', 'severity', 'status', 'biz_type', 'biz_id', 'source',
    'alert_key', 'legacy_task_id', 'last_seen_at', 'first_seen_at',
})
ORDER_FIELDS = frozenset({
    'last_seen_at', 'first_seen_at', 'occurrences', 'reopen_count', 'id',
})

#: worklist 输出（§15.4.2；label/action_required/assignee_role 来自 profile JOIN）
_OUTPUT_FIELDS = (
    'id', 'alert_key', 'alert_type', 'label', 'severity', 'status', 'biz_type',
    'biz_id', 'title', 'assignee_role', 'action_required', 'occurrences',
    'reopen_count', 'first_seen_at', 'last_seen_at', 'legacy_task_id',
)


def _validate_filters(filters: Dict[str, Any]) -> None:
    unknown = [k for k in filters if k not in FILTER_FIELDS]
    if unknown:
        raise AlertEventError(
            'INVALID_FILTER', '非法过滤字段: %s' % ', '.join(sorted(unknown)))


def _validate_order(order_by: str) -> None:
    if order_by not in ORDER_FIELDS:
        raise AlertEventError(
            'INVALID_FILTER', '非法排序字段: %s' % order_by)


def _load_payload(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if is_blank(raw):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def worklist(ds, filters: Optional[Dict[str, Any]] = None, *,
             order_by: str = 'last_seen_at', desc: bool = True,
             limit: int = 50, offset: int = 0,
             include_payload: bool = False) -> Dict[str, Any]:
    """告警工作台列表（LEFT JOIN profile 补 label/受理角色/通知策略）。

    filters 值为序列时按 ``IN`` 语义过滤；``include_payload=True`` 时额外
    返回解析后的 ``payload``（S4 兼容期异常队列/门店待办按业务对象归属过滤）。
    """
    filters = dict(filters or {})
    _validate_filters(filters)
    _validate_order(order_by)

    where, params = [], []
    for column in sorted(filters):
        value = filters[column]
        if isinstance(value, (list, tuple, set, frozenset)):
            values = list(value)
            if not values:
                where.append('1 = 0')
                continue
            where.append('a.%s IN (%s)' % (
                column, ', '.join('?' for _ in values)))
            params.extend(values)
        else:
            where.append('a.%s = ?' % column)
            params.append(value)
    clause = (' WHERE %s' % ' AND '.join(where)) if where else ''
    direction = 'DESC' if desc else 'ASC'
    payload_column = ', a.payload' if include_payload else ''
    sql = (
        'SELECT a.id, a.alert_key, a.alert_type, a.severity, a.status, '
        'a.biz_type, a.biz_id, a.title, a.occurrences, a.reopen_count, '
        'a.first_seen_at, a.last_seen_at, a.legacy_task_id%s, '
        'p.assignee_role, p.is_action_required AS action_required, '
        'p.severity AS profile_severity '
        'FROM alert_events a '
        'LEFT JOIN alert_type_profiles p '
        'ON p.alert_type = a.alert_type AND p.tenant_id = a.tenant_id'
        + clause +
        ' ORDER BY a.%s %s, a.id %s LIMIT ? OFFSET ?'
    ) % (payload_column, order_by, direction, direction)
    rows = _tenant_scoped_query(ds, sql, params + [int(limit), int(offset)],
                                TABLE)
    items = []
    for row in rows:
        item = {key: row.get(key) for key in _OUTPUT_FIELDS
                if key in row and key != 'label'}
        item['label'] = alert_type_label(row.get('alert_type'))
        item['action_required'] = row.get('action_required')
        item['assignee_role'] = row.get('assignee_role')
        if include_payload:
            item['payload'] = _load_payload(row.get('payload'))
        items.append(item)
    total_rows = _tenant_scoped_query(
        ds, 'SELECT COUNT(1) AS n FROM alert_events a%s' % clause, params,
        TABLE)
    return {'items': items, 'total': int(total_rows[0]['n']) if total_rows else 0}


def find_by_biz(ds, biz_type: str, biz_id: str, *,
                limit: int = 50) -> List[Dict[str, Any]]:
    """按业务对象找告警（§15.4.2 find_by_biz）。"""
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM alert_events WHERE biz_type = ? AND biz_id = ? '
            'ORDER BY last_seen_at DESC, id DESC LIMIT ?',
        [biz_type, str(biz_id), int(limit)], TABLE)
    return rows


def summary_by_type(ds, date_from: Optional[str] = None,
                    date_to: Optional[str] = None) -> List[Dict[str, Any]]:
    """KPI：按 alert_type 汇总（open 数 + 总数；§15.4.2）。"""
    where, params = [], []
    if date_from:
        where.append('last_seen_at >= ?')
        params.append(date_from)
    if date_to:
        where.append('last_seen_at < ?')
        params.append(date_to)
    clause = (' WHERE %s' % ' AND '.join(where)) if where else ''
    return _tenant_scoped_query(
        ds, 'SELECT alert_type, COUNT(1) AS total, '
            "SUM(CASE WHEN status IN ('open', 'acknowledged') THEN 1 ELSE 0 END) "
            'AS open_count FROM alert_events%s GROUP BY alert_type' % clause,
        params, TABLE)


def legacy_task_projection(ds, alert_key: str) -> Optional[Dict[str, Any]]:
    """旧 tasks 只读投影（§15.4.2；仅兼容期使用，1 个版本后随 S5 清理）。

    按 ``tasks.id = alert_key AND task_kind IN (24 值显式清单)`` 读取；
    禁止 ``LIKE 'channel%'`` 前缀匹配。
    """
    if is_blank(alert_key):
        return None
    placeholders = ', '.join('?' for _ in ALERT_TYPE_CODES)
    rows = _tenant_scoped_query(
        ds,
        'SELECT * FROM tasks WHERE id = ? AND task_kind IN (%s)'
        % placeholders,
        [str(alert_key)] + list(ALERT_TYPE_CODES), 'tasks')
    return dict(rows[0]) if rows else None


def summary_by_severity(ds, date_from: Optional[str] = None,
                        date_to: Optional[str] = None) -> List[Dict[str, Any]]:
    """KPI：按 severity 汇总。"""
    where, params = [], []
    if date_from:
        where.append('last_seen_at >= ?')
        params.append(date_from)
    if date_to:
        where.append('last_seen_at < ?')
        params.append(date_to)
    clause = (' WHERE %s' % ' AND '.join(where)) if where else ''
    return _tenant_scoped_query(
        ds, 'SELECT severity, COUNT(1) AS total FROM alert_events%s '
            'GROUP BY severity' % clause, params, TABLE)
