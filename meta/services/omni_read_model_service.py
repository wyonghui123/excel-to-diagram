# -*- coding: utf-8 -*-
"""全渠道统一只读读模型（omni_order_view / 异常中心，C3-T1）。

口径：
  · 唯一订单/异常读模型查询入口，禁止业务服务另写副本 SQL（G-GEN-6）；
  · 只读可重建：本模块不含任何写语句，投影全部由事实表派生；
  · 字段来源可追溯：:meth:`sources` 给出投影字段 → 事实表.列；
  · 租户隔离/店铺范围（``allowed_shop_ids``）显式过滤。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.sql_predicates import in_clause
from meta.services.alert_event_read_model import worklist as alert_event_worklist
from meta.services.omni_common import (
    as_float, as_int, loads_json, rows, table_has_column, tenant_clause,
)

ORDER_VIEW_FIELD_SOURCES: Dict[str, str] = {
    'sales_order_id': 'sales_orders.id',
    'order_no': 'sales_orders.order_no',
    'status': 'sales_orders.status',
    'fulfillment_status': 'sales_orders.fulfillment_status',
    'order_source': 'sales_orders.order_source',
    'source_order_no': 'sales_orders.source_order_no',
    'gross_amount': 'sales_orders.gross_amount',
    'channel': 'sales_orders.channel',
    'ext_id': 'channel_order_exts.id',
    'shop_id': 'channel_order_exts.shop_id',
    'external_status': 'channel_order_exts.external_status',
    'buyer_nickname': 'channel_order_exts.buyer_nickname',
    'receiver_name_mask': 'channel_order_exts.receiver_name_mask',
    'receiver_phone_mask': 'channel_order_exts.receiver_phone_mask',
    'ship_deadline_at': 'channel_order_exts.ship_deadline_at',
    'is_pre_sale': 'channel_order_exts.is_pre_sale',
    'after_sale_count': 'cases(source_object_type=sales_order)',
}

UNIFIED_ORDER_VIEW_FIELD_SOURCES: Dict[str, str] = {
    'view_id': 'computed(sales_order:{id}|retail_tx:{id})',
    'source_type': 'computed(sales_orders.channel+channel_order_exts.shop_id|retail_transactions.store_id)',
    'source_channel': 'sales_orders.channel|retail_transactions.channel',
    'external_order_no': 'channel_order_exts.external_order_no|sales_orders.source_order_no|retail_transactions.external_order_ref',
    'internal_order_no': 'sales_orders.order_no|retail_transactions.receipt_no',
    'after_sale_status': 'cases.status|retail_returns.status',
    'amounts': 'sales_orders.net_amount,gross_amount|retail_transactions.net_amount,paid_amount,gross_amount,discount_amount|audit_logs(after_sale_refund_requested).new_value.amount|retail_returns.refund_total',
    'fulfillment_locations': 'fulfillment_order_lines.location_id|fulfillment_pickups.pickup_location_id|retail_transactions.store_id',
    'pickup': 'fulfillment_pickups.pickup_code/status/pickup_expires_at',
    'member_ref': 'retail_transactions.member_ref',
    'business_date': 'sales_orders.order_date|sales_orders.confirmed_date|retail_transactions.business_date|retail_transactions.occurred_at',
    'updated_at': 'sales_orders.updated_at|channel_order_exts.updated_at|fulfillment_orders.status|retail_transactions.occurred_at',
    'sales_order_id': 'sales_orders.id',
    'retail_transaction_id': 'retail_transactions.id',
    'store_id': 'retail_transactions.store_id',
    'shop_id': 'channel_order_exts.shop_id',
    'status': 'sales_orders.status|retail_transactions.status',
    'fulfillment_status': 'sales_orders.fulfillment_status|fulfillment_orders.status|retail_transactions.status',
}

CUSTOMER_VIEW_FIELD_SOURCES: Dict[str, str] = {
    'member_id': 'member_accounts.id',
    'member_no': 'member_accounts.member_no',
    'name': 'parties.name',
    'status': 'member_accounts.status',
    'phone_mask': 'mask(member_accounts.primary_phone)',
    'tier_id': 'member_accounts.tier_id',
    'tier_code': 'member_tiers.tier_code',
    'tier_name': 'member_tiers.name',
    'tier_rank': 'member_tiers.rank',
    'points_balance': 'member_accounts.points_balance',
    'growth_total': 'member_accounts.growth_total',
    'identity_count': 'member_identities(member_id)',
    'order_count': 'retail_transactions.member_ref|sales_orders.member_ref(若落列)',
    'order_amount': 'retail_transactions.paid_amount/net_amount/gross_amount|sales_orders.net_amount/gross_amount',
    'last_order_at': 'retail_transactions.occurred_at/business_date|sales_orders.order_date',
    'register_channel': 'member_accounts.register_channel',
    'register_at': 'member_accounts.register_at',
    'merged_into_member_id': 'member_accounts.merged_into_member_id',
    'updated_at': 'member_accounts.updated_at|member_accounts.created_at',
}

STORE_PERFORMANCE_FIELD_SOURCES: Dict[str, str] = {
    'location_id': 'fulfillment_order_lines.location_id|fulfillment_pickups.pickup_location_id',
    'orders_total': 'fulfillment_orders.id(distinct by location)',
    'orders_fulfilled': "fulfillment_orders.status in ('completed','delivered','shipped','picked_up')",
    'orders_pending': 'fulfillment_orders.status not fulfilled/cancelled',
    'pickups_total': 'fulfillment_pickups.pickup_location_id',
    'pickups_completed': "fulfillment_pickups.status='completed'",
    'pickups_expired': "fulfillment_pickups.status='expired'",
    'no_show_rate': 'pickups_expired/(pickups_completed+pickups_expired)',
    'fulfillment_rate': 'orders_fulfilled/orders_total',
    'pos_transactions_total': 'retail_transactions.store_id(非 voided)',
}


def _money(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _mask_phone_value(value: Any) -> str:
    raw = str(value or '').strip().replace(' ', '').replace('-', '')
    if raw.startswith('+86'):
        raw = raw[3:]
    elif raw.startswith('86') and len(raw) == 13:
        raw = raw[2:]
    if len(raw) >= 7:
        return raw[:3] + '****' + raw[-4:]
    return '****' if raw else ''


def _case_status_summary(statuses: List[Any]) -> str:
    cleaned = [str(item or '').strip().lower() for item in statuses
               if str(item or '').strip()]
    if not cleaned:
        return 'none'
    resolved = ('resolved', 'closed', 'completed', 'refunded', 'done')
    active = ('rejected', 'cancelled', 'canceled')
    effective = [item for item in cleaned if item not in active]
    if not effective:
        return 'none'
    if all(item in resolved for item in effective):
        return 'resolved'
    return 'in_progress'

_SALES_ORDER_COLUMNS = (
    ('sales_order_id', 'id'), ('order_no', 'order_no'),
    ('status', 'status'), ('fulfillment_status', 'fulfillment_status'),
    ('order_source', 'order_source'), ('source_order_no', 'source_order_no'),
    ('gross_amount', 'gross_amount'), ('channel', 'channel'),
)
_EXT_COLUMNS = (
    ('ext_id', 'id'), ('shop_id', 'shop_id'),
    ('external_status', 'external_status'),
    ('buyer_nickname', 'buyer_nickname'),
    ('receiver_name_mask', 'receiver_name_mask'),
    ('receiver_phone_mask', 'receiver_phone_mask'),
    ('ship_deadline_at', 'ship_deadline_at'),
    ('is_pre_sale', 'is_pre_sale'),
)


def _select_columns(data_source: Any, table: str, alias: str,
                    columns) -> List[str]:
    parts = []
    for out_name, column in columns:
        if table_has_column(data_source, table, column):
            parts.append('%s.%s AS %s' % (alias, column, out_name))
        else:
            parts.append('NULL AS %s' % out_name)
    return parts


class OmniReadModelService:
    """只读读模型服务（订单投影 / 异常队列统一）。"""

    READ_ONLY = True

    def __init__(self, data_source):
        self.ds = data_source

    @classmethod
    def sources(cls) -> Dict[str, str]:
        """订单投影字段来源映射（字段 → 事实对象/列，含统一视图字段）。"""
        return {**ORDER_VIEW_FIELD_SOURCES, **UNIFIED_ORDER_VIEW_FIELD_SOURCES}

    @classmethod
    def customer_sources(cls) -> Dict[str, str]:
        return dict(CUSTOMER_VIEW_FIELD_SOURCES)

    @classmethod
    def store_performance_sources(cls) -> Dict[str, str]:
        return dict(STORE_PERFORMANCE_FIELD_SOURCES)

    # ------------------------------------------------------------------ 订单
    def orders(self, shop_id: Optional[int] = None, limit: int = 100,
               channel: Optional[str] = None,
               allowed_shop_ids: Optional[List[int]] = None
               ) -> List[Dict[str, Any]]:
        """统一订单投影（omni_order_view）：sales_orders + ext + 售后投影。"""
        if not table_has_column(self.ds, 'sales_orders', 'id'):
            return []
        has_ext = table_has_column(self.ds, 'channel_order_exts', 'id')
        if (shop_id or allowed_shop_ids is not None) and not has_ext:
            return []
        allowed = None
        if allowed_shop_ids is not None:
            allowed = [as_int(x) for x in allowed_shop_ids if as_int(x)]
            if not allowed:
                return []
        select_parts = _select_columns(
            self.ds, 'sales_orders', 'o', _SALES_ORDER_COLUMNS)
        join_sql = ''
        if has_ext:
            join_sql = (' LEFT JOIN channel_order_exts e '
                        'ON e.sales_order_id = o.id')
            select_parts.extend(_select_columns(
                self.ds, 'channel_order_exts', 'e', _EXT_COLUMNS))
        else:
            select_parts.extend('NULL AS %s' % name
                                for name, _col in _EXT_COLUMNS)
        sql = 'SELECT %s FROM sales_orders o%s WHERE 1 = 1' % (
            ', '.join(select_parts), join_sql)
        params: List[Any] = []
        clause, clause_params = tenant_clause(
            self.ds, 'sales_orders', alias='o')
        sql += clause
        params.extend(clause_params)
        if channel:
            sql += ' AND o.channel = ?'
            params.append(str(channel))
        if shop_id:
            sql += ' AND e.shop_id = ?'
            params.append(as_int(shop_id))
        if allowed is not None:
            sql += ' AND ' + in_clause('e.shop_id', allowed)
            params.extend(allowed)
        sql += ' ORDER BY o.id DESC LIMIT ?'
        params.append(max(as_int(limit, 100), 1))
        items = [dict(row) for row in rows(self.ds, sql, params)]
        self._attach_after_sale_count(items)
        return items

    def _attach_after_sale_count(self, items: List[Dict[str, Any]]) -> None:
        if not items:
            return
        if not table_has_column(self.ds, 'cases', 'source_object_type'):
            for item in items:
                item['after_sale_count'] = 0
            return
        order_ids = [as_int(item.get('sales_order_id')) for item in items]
        order_ids = [oid for oid in order_ids if oid]
        counts: Dict[int, int] = {}
        if order_ids and table_has_column(self.ds, 'cases', 'source_object_id'):
            sql = (
                "SELECT source_object_id, COUNT(*) AS n FROM cases "
                "WHERE source_object_type = 'sales_order' AND "
                + in_clause('source_object_id', order_ids)
                + ' GROUP BY source_object_id')
            for row in rows(self.ds, sql, order_ids):
                counts[as_int(row.get('source_object_id'))] = as_int(
                    row.get('n'))
        for item in items:
            item['after_sale_count'] = counts.get(
                as_int(item.get('sales_order_id')), 0)

    # ------------------------------------------------------------------ 异常
    def exceptions(self, shop_id: Optional[int] = None, limit: int = 100,
                   allowed_shop_ids: Optional[List[int]] = None,
                   include_tasks: bool = True) -> List[Dict[str, Any]]:
        """异常中心读模型：raw rejected / 入站 failed + 告警事件（去重统一）。"""
        allowed = None
        if allowed_shop_ids is not None:
            allowed = [as_int(x) for x in allowed_shop_ids if as_int(x)]
            if not allowed:
                return []
        limit = max(as_int(limit, 100), 1)
        items: List[Dict[str, Any]] = []
        shop_by_biz: Dict[str, Optional[int]] = {}
        seen_biz = set()

        if table_has_column(self.ds, 'channel_order_raws', 'id'):
            sql = ("SELECT * FROM channel_order_raws WHERE parse_status = "
                   "'rejected' AND sales_order_id IS NULL")
            params: List[Any] = []
            clause, clause_params = tenant_clause(
                self.ds, 'channel_order_raws')
            sql += clause
            params.extend(clause_params)
            sql = self._append_scope(sql, params, shop_id, allowed)
            sql += ' ORDER BY fetched_at DESC LIMIT ?'
            params.append(limit)
            for row in rows(self.ds, sql, params):
                items.append({
                    'source': 'channel_order_raw', 'id': row.get('id'),
                    'shop_id': row.get('shop_id'),
                    'biz_no': row.get('external_order_no'),
                    'error_code': row.get('error_code'),
                    'error_message': row.get('error_message'),
                    'occurred_at': row.get('fetched_at'),
                    'retry_count': row.get('retry_count'),
                })
                raw_id = str(as_int(row.get('id')))
                shop_by_biz['raw:%s' % raw_id] = as_int(row.get('shop_id'))
                seen_biz.add(raw_id)

        if table_has_column(self.ds, 'channel_inbound_events', 'id'):
            sql = ("SELECT * FROM channel_inbound_events WHERE status = "
                   "'failed'")
            params = []
            clause, clause_params = tenant_clause(
                self.ds, 'channel_inbound_events')
            sql += clause
            params.extend(clause_params)
            sql = self._append_scope(sql, params, shop_id, allowed)
            sql += ' ORDER BY received_at DESC LIMIT ?'
            params.append(limit)
            for row in rows(self.ds, sql, params):
                items.append({
                    'source': 'channel_inbound_event', 'id': row.get('id'),
                    'shop_id': row.get('shop_id'),
                    'biz_no': row.get('external_event_id'),
                    'error_code': 'EVENT_PROCESS_FAILED',
                    'error_message': row.get('error_message'),
                    'occurred_at': row.get('received_at'),
                    'retry_count': row.get('retry_count'),
                })
                event_id = str(as_int(row.get('id')))
                shop_by_biz['event:%s' % event_id] = as_int(
                    row.get('shop_id'))
                seen_biz.add(event_id)

        if include_tasks:
            items.extend(self._task_exceptions(
                shop_id, allowed, limit, shop_by_biz, seen_biz))
        items.sort(key=lambda item: str(item.get('occurred_at') or ''),
                   reverse=True)
        return items[:limit]

    @staticmethod
    def _append_scope(sql: str, params: List[Any], shop_id: Optional[int],
                      allowed: Optional[List[int]]) -> str:
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        if allowed is not None:
            sql += ' AND ' + in_clause('shop_id', allowed)
            params.extend(allowed)
        return sql

    def _task_exceptions(self, shop_id: Optional[int],
                         allowed: Optional[List[int]], limit: int,
                         shop_by_biz: Dict[str, Optional[int]],
                         seen_biz: set) -> List[Dict[str, Any]]:
        """告警事件异常队列（S4 切 AlertEventReadModel，不再直读 tasks）。

        旧告警类 tasks 行已由 v695 回填为 alert_events；兼容期经
        ``legacy_task_projection`` 单条投影（不参与本队列扫描）。
        """
        if not table_has_column(self.ds, 'alert_events', 'id'):
            return []
        try:
            found = alert_event_worklist(
                self.ds, None, order_by='last_seen_at', desc=True,
                limit=limit, include_payload=True)
        except Exception:  # noqa: BLE001 - 精简夹具缺 profile 表时降级为空集
            return []
        result: List[Dict[str, Any]] = []
        for event in found.get('items') or []:
            payload = event.get('payload') or {}
            if not isinstance(payload, dict):
                payload = {}
            legacy_inputs = payload.get('legacy_inputs')
            if isinstance(legacy_inputs, dict):
                merged = dict(legacy_inputs)
                for key, value in payload.items():
                    if key != 'legacy_inputs':
                        merged[key] = value
                payload = merged
            alert_type = event.get('alert_type')
            biz_type = event.get('biz_type') or payload.get('biz_type') \
                or 'ecommerce'
            biz_id = event.get('biz_id')
            if biz_id in (None, ''):
                biz_id = payload.get('biz_id')
            # 与 legacy 投影去重：raw/event 已有条目时不再重复出告警条目
            if biz_id is not None and str(biz_id) in seen_biz:
                continue
            resolved_shop = payload.get('shop_id')
            if resolved_shop in (None, ''):
                resolved_shop = shop_by_biz.get('raw:%s' % biz_id)
                if resolved_shop is None:
                    resolved_shop = shop_by_biz.get('event:%s' % biz_id)
            resolved_shop = (as_int(resolved_shop)
                             if resolved_shop not in (None, '') else None)
            if shop_id and resolved_shop != as_int(shop_id):
                continue
            if allowed is not None and resolved_shop not in allowed:
                continue
            title = event.get('title')
            description = payload.get('description') or title
            task_id = event.get('legacy_task_id') or event.get('alert_key')
            result.append({
                'source': 'alert_event', 'id': event.get('id'),
                'alert_event_id': event.get('id'), 'task_id': task_id,
                'code': event.get('alert_key') or task_id,
                'title': title,
                'description': description,
                'alert_type': alert_type, 'task_kind': alert_type,
                'label': event.get('label'),
                'severity': event.get('severity'),
                'status': event.get('status'),
                'priority': payload.get('legacy_priority'),
                'biz_type': biz_type, 'biz_id': biz_id,
                'shop_id': resolved_shop,
                'error_code': payload.get('reason_code') or alert_type
                or 'ALERT_EVENT',
                'error_message': description,
                'occurred_at': event.get('first_seen_at'),
                'occurrences': event.get('occurrences'),
                'reopen_count': event.get('reopen_count'),
                'last_seen_at': event.get('last_seen_at'),
                'retry_count': None,
            })
        return result

    # ------------------------------------------------------------ 路由决策归因
    def routing_decision_attributions(
            self, limit: int = 100,
            trace_key: Optional[str] = None) -> List[Dict[str, Any]]:
        """只读投影 rule_hit_logs(route).action_result 的决策归因。

        历史日志缺失 ``decision_cost_gap`` / ``excluded_best`` /
        ``policy_reason`` 时按缺失（None）处理，不回填、不写库。
        """
        if not table_has_column(self.ds, 'rule_hit_logs', 'action_result'):
            return []
        sql = ("SELECT * FROM rule_hit_logs WHERE rule_type = 'route'")
        params: List[Any] = []
        if trace_key:
            sql += ' AND trace_key = ?'
            params.append(str(trace_key))
        clause, clause_params = tenant_clause(self.ds, 'rule_hit_logs')
        sql += clause
        params.extend(clause_params)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(max(as_int(limit, 100), 1))
        items: List[Dict[str, Any]] = []
        for row in rows(self.ds, sql, params):
            payload = loads_json(row.get('action_result'), {}) or {}
            if not isinstance(payload, dict):
                payload = {}
            gap = payload.get('decision_cost_gap')
            items.append({
                'rule_hit_log_id': as_int(row.get('id')),
                'trace_key': row.get('trace_key'),
                'outcome': row.get('outcome'),
                'decided_at': row.get('decided_at'),
                'selected_location_id': payload.get('selected_location_id'),
                'excluded_best': payload.get('excluded_best'),
                'decision_cost_gap': gap if isinstance(gap, dict) else None,
                'policy_reason': payload.get('policy_reason'),
                'candidates': payload.get('candidates') or [],
            })
        return items

    def routing_decision_kpi(self, limit: int = 500) -> Dict[str, Any]:
        """路由决策成本差 KPI（只读投影；缺失历史不回填）。"""
        items = self.routing_decision_attributions(limit=limit)
        gaps: List[float] = []
        missing = 0
        for item in items:
            gap = item.get('decision_cost_gap')
            if isinstance(gap, dict) and gap.get('amount') is not None:
                gaps.append(as_float(gap.get('amount')))
            else:
                missing += 1
        return {
            'total': len(items),
            'with_gap': len(gaps),
            'missing_gap': missing,
            'avg_decision_cost_gap': (
                round(sum(gaps) / len(gaps), 4) if gaps else None),
            'total_decision_cost_gap': round(sum(gaps), 4),
            'currency': 'CNY',
            'items': items,
        }

    # ---------------------------------------------------------------- case 360
    def case_360(self, sales_order_id: Optional[int] = None,
                 case_id: Optional[int] = None,
                 allowed_shop_ids: Optional[List[int]] = None,
                 event_limit: int = 100) -> Dict[str, Any]:
        """客服 case 360 只读聚合：订单 + 工单 + 平台售后 + 履约 + 退款 + 事件。

        可重建：全部字段由事实表查询派生；支持 ``allowed_shop_ids`` 店铺范围。
        """
        result: Dict[str, Any] = {
            'sales_order_id': None, 'shop_id': None,
            'order': None, 'lines': [], 'cases': [],
            'after_sales': [], 'fulfillments': [], 'refunds': [],
            'events': [],
        }
        allowed = None
        if allowed_shop_ids is not None:
            allowed = [as_int(x) for x in allowed_shop_ids if as_int(x)]
            if not allowed:
                return result
        order_id = as_int(sales_order_id) or None
        case_rows: List[Dict[str, Any]] = []
        if case_id:
            if not table_has_column(self.ds, 'cases', 'id'):
                return result
            found_case = rows(self.ds, 'SELECT * FROM cases WHERE id = ?',
                              [as_int(case_id)])
            if not found_case:
                return result
            case_rows = [dict(found_case[0])]
            if not order_id and str(
                    found_case[0].get('source_object_type') or '') \
                    == 'sales_order':
                order_id = as_int(
                    found_case[0].get('source_object_id')) or None
        if not order_id:
            result['cases'] = case_rows
            return result
        result['sales_order_id'] = order_id
        shop_id = None
        if table_has_column(self.ds, 'channel_order_exts', 'sales_order_id'):
            ext = rows(
                self.ds,
                'SELECT shop_id FROM channel_order_exts '
                'WHERE sales_order_id = ? LIMIT 1', [order_id])
            if ext:
                shop_id = as_int(ext[0].get('shop_id')) or None
        result['shop_id'] = shop_id
        if allowed is not None and shop_id not in allowed:
            return result
        if table_has_column(self.ds, 'sales_orders', 'id'):
            found_order = rows(
                self.ds, 'SELECT * FROM sales_orders WHERE id = ?',
                [order_id])
            if found_order:
                result['order'] = dict(found_order[0])
        if table_has_column(self.ds, 'sales_order_lines', 'order_id'):
            result['lines'] = [dict(row) for row in rows(
                self.ds,
                'SELECT * FROM sales_order_lines WHERE order_id = ? '
                'ORDER BY id', [order_id])]
        if table_has_column(self.ds, 'cases', 'source_object_id'):
            if not case_rows:
                case_rows = [dict(row) for row in rows(
                    self.ds,
                    "SELECT * FROM cases WHERE source_object_type = "
                    "'sales_order' AND source_object_id = ? ORDER BY id",
                    [str(order_id)])]
            result['cases'] = case_rows
        case_ids = [as_int(item.get('id')) for item in case_rows
                    if as_int(item.get('id'))]
        result['after_sales'] = self._case360_after_sales(order_id)
        result['fulfillments'] = self._case360_fulfillments(order_id)
        result['refunds'] = self._case360_refunds(case_ids)
        result['events'] = self._case360_events(
            order_id, case_ids, max(as_int(event_limit, 100), 1))
        return result

    def _case360_after_sales(self, order_id: int) -> List[Dict[str, Any]]:
        for table in ('channel_after_sales', 'channel_after_sale'):
            if not table_has_column(self.ds, table, 'id'):
                continue
            for column in ('sales_order_id', 'order_id',
                           'source_order_id'):
                if not table_has_column(self.ds, table, column):
                    continue
                clause, clause_params = tenant_clause(self.ds, table)
                sql = ('SELECT * FROM %s WHERE %s = ?%s ORDER BY id'
                       % (table, column, clause))
                params = [order_id] + list(clause_params)
                return [dict(row) for row in rows(self.ds, sql, params)]
        return []

    def _case360_fulfillments(self, order_id: int) -> List[Dict[str, Any]]:
        column = None
        for candidate in ('sales_order_id', 'order_id'):
            if table_has_column(self.ds, 'fulfillment_orders', candidate):
                column = candidate
                break
        if not column:
            return []
        clause, clause_params = tenant_clause(self.ds, 'fulfillment_orders')
        sql = ('SELECT * FROM fulfillment_orders WHERE %s = ?%s '
               'ORDER BY id' % (column, clause))
        params = [order_id] + list(clause_params)
        found = [dict(row) for row in rows(self.ds, sql, params)]
        if not found or not table_has_column(
                self.ds, 'fulfillment_order_lines', 'fulfillment_order_id'):
            return found
        fo_ids = [as_int(item.get('id')) for item in found
                  if as_int(item.get('id'))]
        lines_by_fo: Dict[int, List[Dict[str, Any]]] = {}
        if fo_ids:
            line_sql = ('SELECT * FROM fulfillment_order_lines WHERE '
                        + in_clause('fulfillment_order_id', fo_ids)
                        + ' ORDER BY id')
            for line in rows(self.ds, line_sql, fo_ids):
                fo_id = as_int(line.get('fulfillment_order_id'))
                lines_by_fo.setdefault(fo_id, []).append(dict(line))
        for item in found:
            item['lines'] = lines_by_fo.get(as_int(item.get('id')), [])
        return found

    def _case360_refunds(self, case_ids: List[int]) -> List[Dict[str, Any]]:
        if not case_ids or not table_has_column(
                self.ds, 'audit_logs', 'action'):
            return []
        sql = ("SELECT * FROM audit_logs WHERE object_type = 'case' AND "
               "action = 'after_sale_refund_requested' AND "
               + in_clause('object_id', case_ids)
               + ' ORDER BY id')
        refunds: List[Dict[str, Any]] = []
        for row in rows(self.ds, sql, case_ids):
            payload = loads_json(row.get('new_value'), {})
            if not isinstance(payload, dict):
                payload = {}
            refunds.append({
                'audit_id': row.get('id'),
                'case_id': as_int(row.get('object_id')),
                'refund_seq': payload.get('refund_seq')
                or row.get('field_name'),
                'amount': payload.get('amount'),
                'mode': payload.get('mode')
                or payload.get('refund_mode'),
                'channel': payload.get('channel')
                or payload.get('refund_channel'),
                'status': payload.get('status'),
                'at': row.get('created_at'),
            })
        return refunds

    def _case360_events(self, order_id: int, case_ids: List[int],
                        limit: int) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'audit_logs', 'action'):
            return []
        clauses = ["(object_type = 'sales_order' AND object_id = ?)"]
        params: List[Any] = [order_id]
        if case_ids:
            clauses.append(
                "(object_type = 'case' AND "
                + in_clause('object_id', case_ids) + ')')
            params.extend(case_ids)
        sql = ('SELECT * FROM audit_logs WHERE (%s) ORDER BY id DESC LIMIT ?'
               % ' OR '.join(clauses))
        params.append(limit)
        found = list(rows(self.ds, sql, params))
        found.reverse()
        events: List[Dict[str, Any]] = []
        for row in found:
            events.append({
                'id': row.get('id'),
                'object_type': row.get('object_type'),
                'object_id': as_int(row.get('object_id')),
                'action': row.get('action'),
                'actor': row.get('created_by'),
                'new_value': loads_json(row.get('new_value'), None),
                'extra': loads_json(row.get('extra_data'), None),
                'at': row.get('created_at'),
            })
        return events

    # ------------------------------------------------------------ 统一订单视图
    def order_view(self, shop_id: Optional[int] = None,
                   store_id: Optional[int] = None,
                   location_id: Optional[int] = None,
                   channel: Optional[str] = None,
                   source_type: Optional[str] = None,
                   member_ref: Optional[str] = None,
                   keyword: Optional[str] = None,
                   status: Optional[str] = None,
                   limit: int = 100,
                   allowed_shop_ids: Optional[List[int]] = None,
                   allowed_location_ids: Optional[List[int]] = None
                   ) -> List[Dict[str, Any]]:
        """统一订单视图：sales_orders（含退换/履约/售后）+ POS 零售流水。

        只读投影；``view_id`` 约定 ``sales_order:{id}`` / ``retail_tx:{id}``。
        """
        limit = max(as_int(limit, 100), 1)
        scope_shop = shop_id
        if allowed_shop_ids is not None:
            allowed = [as_int(x) for x in allowed_shop_ids if as_int(x)]
            if not allowed:
                return []
        else:
            allowed = None
        items = self._order_view_sales_orders(
            shop_id=scope_shop, channel=channel, member_ref=member_ref,
            keyword=keyword, status=status, allowed_shop_ids=allowed)
        if scope_shop is None:
            items.extend(self._order_view_pos(
                store_id=store_id, location_id=location_id, channel=channel,
                member_ref=member_ref, keyword=keyword, status=status,
                allowed_shop_ids=allowed,
                allowed_location_ids=allowed_location_ids))
        if source_type:
            items = [item for item in items
                     if item.get('source_type') == source_type]
        if location_id:
            target = as_int(location_id)
            items = [item for item in items
                     if target in (item.get('fulfillment_locations') or [])]
        if allowed_location_ids is not None:
            loc_allowed = [as_int(x) for x in allowed_location_ids if as_int(x)]
            items = [item for item in items
                     if any(loc in loc_allowed
                            for loc in (item.get('fulfillment_locations') or []))]
        items.sort(key=lambda item: (str(item.get('updated_at') or ''),
                                     str(item.get('view_id') or '')),
                   reverse=True)
        return items[:limit]

    def _order_view_sales_orders(self, shop_id=None, channel=None,
                                 member_ref=None, keyword=None, status=None,
                                 allowed_shop_ids=None) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'sales_orders', 'id'):
            return []
        has_ext = (table_has_column(self.ds, 'channel_order_exts',
                                    'sales_order_id')
                   and table_has_column(self.ds, 'channel_order_exts',
                                        'shop_id'))
        if (shop_id or allowed_shop_ids is not None) and not has_ext:
            return []
        if member_ref and not table_has_column(
                self.ds, 'sales_orders', 'member_ref'):
            return []
        has_member_col = table_has_column(
            self.ds, 'sales_orders', 'member_ref')
        select_parts = _select_columns(self.ds, 'sales_orders', 'o', (
            ('sales_order_id', 'id'), ('order_no', 'order_no'),
            ('status', 'status'), ('fulfillment_status', 'fulfillment_status'),
            ('channel', 'channel'), ('order_source', 'order_source'),
            ('source_order_no', 'source_order_no'),
            ('gross_amount', 'gross_amount'), ('net_amount', 'net_amount'),
            ('order_date', 'order_date'), ('created_at', 'created_at'),
            ('updated_at', 'updated_at'),
            ('member_ref', 'member_ref'),
        ))
        join_sql = ''
        if has_ext:
            join_sql = ' LEFT JOIN channel_order_exts e ON e.sales_order_id = o.id'
            select_parts.extend(_select_columns(self.ds, 'channel_order_exts',
                                                'e', (
                ('shop_id', 'shop_id'),
                ('external_order_no', 'external_order_no'),
                ('external_status', 'external_status'),
                ('ship_deadline_at', 'ship_deadline_at'),
                ('ext_updated_at', 'updated_at'),
            )))
        else:
            select_parts.extend(
                'NULL AS %s' % name for name in (
                    'shop_id', 'external_order_no', 'external_status',
                    'ship_deadline_at', 'ext_updated_at'))
        sql = 'SELECT %s FROM sales_orders o%s WHERE 1 = 1' % (
            ', '.join(select_parts), join_sql)
        params: List[Any] = []
        clause, clause_params = tenant_clause(
            self.ds, 'sales_orders', alias='o')
        sql += clause
        params.extend(clause_params)
        if channel:
            sql += ' AND o.channel = ?'
            params.append(str(channel))
        if shop_id:
            sql += ' AND e.shop_id = ?'
            params.append(as_int(shop_id))
        if allowed_shop_ids is not None:
            if not allowed_shop_ids:
                return []
            sql += ' AND ' + in_clause('e.shop_id', allowed_shop_ids)
            params.extend(allowed_shop_ids)
        if status:
            sql += ' AND o.status = ?'
            params.append(str(status))
        if member_ref:
            sql += ' AND o.member_ref = ?'
            params.append(str(member_ref))
        if keyword:
            like = '%%%s%%' % str(keyword)
            sql += (' AND (o.order_no LIKE ? OR o.source_order_no LIKE ?'
                    ' OR e.external_order_no LIKE ?)')
            params.extend([like, like, like])
        sql += ' ORDER BY o.id DESC'
        rows_found = rows(self.ds, sql, params)
        if not rows_found:
            return []
        order_ids = [as_int(row.get('sales_order_id')) for row in rows_found
                     if as_int(row.get('sales_order_id'))]
        fulfillment = self._order_view_fulfillment(order_ids)
        after_sale = self._order_view_after_sale(order_ids)
        items: List[Dict[str, Any]] = []
        for row in rows_found:
            order_id = as_int(row.get('sales_order_id'))
            ext_shop_id = as_int(row.get('shop_id')) or None
            source_channel = str(
                row.get('channel') or row.get('order_source') or 'internal')
            source_type = ('platform_order'
                           if str(row.get('channel') or '') == 'ecommerce'
                           and ext_shop_id else 'own_order')
            external_no = row.get('external_order_no')
            if not external_no and str(row.get('channel') or '') == 'ecommerce':
                external_no = row.get('source_order_no')
            if not external_no:
                external_no = row.get('source_order_no')
            net_amount = row.get('net_amount')
            if net_amount is None:
                net_amount = row.get('gross_amount')
            payable = _money(net_amount)
            fu = fulfillment.get(order_id) or {}
            as_map = after_sale.get(order_id) or {}
            paid = payable
            refunded = _money(as_map.get('refunded'))
            fulfillment_status = row.get('fulfillment_status')
            latest_status = fu.get('latest_status')
            if (not fulfillment_status
                    or str(fulfillment_status) == 'not_started') \
                    and latest_status:
                fulfillment_status = latest_status
            business_date = _date_text(row.get('order_date')
                                       or row.get('created_at'))
            updated_at = _latest_text(
                row.get('updated_at'), row.get('ext_updated_at'),
                fu.get('updated_at'))
            items.append({
                'view_id': 'sales_order:%s' % order_id,
                'source_type': source_type,
                'source_channel': source_channel,
                'external_order_no': external_no,
                'internal_order_no': row.get('order_no'),
                'after_sale_status': as_map.get('status') or 'none',
                'amounts': {
                    'payable': payable,
                    'paid': paid,
                    'refunded': refunded,
                },
                'fulfillment_locations': fu.get('locations') or [],
                'pickup': fu.get('pickup') or _empty_pickup(),
                'member_ref': (row.get('member_ref')
                               if has_member_col else None),
                'business_date': business_date,
                'updated_at': updated_at,
                'sales_order_id': order_id,
                'retail_transaction_id': None,
                'store_id': None,
                'shop_id': ext_shop_id,
                'status': row.get('status'),
                'fulfillment_status': fulfillment_status,
            })
        return items

    def _order_view_pos(self, store_id=None, location_id=None, channel=None,
                        member_ref=None, keyword=None, status=None,
                        allowed_shop_ids=None,
                        allowed_location_ids=None) -> List[Dict[str, Any]]:
        if not table_has_column(self.ds, 'retail_transactions', 'id'):
            return []
        if allowed_shop_ids is not None and allowed_location_ids is None:
            return []
        if allowed_location_ids is not None:
            loc_allowed = [as_int(x) for x in allowed_location_ids if as_int(x)]
            if not loc_allowed:
                return []
        else:
            loc_allowed = None
        select_parts = _select_columns(self.ds, 'retail_transactions', 't', (
            ('retail_transaction_id', 'id'), ('store_id', 'store_id'),
            ('business_date', 'business_date'),
            ('receipt_no', 'receipt_no'), ('occurred_at', 'occurred_at'),
            ('channel', 'channel'),
            ('external_order_ref', 'external_order_ref'),
            ('gross_amount', 'gross_amount'),
            ('discount_amount', 'discount_amount'),
            ('net_amount', 'net_amount'), ('paid_amount', 'paid_amount'),
            ('member_ref', 'member_ref'), ('status', 'status'),
        ))
        sql = 'SELECT %s FROM retail_transactions t WHERE 1 = 1' % ', '.join(
            select_parts)
        params: List[Any] = []
        clause, clause_params = tenant_clause(
            self.ds, 'retail_transactions', alias='t')
        sql += clause
        params.extend(clause_params)
        if store_id:
            sql += ' AND t.store_id = ?'
            params.append(as_int(store_id))
        if location_id:
            sql += ' AND t.store_id = ?'
            params.append(as_int(location_id))
        if channel:
            sql += ' AND t.channel = ?'
            params.append(str(channel))
        if member_ref:
            sql += ' AND t.member_ref = ?'
            params.append(str(member_ref))
        if status:
            sql += ' AND t.status = ?'
            params.append(str(status))
        if keyword:
            like = '%%%s%%' % str(keyword)
            sql += (' AND (t.receipt_no LIKE ? OR t.external_order_ref LIKE ?'
                    ' OR t.member_ref LIKE ?)')
            params.extend([like, like, like])
        if loc_allowed is not None:
            sql += ' AND ' + in_clause('t.store_id', loc_allowed)
            params.extend(loc_allowed)
        sql += ' ORDER BY t.id DESC'
        tx_rows = rows(self.ds, sql, params)
        if not tx_rows:
            return []
        tx_ids = [as_int(row.get('retail_transaction_id')) for row in tx_rows
                  if as_int(row.get('retail_transaction_id'))]
        returns_map = self._order_view_pos_returns(tx_ids)
        items: List[Dict[str, Any]] = []
        for row in tx_rows:
            tx_id = as_int(row.get('retail_transaction_id'))
            ret = returns_map.get(tx_id) or {}
            gross = _money(row.get('gross_amount'))
            discount = _money(row.get('discount_amount'))
            net_amount = row.get('net_amount')
            if net_amount is None:
                net_amount = gross - discount
            payable = _money(net_amount)
            paid = (row.get('paid_amount')
                    if row.get('paid_amount') is not None else payable)
            tx_status = str(row.get('status') or 'posted')
            if tx_status == 'posted':
                fulfillment_status = 'completed'
            elif tx_status == 'voided':
                fulfillment_status = 'cancelled'
            else:
                fulfillment_status = tx_status
            occurred_at = row.get('occurred_at')
            business_date = _date_text(row.get('business_date')
                                       or occurred_at)
            store = as_int(row.get('store_id')) or None
            items.append({
                'view_id': 'retail_tx:%s' % tx_id,
                'source_type': 'pos',
                'source_channel': str(row.get('channel') or 'pos'),
                'external_order_no': row.get('external_order_ref'),
                'internal_order_no': row.get('receipt_no')
                or ('RT-%s' % tx_id),
                'after_sale_status': ret.get('status') or 'none',
                'amounts': {
                    'payable': payable,
                    'paid': _money(paid),
                    'refunded': _money(ret.get('refunded')),
                },
                'fulfillment_locations': [store] if store else [],
                'pickup': _empty_pickup(),
                'member_ref': row.get('member_ref'),
                'business_date': business_date,
                'updated_at': occurred_at,
                'sales_order_id': None,
                'retail_transaction_id': tx_id,
                'store_id': store,
                'shop_id': None,
                'status': tx_status,
                'fulfillment_status': fulfillment_status,
            })
        return items

    def _order_view_pos_returns(self, tx_ids: List[int]) -> Dict[int, Dict[str, Any]]:
        if not tx_ids or not table_has_column(
                self.ds, 'retail_returns', 'original_transaction_id'):
            return {}
        select_parts = _select_columns(self.ds, 'retail_returns', 'r', (
            ('id', 'id'),
            ('original_transaction_id', 'original_transaction_id'),
            ('status', 'status'), ('refund_total', 'refund_total'),
            ('return_type', 'return_type'),
            ('exchange_transaction_id', 'exchange_transaction_id'),
        ))
        sql = ('SELECT %s FROM retail_returns r WHERE %s' % (
            ', '.join(select_parts),
            in_clause('r.original_transaction_id', tx_ids)))
        params: List[Any] = list(tx_ids)
        clause, clause_params = tenant_clause(
            self.ds, 'retail_returns', alias='r')
        sql += clause
        params.extend(clause_params)
        grouped: Dict[int, List[Dict[str, Any]]] = {}
        for row in rows(self.ds, sql, params):
            tx_id = as_int(row.get('original_transaction_id'))
            grouped.setdefault(tx_id, []).append(row)
        result: Dict[int, Dict[str, Any]] = {}
        for tx_id, ret_rows in grouped.items():
            statuses = [row.get('status') for row in ret_rows]
            refunded = 0.0
            for row in ret_rows:
                st = str(row.get('status') or '').lower()
                if st in ('rejected', 'cancelled', 'canceled', 'failed'):
                    continue
                refunded += _money(row.get('refund_total'))
            result[tx_id] = {
                'status': _case_status_summary(statuses),
                'refunded': _money(refunded),
            }
        return result

    def _order_view_fulfillment(self, order_ids: List[int]
                                ) -> Dict[int, Dict[str, Any]]:
        result: Dict[int, Dict[str, Any]] = {}
        if not order_ids or not table_has_column(
                self.ds, 'fulfillment_orders', 'order_id'):
            return result
        fo_select = _select_columns(self.ds, 'fulfillment_orders', 'f', (
            ('fo_id', 'id'), ('order_id', 'order_id'),
            ('fo_status', 'status'), ('fo_updated_at', 'updated_at'),
        ))
        sql = ('SELECT %s FROM fulfillment_orders f WHERE %s' % (
            ', '.join(fo_select), in_clause('f.order_id', order_ids)))
        params: List[Any] = list(order_ids)
        clause, clause_params = tenant_clause(
            self.ds, 'fulfillment_orders', alias='f')
        sql += clause
        params.extend(clause_params)
        fo_rows = rows(self.ds, sql, params)
        if not fo_rows:
            return result
        fo_to_order: Dict[int, int] = {}
        for row in fo_rows:
            fo_id = as_int(row.get('fo_id'))
            if fo_id:
                fo_to_order[fo_id] = as_int(row.get('order_id'))
        fo_ids = list(fo_to_order.keys())
        locations_by_order: Dict[int, List[int]] = {}
        if table_has_column(self.ds, 'fulfillment_order_lines',
                            'fulfillment_order_id') and table_has_column(
                self.ds, 'fulfillment_order_lines', 'location_id'):
            line_sql = ('SELECT fulfillment_order_id, location_id FROM '
                        'fulfillment_order_lines WHERE '
                        + in_clause('fulfillment_order_id', fo_ids))
            for line in rows(self.ds, line_sql, fo_ids):
                order_id = fo_to_order.get(
                    as_int(line.get('fulfillment_order_id')))
                loc_id = as_int(line.get('location_id'))
                if not order_id or not loc_id:
                    continue
                bucket = locations_by_order.setdefault(order_id, [])
                if loc_id not in bucket:
                    bucket.append(loc_id)
        pickup_by_order: Dict[int, Dict[str, Any]] = {}
        pickup_updated: Dict[int, str] = {}
        if table_has_column(self.ds, 'fulfillment_pickups',
                            'fulfillment_order_id'):
            pk_select = _select_columns(self.ds, 'fulfillment_pickups', 'p', (
                ('pickup_id', 'id'),
                ('fulfillment_order_id', 'fulfillment_order_id'),
                ('pickup_location_id', 'pickup_location_id'),
                ('pickup_code', 'pickup_code'),
                ('pickup_status', 'status'),
                ('pickup_expires_at', 'pickup_expires_at'),
                ('picked_up_at', 'picked_up_at'),
            ))
            pk_sql = ('SELECT %s FROM fulfillment_pickups p WHERE %s' % (
                ', '.join(pk_select),
                in_clause('p.fulfillment_order_id', fo_ids)))
            pk_params: List[Any] = list(fo_ids)
            pk_clause, pk_clause_params = tenant_clause(
                self.ds, 'fulfillment_pickups', alias='p')
            pk_sql += pk_clause
            pk_params.extend(pk_clause_params)
            pk_sql += ' ORDER BY p.id ASC'
            cand: Dict[int, List[Dict[str, Any]]] = {}
            cand: Dict[int, List[Dict[str, Any]]] = {}
            for row in rows(self.ds, pk_sql, pk_params):
                order_id = fo_to_order.get(
                    as_int(row.get('fulfillment_order_id')))
                if not order_id:
                    continue
                cand.setdefault(order_id, []).append(row)
                loc_id = as_int(row.get('pickup_location_id'))
                if loc_id:
                    bucket = locations_by_order.setdefault(order_id, [])
                    if loc_id not in bucket:
                        bucket.append(loc_id)
            for order_id, pk_rows in cand.items():
                latest = pk_rows[-1]
                pickup_status = str(latest.get('pickup_status') or '')
                pickle = {
                    'code_ready': bool(latest.get('pickup_code'))
                    and pickup_status in ('ready', 'completed'),
                    'expires_at': latest.get('pickup_expires_at'),
                    'status': pickup_status or 'none',
                    'pickup_id': as_int(latest.get('pickup_id')) or None,
                }
                pickup_by_order[order_id] = pickle
                pickup_updated[order_id] = str(
                    latest.get('picked_up_at') or '')
        for row in fo_rows:
            order_id = as_int(row.get('order_id'))
            fo_id = as_int(row.get('fo_id'))
            if not order_id:
                continue
            entry = result.setdefault(order_id, {
                'locations': locations_by_order.get(order_id, []),
                'pickup': pickup_by_order.get(order_id),
                'latest_status': None, 'updated_at': None,
                '_latest_fo_id': 0,
            })
            existing_id = entry.get('_latest_fo_id') or 0
            if fo_id and fo_id >= existing_id:
                entry['_latest_fo_id'] = fo_id
                entry['latest_status'] = row.get('fo_status')
            entry['updated_at'] = _latest_text(
                entry.get('updated_at'), row.get('fo_updated_at'),
                pickup_updated.get(order_id))
        for entry in result.values():
            entry.pop('_latest_fo_id', None)
            if not entry.get('pickup'):
                entry['pickup'] = _empty_pickup()
        return result

    def _order_view_after_sale(self, order_ids: List[int]
                               ) -> Dict[int, Dict[str, Any]]:
        result: Dict[int, Dict[str, Any]] = {}
        if not order_ids or not table_has_column(self.ds, 'cases',
                                                 'source_object_id'):
            return result
        sql = ("SELECT id, status, source_object_id FROM cases WHERE "
               "source_object_type = 'sales_order' AND "
               + in_clause('source_object_id', [str(x) for x in order_ids]))
        params: List[Any] = [str(x) for x in order_ids]
        clause, clause_params = tenant_clause(self.ds, 'cases')
        sql += clause
        params.extend(clause_params)
        case_rows = rows(self.ds, sql, params)
        if not case_rows:
            return result
        case_to_order: Dict[int, int] = {}
        for row in case_rows:
            case_id = as_int(row.get('id'))
            order_id = as_int(row.get('source_object_id'))
            if case_id and order_id:
                case_to_order[case_id] = order_id
        case_ids = list(case_to_order.keys())
        refunds = self._case360_refunds(case_ids) if case_ids else []
        refunded_by_order: Dict[int, float] = {}
        for refund in refunds:
            ref_st = str(refund.get('status') or '').lower()
            if ref_st in ('rejected', 'cancelled', 'canceled', 'failed'):
                continue
            order_id = case_to_order.get(as_int(refund.get('case_id')))
            if not order_id:
                continue
            refunded_by_order[order_id] = refunded_by_order.get(
                order_id, 0.0) + _money(refund.get('amount'))
        statuses_by_order: Dict[int, List[Any]] = {}
        for row in case_rows:
            order_id = as_int(row.get('source_object_id'))
            if order_id:
                statuses_by_order.setdefault(order_id, []).append(
                    row.get('status'))
        for order_id, statuses in statuses_by_order.items():
            result[order_id] = {
                'status': _case_status_summary(statuses),
                'refunded': _money(refunded_by_order.get(order_id)),
            }
        return result

    # ------------------------------------------------------------ 会员客户视图
    def customers(self, keyword: Optional[str] = None,
                  status: Optional[str] = None,
                  tier_id: Optional[int] = None,
                  limit: int = 100) -> List[Dict[str, Any]]:
        """会员客户视图：party + member_accounts + 订单聚合（不建第二事实）。"""
        if not table_has_column(self.ds, 'member_accounts', 'id'):
            return []
        has_parties = (table_has_column(self.ds, 'parties', 'id')
                       and table_has_column(self.ds, 'parties', 'name'))
        has_tiers = table_has_column(self.ds, 'member_tiers', 'id')
        account_cols = (
            'id', 'member_no', 'party_id', 'status', 'tier_id',
            'growth_total', 'points_balance', 'primary_phone',
            'register_channel', 'register_at', 'merged_into_member_id',
            'created_at', 'updated_at',
        )
        select_parts = ['a.%s AS %s' % (col, col)
                        for col in account_cols
                        if table_has_column(self.ds, 'member_accounts', col)]
        if has_parties:
            select_parts.append('p.name AS party_name')
        else:
            select_parts.append('NULL AS party_name')
        if has_tiers:
            select_parts.extend(
                _select_columns(self.ds, 'member_tiers', 't', (
                    ('tier_code', 'code'), ('tier_name', 'name'),
                    ('tier_rank', 'rank'))))
        else:
            select_parts.extend(
                'NULL AS %s' % name
                for name in ('tier_code', 'tier_name', 'tier_rank'))
        join_sql = ''
        if has_parties:
            join_sql += ' LEFT JOIN parties p ON p.id = a.party_id'
        if has_tiers:
            join_sql += ' LEFT JOIN member_tiers t ON t.id = a.tier_id'
        sql = 'SELECT %s FROM member_accounts a%s WHERE 1 = 1' % (
            ', '.join(select_parts), join_sql)
        params: List[Any] = []
        clause, clause_params = tenant_clause(
            self.ds, 'member_accounts', alias='a')
        sql += clause
        params.extend(clause_params)
        if status:
            sql += ' AND a.status = ?'
            params.append(str(status))
        if tier_id:
            sql += ' AND a.tier_id = ?'
            params.append(as_int(tier_id))
        if keyword:
            like = '%%%s%%' % str(keyword)
            if has_parties:
                sql += ' AND (a.member_no LIKE ? OR p.name LIKE ?)'
                params.extend([like, like])
            else:
                sql += ' AND a.member_no LIKE ?'
                params.append(like)
        sql += ' ORDER BY a.id ASC LIMIT ?'
        params.append(max(as_int(limit, 100), 1))
        account_rows = rows(self.ds, sql, params)
        if not account_rows:
            return []
        member_ids = [as_int(row.get('id')) for row in account_rows
                      if as_int(row.get('id'))]
        member_nos = [str(row.get('member_no')) for row in account_rows
                      if row.get('member_no')]
        identity_counts = self._customer_identity_counts(member_ids)
        aggregates = self._customer_order_aggregates(member_nos)
        items: List[Dict[str, Any]] = []
        for row in account_rows:
            member_id = as_int(row.get('id'))
            member_no = row.get('member_no')
            agg = aggregates.get(str(member_no)) or {}
            items.append({
                'member_id': member_id,
                'member_no': member_no,
                'name': row.get('party_name'),
                'status': row.get('status'),
                'phone_mask': _mask_phone_value(row.get('primary_phone')),
                'tier_id': as_int(row.get('tier_id')) or None,
                'tier_code': row.get('tier_code'),
                'tier_name': row.get('tier_name'),
                'tier_rank': (as_int(row.get('tier_rank'))
                              if row.get('tier_rank') is not None else None),
                'points_balance': _money(row.get('points_balance')),
                'growth_total': _money(row.get('growth_total')),
                'identity_count': identity_counts.get(member_id, 0),
                'order_count': agg.get('order_count', 0),
                'order_amount': _money(agg.get('order_amount')),
                'last_order_at': agg.get('last_order_at'),
                'register_channel': row.get('register_channel'),
                'register_at': row.get('register_at'),
                'merged_into_member_id': (as_int(
                    row.get('merged_into_member_id')) or None),
                'updated_at': (row.get('updated_at')
                               or row.get('created_at')),
            })
        return items

    def _customer_identity_counts(self, member_ids: List[int]
                                  ) -> Dict[int, int]:
        if not member_ids or not table_has_column(
                self.ds, 'member_identities', 'member_id'):
            return {}
        sql = ('SELECT member_id, COUNT(*) AS c FROM member_identities WHERE '
               + in_clause('member_id', member_ids)
               + ' GROUP BY member_id')
        counts: Dict[int, int] = {}
        for row in rows(self.ds, sql, member_ids):
            counts[as_int(row.get('member_id'))] = as_int(row.get('c'))
        return counts

    def _customer_order_aggregates(self, member_nos: List[str]
                                   ) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        if not member_nos:
            return result
        no_list = [str(no) for no in member_nos if no]
        if not no_list:
            return result

        def _accumulate(member_ref, amount, at) -> None:
            key = str(member_ref)
            entry = result.setdefault(key, {
                'order_count': 0, 'order_amount': 0.0,
                'last_order_at': None})
            entry['order_count'] += 1
            entry['order_amount'] = _money(
                entry['order_amount'] + _money(amount))
            if at and (not entry['last_order_at']
                       or str(at) > str(entry['last_order_at'])):
                entry['last_order_at'] = at

        if table_has_column(self.ds, 'retail_transactions', 'member_ref'):
            amount_col = None
            for candidate in ('paid_amount', 'net_amount', 'gross_amount'):
                if table_has_column(self.ds, 'retail_transactions', candidate):
                    amount_col = candidate
                    break
            at_col = None
            for candidate in ('occurred_at', 'business_date'):
                if table_has_column(self.ds, 'retail_transactions', candidate):
                    at_col = candidate
                    break
            if table_has_column(self.ds, 'retail_transactions', 'status'):
                status_expr = ', status AS tx_status'
            else:
                status_expr = ", 'posted' AS tx_status"
            sql = ('SELECT member_ref, %s AS amount, %s AS at%s FROM '
                   'retail_transactions WHERE '
                   % (amount_col, at_col, status_expr)
                   + in_clause('member_ref', no_list))
            params: List[Any] = list(no_list)
            clause, clause_params = tenant_clause(self.ds, 'retail_transactions')
            sql += clause
            params.extend(clause_params)
            for row in rows(self.ds, sql, params):
                if str(row.get('tx_status') or '').lower() == 'voided':
                    continue
                _accumulate(row.get('member_ref'), row.get('amount'),
                            row.get('at'))
        if table_has_column(self.ds, 'sales_orders', 'member_ref'):
            amount_col = None
            for candidate in ('net_amount', 'gross_amount'):
                if table_has_column(self.ds, 'sales_orders', candidate):
                    amount_col = candidate
                    break
            at_col = None
            for candidate in ('order_date', 'created_at', 'updated_at'):
                if table_has_column(self.ds, 'sales_orders', candidate):
                    at_col = candidate
                    break
            if amount_col and at_col:
                sql = ('SELECT member_ref, %s AS amount, %s AS at FROM '
                       'sales_orders WHERE ' % (amount_col, at_col)
                       + in_clause('member_ref', no_list))
                params = list(no_list)
                clause, clause_params = tenant_clause(self.ds, 'sales_orders')
                sql += clause
                params.extend(clause_params)
                for row in rows(self.ds, sql, params):
                    _accumulate(row.get('member_ref'), row.get('amount'),
                                row.get('at'))
        return result

    # ------------------------------------------------------------ 门店履约表现
    def store_performance(self, location_id: Optional[int] = None,
                          allowed_location_ids: Optional[List[int]] = None,
                          limit: int = 200) -> List[Dict[str, Any]]:
        """门店履约表现基础版（不含任何结算/金额指标）。"""
        if allowed_location_ids is not None:
            loc_allowed = [as_int(x) for x in allowed_location_ids
                           if as_int(x)]
            if not loc_allowed:
                return []
        else:
            loc_allowed = None
        if location_id and loc_allowed is not None \
                and as_int(location_id) not in loc_allowed:
            return []
        stats: Dict[int, Dict[str, Any]] = {}

        def _slot(loc: int) -> Dict[str, Any]:
            return stats.setdefault(loc, {
                'orders': set(), 'orders_fulfilled': 0,
                'orders_pending': 0, 'pickups_total': 0,
                'pickups_completed': 0, 'pickups_expired': 0,
                'pos_transactions_total': 0,
            })

        if table_has_column(self.ds, 'fulfillment_orders', 'order_id') \
                and table_has_column(self.ds, 'fulfillment_order_lines',
                                     'fulfillment_order_id') \
                and table_has_column(self.ds, 'fulfillment_order_lines',
                                     'location_id'):
            sql = ('SELECT DISTINCT f.id AS fo_id, f.status AS fo_status, '
                   'l.location_id AS location_id FROM fulfillment_orders f '
                   'JOIN fulfillment_order_lines l '
                   'ON l.fulfillment_order_id = f.id '
                   'WHERE l.location_id IS NOT NULL')
            params: List[Any] = []
            clause, clause_params = tenant_clause(
                self.ds, 'fulfillment_orders', alias='f')
            sql += clause
            params.extend(clause_params)
            if location_id:
                sql += ' AND l.location_id = ?'
                params.append(as_int(location_id))
            fulfilled = ('completed', 'delivered', 'shipped', 'picked_up')
            seen_fo: Dict[int, set] = {}
            for row in rows(self.ds, sql, params):
                loc_id = as_int(row.get('location_id'))
                fo_id = as_int(row.get('fo_id'))
                if not loc_id or not fo_id:
                    continue
                slot = _slot(loc_id)
                if fo_id in slot['orders']:
                    continue
                slot['orders'].add(fo_id)
                seen_fo.setdefault(loc_id, set()).add(fo_id)
                st = str(row.get('fo_status') or '').lower()
                if st in fulfilled:
                    slot['orders_fulfilled'] += 1
                elif st not in ('cancelled',):
                    slot['orders_pending'] += 1

        if table_has_column(self.ds, 'fulfillment_pickups',
                            'pickup_location_id'):
            sql = ('SELECT p.pickup_location_id AS location_id, p.status AS '
                   'pickup_status FROM fulfillment_pickups p '
                   'WHERE p.pickup_location_id IS NOT NULL')
            params = []
            clause, clause_params = tenant_clause(
                self.ds, 'fulfillment_pickups', alias='p')
            sql += clause
            params.extend(clause_params)
            if location_id:
                sql += ' AND p.pickup_location_id = ?'
                params.append(as_int(location_id))
            for row in rows(self.ds, sql, params):
                loc_id = as_int(row.get('location_id'))
                if not loc_id:
                    continue
                slot = _slot(loc_id)
                slot['pickups_total'] += 1
                st = str(row.get('pickup_status') or '').lower()
                if st == 'completed':
                    slot['pickups_completed'] += 1
                elif st == 'expired':
                    slot['pickups_expired'] += 1

        if table_has_column(self.ds, 'retail_transactions', 'store_id'):
            sql = ('SELECT store_id FROM retail_transactions t '
                   'WHERE store_id IS NOT NULL')
            params = []
            clause, clause_params = tenant_clause(
                self.ds, 'retail_transactions', alias='t')
            sql += clause
            params.extend(clause_params)
            if table_has_column(self.ds, 'retail_transactions', 'status'):
                sql += " AND COALESCE(t.status, 'posted') != 'voided'"
            if location_id:
                sql += ' AND t.store_id = ?'
                params.append(as_int(location_id))
            for row in rows(self.ds, sql, params):
                loc_id = as_int(row.get('store_id'))
                if not loc_id:
                    continue
                _slot(loc_id)['pos_transactions_total'] += 1

        items: List[Dict[str, Any]] = []
        for loc_id, slot in stats.items():
            if loc_allowed is not None and loc_id not in loc_allowed:
                continue
            orders_total = len(slot['orders'])
            completed = slot['pickups_completed']
            expired = slot['pickups_expired']
            denom_pickup = completed + expired
            items.append({
                'location_id': loc_id,
                'orders_total': orders_total,
                'orders_fulfilled': slot['orders_fulfilled'],
                'orders_pending': slot['orders_pending'],
                'pickups_total': slot['pickups_total'],
                'pickups_completed': completed,
                'pickups_expired': expired,
                'no_show_rate': (round(expired / denom_pickup, 4)
                                 if denom_pickup else 0.0),
                'fulfillment_rate': (round(
                    slot['orders_fulfilled'] / orders_total, 4)
                    if orders_total else 0.0),
                'pos_transactions_total': slot['pos_transactions_total'],
            })
        items.sort(key=lambda item: item['location_id'])
        return items[:max(as_int(limit, 200), 1)]

    # ------------------------------------------------------------ 客服工作台
    def service_workspace(self, limit: int = 50,
                          allowed_shop_ids: Optional[List[int]] = None,
                          status: Optional[str] = None
                          ) -> List[Dict[str, Any]]:
        """客服工作台读模型：售后单 + 关联作业任务 + 动作链接（只读）。"""
        if not table_has_column(self.ds, 'cases', 'id'):
            return []
        limit = max(as_int(limit, 50), 1)
        if allowed_shop_ids is not None:
            allowed = [as_int(x) for x in allowed_shop_ids if as_int(x)]
            if not allowed:
                return []
        else:
            allowed = None
        select_parts = _select_columns(self.ds, 'cases', 'c', (
            ('id', 'id'), ('case_no', 'case_no'),
            ('case_type_code', 'case_type_code'), ('title', 'title'),
            ('status', 'status'), ('severity', 'severity'),
            ('channel', 'channel'), ('source_object_type', 'source_object_type'),
            ('source_object_id', 'source_object_id'), ('due_at', 'due_at'),
            ('resolved_at', 'resolved_at'), ('created_at', 'created_at'),
        ))
        sql = 'SELECT %s FROM cases c WHERE 1 = 1' % ', '.join(select_parts)
        params: List[Any] = []
        clause, clause_params = tenant_clause(self.ds, 'cases', alias='c')
        sql += clause
        params.extend(clause_params)
        if status:
            sql += ' AND c.status = ?'
            params.append(str(status))
        sql += ' ORDER BY c.id DESC LIMIT ?'
        params.append(limit * 4 if allowed is not None else limit)
        case_rows = rows(self.ds, sql, params)
        if not case_rows:
            return []
        order_ids = [as_int(row.get('source_object_id'))
                     for row in case_rows
                     if str(row.get('source_object_type') or '')
                     == 'sales_order'
                     and as_int(row.get('source_object_id'))]
        shop_map: Dict[int, int] = {}
        if order_ids and table_has_column(self.ds, 'channel_order_exts',
                                          'shop_id'):
            ext_sql = ('SELECT sales_order_id, shop_id FROM channel_order_exts '
                       'WHERE ' + in_clause('sales_order_id', order_ids))
            for row in rows(self.ds, ext_sql, order_ids):
                shop_map[as_int(row.get('sales_order_id'))] = as_int(
                    row.get('shop_id'))
        tasks_by_case = self._workspace_tasks()
        items: List[Dict[str, Any]] = []
        for row in case_rows:
            case_id = as_int(row.get('id'))
            order_id = as_int(row.get('source_object_id'))
            shop_id = None
            if str(row.get('source_object_type') or '') == 'sales_order':
                shop_id = shop_map.get(order_id) or None
            if allowed is not None and shop_id not in allowed:
                continue
            links = {
                'detail': '/api/omni/after-sales/%s' % case_id,
                'approve': '/api/omni/after-sales/%s/approve' % case_id,
                'reject': '/api/omni/after-sales/%s/reject' % case_id,
                'inspect': '/api/omni/after-sales/%s/inspect' % case_id,
                'request_refund':
                    '/api/omni/after-sales/%s/request-refund' % case_id,
            }
            if str(row.get('source_object_type') or '') == 'sales_order' \
                    and order_id:
                links['order_view'] = '/api/omni/orders/%s/view' % order_id
            items.append({
                'case_id': case_id,
                'case_no': row.get('case_no'),
                'case_type_code': row.get('case_type_code'),
                'title': row.get('title'),
                'status': row.get('status'),
                'severity': row.get('severity'),
                'channel': row.get('channel'),
                'source_object_type': row.get('source_object_type'),
                'source_object_id': order_id,
                'shop_id': shop_id,
                'due_at': row.get('due_at'),
                'created_at': row.get('created_at'),
                'resolved_at': row.get('resolved_at'),
                'tasks': tasks_by_case.get(case_id, []),
                'action_links': links,
            })
            if len(items) >= limit:
                break
        return items

    def _workspace_tasks(self) -> Dict[int, List[Dict[str, Any]]]:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return {}
        select_parts = _select_columns(self.ds, 'tasks', 't', (
            ('id', 'id'), ('code', 'code'), ('title', 'title'),
            ('type', 'type'), ('status', 'status'), ('priority', 'priority'),
            ('task_kind', 'task_kind'), ('inputs', 'inputs'),
            ('created_at', 'created_at'),
        ))
        sql = 'SELECT %s FROM tasks t WHERE 1 = 1' % ', '.join(select_parts)
        params: List[Any] = []
        clause, clause_params = tenant_clause(self.ds, 'tasks', alias='t')
        sql += clause
        params.extend(clause_params)
        sql += ' ORDER BY t.created_at DESC LIMIT 300'
        grouped: Dict[int, List[Dict[str, Any]]] = {}
        for row in rows(self.ds, sql, params):
            payload = loads_json(row.get('inputs'), {})
            if not isinstance(payload, dict):
                continue
            case_id = as_int(payload.get('case_id')) or None
            if not case_id and str(payload.get('source_object_type') or '') \
                    == 'case':
                case_id = as_int(payload.get('source_object_id')) or None
            if not case_id:
                continue
            grouped.setdefault(case_id, []).append({
                'task_id': row.get('id'),
                'code': row.get('code'),
                'title': row.get('title'),
                'type': row.get('type'),
                'status': row.get('status'),
                'priority': row.get('priority'),
                'task_kind': row.get('task_kind'),
                'created_at': row.get('created_at'),
            })
        return grouped


def _date_text(value: Any) -> Optional[str]:
    if value is None or value == '':
        return None
    text = str(value).strip().replace('T', ' ')
    return text[:10] if len(text) >= 10 else text


def _latest_text(*values: Any) -> Optional[str]:
    cleaned = [str(value) for value in values
               if value is not None and str(value).strip()]
    return max(cleaned) if cleaned else None


def _empty_pickup() -> Dict[str, Any]:
    return {'code_ready': False, 'expires_at': None, 'status': 'none',
            'pickup_id': None}
