# -*- coding: utf-8 -*-
"""服务验收只读事实（L1）。

`accepted_qty_total` / `requires_customer_signoff` 是跨层共用的只读口径：
  · L3 `work_order_service.resolve` 需要判断是否要求客户签字验收；
  · L4 `service_acceptance_service` 自身按事件汇总已验收数量。
放在 L1 供 L3/L4 同时依赖，避免 L3→L4 越层 import（FR-001）。

本模块只读，不写任何表；事务边界仍由调用方控制。
"""
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import tenant_scoped_query

SCHEDULE_TABLE = 'sales_order_schedules'
EVENT_TABLE = 'service_events'
FULFILLMENT_LINE_TABLE = 'fulfillment_order_lines'
FULFILLMENT_ORDER_TABLE = 'fulfillment_orders'
PROFILE_TABLE = 'fulfillment_source_profiles'

ACCEPT_EVENT_TYPE = 'accept'
CUSTOMER_ACCEPTANCE_KIND = 'customer_acceptance'


def _scoped_row(ds: Any, sql: str, params=()) -> Optional[Dict[str, Any]]:
    rows = list(tenant_scoped_query(ds, sql, params) or [])
    return rows[0] if rows else None


def _scoped_rows(ds: Any, sql: str, params=()) -> list:
    return list(tenant_scoped_query(ds, sql, params) or [])


def accepted_qty_total(ds: Any, schedule_id: Any) -> float:
    """按事件汇总已验收数量（唯一口径；不读 accepted_qty 现值）。"""
    rows = _scoped_rows(
        ds,
        "SELECT COALESCE(SUM(CASE WHEN json_valid(payload) "
        "THEN CAST(json_extract(payload, '$.qty') AS REAL) ELSE 0 END), 0) AS qty "
        "FROM %s WHERE event_type = ? "
        "  AND CASE WHEN json_valid(payload) "
        "           THEN CAST(json_extract(payload, '$.schedule_id') AS INTEGER) END = ? "
        "  AND CASE WHEN json_valid(payload) "
        "           THEN json_extract(payload, '$.kind') END = ?" % EVENT_TABLE,
        (ACCEPT_EVENT_TYPE, schedule_id, CUSTOMER_ACCEPTANCE_KIND))
    return float(rows[0].get('qty') or 0) if rows else 0.0


def requires_customer_signoff(ds: Any, schedule_id: Any) -> bool:
    """判断该服务计划行是否要求客户签字验收（元数据驱动，缺配置 = 不要求）。"""
    schedule = _scoped_row(ds,
                    'SELECT id, line_id FROM %s WHERE id = ?' % SCHEDULE_TABLE,
                    (schedule_id,))
    if not schedule or schedule.get('line_id') is None:
        return False
    line = _scoped_row(
        ds,
        'SELECT id, fulfillment_order_id FROM %s '
        "WHERE order_line_id = ? AND COALESCE(status, '') <> 'cancelled' "
        'ORDER BY id LIMIT 1' % FULFILLMENT_LINE_TABLE,
        (schedule['line_id'],))
    if not line:
        return False
    order = _scoped_row(
        ds,
        'SELECT source_profile_key, source_object_type, execution_channel '
        'FROM %s WHERE id = ?' % FULFILLMENT_ORDER_TABLE,
        (line['fulfillment_order_id'],))
    if not order or order.get('execution_channel') != 'acceptance':
        return False
    profile = None
    if order.get('source_profile_key'):
        profile = _scoped_row(
            ds, 'SELECT acceptance_source FROM %s WHERE profile_key = ?' % PROFILE_TABLE,
            (order['source_profile_key'],))
    if profile is None:
        profile = _scoped_row(
            ds,
            'SELECT acceptance_source FROM %s '
            'WHERE source_object_type = ? AND enabled = 1 '
            '  AND allowed_channels LIKE ? ORDER BY id LIMIT 1' % PROFILE_TABLE,
            (order.get('source_object_type'), '%acceptance%'))
    return bool(profile and profile.get('acceptance_source') == 'customer_signoff')