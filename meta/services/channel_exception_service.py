# -*- coding: utf-8 -*-
"""电商异常队列与只读订单读模型（B2C P0 / P0-T5）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.channel_common import as_int, tenant_id


class ChannelExceptionService:
    def __init__(self, data_source):
        self.ds = data_source

    def exceptions(self, shop_id: Optional[int] = None,
                   limit: int = 100) -> List[Dict[str, Any]]:
        """异常队列：raw rejected 未闭环 + 入站 failed（租户隔离显式过滤）。"""
        items: List[Dict[str, Any]] = []
        sql = ("SELECT * FROM channel_order_raws WHERE parse_status = "
               "'rejected' AND sales_order_id IS NULL AND tenant_id = ?")
        params: List[Any] = [tenant_id()]
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        sql += ' ORDER BY fetched_at DESC LIMIT ?'
        params.append(as_int(limit))
        for row in self.ds.query(sql, params):
            items.append({
                'source': 'channel_order_raw', 'id': row.get('id'),
                'shop_id': row.get('shop_id'),
                'biz_no': row.get('external_order_no'),
                'error_code': row.get('error_code'),
                'error_message': row.get('error_message'),
                'occurred_at': row.get('fetched_at'),
                'retry_count': row.get('retry_count'),
            })
        event_sql = ("SELECT * FROM channel_inbound_events WHERE status = "
                     "'failed' AND tenant_id = ?")
        event_params: List[Any] = [tenant_id()]
        if shop_id:
            event_sql += ' AND shop_id = ?'
            event_params.append(as_int(shop_id))
        event_sql += ' ORDER BY received_at DESC LIMIT ?'
        event_params.append(as_int(limit))
        for row in self.ds.query(event_sql, event_params):
            items.append({
                'source': 'channel_inbound_event', 'id': row.get('id'),
                'shop_id': row.get('shop_id'),
                'biz_no': row.get('external_event_id'),
                'error_code': 'EVENT_PROCESS_FAILED',
                'error_message': row.get('error_message'),
                'occurred_at': row.get('received_at'),
                'retry_count': row.get('retry_count'),
            })
        return items

    def orders(self, shop_id: Optional[int] = None,
               limit: int = 100) -> List[Dict[str, Any]]:
        """只读读模型：sales_orders(channel='ecommerce') + channel_order_ext。"""
        sql = (
            "SELECT o.id AS sales_order_id, o.order_no, o.status, "
            "o.order_source, o.source_order_no, o.gross_amount, "
            "o.channel, e.id AS ext_id, e.shop_id, e.external_status, "
            "e.buyer_nickname, e.receiver_name_mask, e.receiver_phone_mask, "
            "e.ship_deadline_at, e.is_pre_sale "
            "FROM sales_orders o LEFT JOIN channel_order_exts e "
            'ON e.sales_order_id = o.id WHERE o.channel = \'ecommerce\' '
            'AND o.tenant_id = ?')
        params: List[Any] = [tenant_id()]
        if shop_id:
            sql += ' AND e.shop_id = ?'
            params.append(as_int(shop_id))
        sql += ' ORDER BY o.id DESC LIMIT ?'
        params.append(as_int(limit))
        return [dict(row) for row in self.ds.query(sql, params)]
