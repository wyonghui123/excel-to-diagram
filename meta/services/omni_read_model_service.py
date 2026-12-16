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
        """订单投影字段来源映射（字段 → 事实对象/列）。"""
        return dict(ORDER_VIEW_FIELD_SOURCES)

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
        """异常中心读模型：raw rejected / 入站 failed + tasks 异常（去重统一）。"""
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
        if not table_has_column(self.ds, 'tasks', 'id'):
            return []
        has_type = table_has_column(self.ds, 'tasks', 'type')
        has_kind = table_has_column(self.ds, 'tasks', 'task_kind')
        if not has_type and not has_kind:
            return []
        if has_type and has_kind:
            sql = ("SELECT * FROM tasks WHERE (type = 'exception' OR "
                   "task_kind LIKE 'channel%')")
        elif has_type:
            sql = "SELECT * FROM tasks WHERE type = 'exception'"
        else:
            sql = "SELECT * FROM tasks WHERE task_kind LIKE 'channel%'"
        params: List[Any] = []
        clause, clause_params = tenant_clause(self.ds, 'tasks')
        sql += clause
        params.extend(clause_params)
        order_col = 'created_at' if table_has_column(
            self.ds, 'tasks', 'created_at') else 'id'
        sql += ' ORDER BY %s DESC LIMIT ?' % order_col
        params.append(limit)
        result: List[Dict[str, Any]] = []
        for row in rows(self.ds, sql, params):
            inputs = loads_json(row.get('inputs'), {}) or {}
            if not isinstance(inputs, dict):
                inputs = {}
            biz_type = inputs.get('biz_type') or 'ecommerce'
            biz_id = inputs.get('biz_id')
            task_kind = row.get('task_kind')
            # 与 legacy 投影去重：raw/event 已有条目时不再重复出 task 条目
            if biz_id is not None and str(biz_id) in seen_biz:
                continue
            resolved_shop = inputs.get('shop_id')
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
            task_id = row.get('id')
            result.append({
                'source': 'task', 'id': task_id, 'task_id': task_id,
                'code': row.get('code') or task_id,
                'title': row.get('title'),
                'description': row.get('description'),
                'task_kind': task_kind, 'status': row.get('status'),
                'priority': row.get('priority'),
                'biz_type': biz_type, 'biz_id': biz_id,
                'shop_id': resolved_shop,
                'error_code': inputs.get('reason_code') or task_kind
                or 'TASK_EXCEPTION',
                'error_message': row.get('description') or row.get('title'),
                'occurred_at': row.get('created_at'),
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
