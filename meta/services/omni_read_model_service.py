# -*- coding: utf-8 -*-
"""全渠道统一只读读模型（omni_order_view / 异常中心，C3-T1）。

口径：
  · 唯一订单/异常读模型查询入口，禁止业务服务另写副本 SQL（G-GEN-6）；
  · 只读可重建：本模块不含任何 INSERT/UPDATE/DELETE，投影全部由事实表派生；
  · 字段来源可追溯：:meth:`sources` 给出投影字段 → 事实表.列；
  · 租户隔离/店铺范围（``allowed_shop_ids``）显式过滤。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.sql_predicates import in_clause
from meta.services.omni_common import (
    as_int, loads_json, rows, table_has_column, tenant_clause,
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
