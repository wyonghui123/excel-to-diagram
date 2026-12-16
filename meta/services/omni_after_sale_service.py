# -*- coding: utf-8 -*-
"""全渠道 O3 通退通换服务（售后统一入口 / 执行单 / 验货回补 / 退款请求 / 平台协同）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §3.4 / §4.5 / §6.4

口径:
  · 不建新表：case 落 cases/case_types；执行单落 sales_orders(document_category
    经 type_definitions)/retail_returns；库存落 inventory_balances/inventory_transactions；
  · 策略单一真源：after_sale 规则经 OmniPolicyService（DSL 白名单）；无策略 fail-closed；
  · 幂等：平台单 external_ref=platform_after_sale_no；其它 (order, line, request_seq)；
    执行单 (source_order_id, line_id, after_sale_case_id)；退款 case_id:refund_seq；
  · 状态与快照落 audit_logs（action=after_sale_* / omni.after_sale.*），PII 脱敏。
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    rows, scoped_rows, table_has_column, tenant_id,
)
from meta.services.omni_policy_service import OmniPolicyService

AFTER_SALE_CASE_TYPE = 'omni_after_sale'
ARBITRATION_CASE_TYPE = 'omni_arbitration'
CASE_OBJECT_TYPE = 'case'

AFTER_SALE_TYPES = ('return', 'exchange', 'refund_only')
REFUND_MODES = ('original', 'offline', 'manual')
REFUND_CHANNELS = {
    'original': ('online_original', 'pos_original'),
    'offline': ('cash', 'authorized'),
    'manual': ('manual',),
}
RETURN_DISPOSITIONS = ('restock', 'inspection', 'scrap')
PLATFORM_SYNC_STATES = ('pending', 'synced', 'failed')

DEFAULT_WINDOW_DAYS = 7
DEFAULT_PLATFORM_SLA_HOURS = 48
DEFAULT_APPROVAL_THRESHOLD = 1000.0
EPS = 0.005

STATE_PREJUDGE = 'after_sale_prejudge'
STATE_APPROVED = 'after_sale_approved'
STATE_REJECTED = 'after_sale_rejected'
STATE_INSPECTED = 'after_sale_inspected'
STATE_REFUND = 'after_sale_refund_requested'
STATE_PLATFORM_SYNC = 'after_sale_platform_sync'
STATE_PLATFORM_OVERDUE = 'after_sale_platform_overdue'

EVENT_REQUESTED = 'omni.after_sale.requested'
EVENT_APPROVED = 'omni.after_sale.approved'
EVENT_INSPECTED = 'omni.after_sale.inspected'
EVENT_REFUND_REQUESTED = 'omni.after_sale.refund_requested'
EVENT_PLATFORM_OVERDUE = 'omni.after_sale.platform_overdue'

PII_KEY_HINTS = ('address', 'phone', 'mobile', 'contact_name', 'receiver_name', 'id_card')
CASE_CHANNEL_MAP = {
    'ecommerce': 'API', 'online': 'API', 'pos': 'PORTAL', 'store': 'PORTAL',
    'portal': 'PORTAL', 'cs': 'AGENT', 'agent': 'AGENT', 'import': 'IMPORT',
    'api': 'API',
}


def _parse_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    text = str(value or '').strip()
    if not text:
        return None
    text = text.replace('T', ' ').replace('Z', '')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M',
                '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _mask_pii(value: Any) -> Any:
    if isinstance(value, dict):
        masked: Dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(hint in lowered for hint in PII_KEY_HINTS) and item:
                text = str(item)
                masked[key] = (text[:2] + '***') if len(text) > 2 else '***'
            else:
                masked[key] = _mask_pii(item)
        return masked
    if isinstance(value, (list, tuple)):
        return [_mask_pii(item) for item in value]
    return value


def _rule_channel(raw: Any) -> str:
    text = str(raw or '').strip().lower()
    if text in ('retail', 'store', 'pos'):
        return 'retail'
    if text in ('ecommerce', 'online', 'b2b'):
        return text
    return 'ecommerce' if not text else (
        'retail' if text in ('门店',) else ('ecommerce' if text != 'b2b' else 'b2b'))


class OmniAfterSaleService:
    def __init__(self, data_source, policy_service: Optional[OmniPolicyService] = None,
                 refund_port: Any = None):
        self.ds = data_source
        self.policy = policy_service or OmniPolicyService(data_source)
        self.refund_port = refund_port
        self._col_cache: Dict[str, set] = {}
        self.emitted_events: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------ 基础 SQL
    def _cols(self, table: str) -> set:
        if table not in self._col_cache:
            cols = set()
            try:
                for row in self.ds.query('PRAGMA table_info("%s")' % table):
                    name = row.get('name') if isinstance(row, dict) else (
                        row[1] if len(row) > 1 else None)
                    if name:
                        cols.add(name)
            except Exception:  # noqa: BLE001
                pass
            self._col_cache[table] = cols
        return self._col_cache[table]

    def _has_table(self, table: str) -> bool:
        try:
            found = rows(
                self.ds,
                "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?",
                [table])
            return bool(found)
        except Exception:  # noqa: BLE001
            return bool(self._cols(table))

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        cols = self._cols(table)
        keys = [key for key in row if key in cols]
        if not keys:
            return 0
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _update(self, table: str, row_id: Any, values: Dict[str, Any]) -> None:
        cols = self._cols(table)
        updates = {k: v for k, v in (values or {}).items() if k in cols}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [row_id])

    def _first(self, sql: str, params: Optional[List[Any]] = None,
               table: Optional[str] = None) -> Optional[Dict[str, Any]]:
        found = (scoped_rows(self.ds, sql, params or [], table) if table
                 else rows(self.ds, sql, params or []))
        return found[0] if found else None

    # ------------------------------------------------------------------ 审计 / 事件
    def _audit(self, case_id: Any, action: str, extra: Any = None,
               actor: Any = None, field_name: str = '*', moment: Optional[str] = None,
               old: Any = None, new: Any = None) -> None:
        if not self._has_table('audit_logs'):
            return
        row = {
            'created_by': str(actor or 'system:omni'),
            'updated_by': str(actor or 'system:omni'),
            'log_category': 'business',
            'log_level': 'INFO',
            'object_type': CASE_OBJECT_TYPE,
            'object_id': as_int(case_id),
            'action': action,
            'field_name': field_name or '*',
            'old_value': dumps_json(old) if old is not None else None,
            'new_value': dumps_json(new) if new is not None else None,
            'extra_data': dumps_json(_mask_pii(extra) if extra is not None else {}),
            'created_at': moment or now(),
        }
        try:
            self._insert('audit_logs', row)
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务
            pass

    def _emit(self, case_id: Any, name: str, payload: Dict[str, Any],
              actor: Any = None, moment: Optional[str] = None) -> None:
        safe = _mask_pii(payload or {})
        self.emitted_events.append({'event': name, 'payload': safe})
        self._audit(case_id, name, safe, actor=actor, moment=moment)

    def _events(self, case_id: Any) -> List[Dict[str, Any]]:
        if not self._has_table('audit_logs'):
            return []
        try:
            found = rows(
                self.ds,
                "SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ? "
                "AND (action LIKE 'after_sale_%' OR action LIKE 'omni.after_sale.%') "
                "ORDER BY id ASC",
                [CASE_OBJECT_TYPE, as_int(case_id)])
        except Exception:  # noqa: BLE001
            return []
        out = []
        for item in found:
            extra = loads_json(item.get('extra_data'), {})
            out.append({
                'id': item.get('id'), 'action': item.get('action'),
                'field_name': item.get('field_name'),
                'payload': extra if isinstance(extra, dict) else {},
                'at': item.get('created_at'), 'actor': item.get('created_by'),
            })
        return out

    @staticmethod
    def _latest(events: List[Dict[str, Any]], action: str) -> Optional[Dict[str, Any]]:
        matched = [ev for ev in events if ev.get('action') == action]
        return matched[-1] if matched else None

    def _latest_refund(self, events: List[Dict[str, Any]], seq: int) -> Optional[Dict[str, Any]]:
        matched = [ev for ev in events
                   if ev.get('action') == STATE_REFUND
                   and ev.get('field_name') == 'refund:%s' % seq]
        return matched[-1] if matched else None

    # ------------------------------------------------------------------ 来源加载
    def _load_source(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        retail_tx_id = as_int(payload.get('retail_transaction_id'))
        if retail_tx_id:
            return self._load_retail_source(retail_tx_id, payload)
        order_id = as_int(payload.get('sales_order_id') or payload.get('order_id'))
        if not order_id:
            raise OmniError('AFTER_SALE_SOURCE_REQUIRED',
                            '必须提供 sales_order_id 或 retail_transaction_id',
                            http_status=400)
        order = self._first(
            'SELECT * FROM sales_orders WHERE id = ? AND tenant_id = ?',
            [order_id, tenant_id()]) or self._first(
            'SELECT * FROM sales_orders WHERE id = ?', [order_id])
        if not order:
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在',
                            {'sales_order_id': order_id}, http_status=404)
        line_id = as_int(payload.get('line_id') or payload.get('sales_order_line_id'))
        line = None
        if line_id:
            line = self._first(
                'SELECT * FROM sales_order_lines WHERE id = ? AND order_id = ?',
                [line_id, order_id])
            if not line:
                raise OmniError('SALES_ORDER_LINE_NOT_FOUND',
                                '订单行不存在或不属于该订单',
                                {'line_id': line_id, 'order_id': order_id},
                                http_status=404)
        else:
            line = self._first(
                'SELECT * FROM sales_order_lines WHERE order_id = ? ORDER BY id ASC LIMIT 1',
                [order_id])
            if line:
                line_id = as_int(line.get('id'))
        ext = None
        if self._has_table('channel_order_exts'):
            ext = self._first(
                'SELECT * FROM channel_order_exts WHERE sales_order_id = ? LIMIT 1',
                [order_id])
        channel_raw = payload.get('channel') or (order.get('channel') or 'ecommerce')
        shop_id = as_int(payload.get('shop_id')) or as_int(
            (ext or {}).get('shop_id'))
        uom = as_int(payload.get('uom_id')) or as_int((line or {}).get('uom_id')) or 1
        default_qty = as_float((line or {}).get('qty'), 1.0) or 1.0
        qty = as_float(payload.get('qty'), default_qty)
        if qty <= 0:
            raise OmniError('AFTER_SALE_QTY_INVALID', '售后数量必须大于 0',
                            {'qty': qty}, http_status=400)
        unit_price = as_float((line or {}).get('unit_price'), 0.0)
        amount = as_float(payload.get('amount'),
                          round(unit_price * qty, 2) if unit_price else 0.0)
        return {
            'source_type': 'sales_order',
            'source_id': order_id,
            'order': order,
            'order_no': order.get('order_no') or ('SO%s' % order_id),
            'line': line,
            'line_id': line_id,
            'item_id': as_int((line or {}).get('item_id')),
            'uom_id': uom,
            'qty': qty,
            'amount': amount,
            'org_id': as_int(order.get('org_id')) or 1,
            'currency': order.get('currency_id') or payload.get('currency') or 'CNY',
            'channel_raw': channel_raw,
            'shop_id': shop_id,
            'external_order_no': (ext or {}).get('external_order_no')
            or order.get('source_order_no') or payload.get('external_order_no'),
            'order_date': order.get('order_date') or (order.get('created_at') or '')[:10],
            'delivered_at': payload.get('delivered_at'),
            'location_id': as_int((line or {}).get('plant_location_id'))
            or as_int(payload.get('store_location_id')),
            'original_refund_mode': order.get('refund_mode'),
            'original_refund_channel': order.get('refund_channel'),
            'exchange_mode': payload.get('exchange_mode') or order.get('exchange_mode'),
            'line_type_id': as_int((line or {}).get('line_type_id')),
            'item_group_id': None,
        }

    def _load_retail_source(self, tx_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        tx = self._first(
            'SELECT * FROM retail_transactions WHERE id = ?', [tx_id])
        if not tx:
            raise OmniError('RETAIL_TRANSACTION_NOT_FOUND', '零售交易不存在',
                            {'retail_transaction_id': tx_id}, http_status=404)
        line_id = as_int(payload.get('line_id') or payload.get('original_line_id')
                         or payload.get('retail_line_id'))
        line = None
        if line_id:
            line = self._first(
                'SELECT * FROM retail_transaction_lines WHERE id = ? AND transaction_id = ?',
                [line_id, tx_id])
        else:
            line = self._first(
                'SELECT * FROM retail_transaction_lines WHERE transaction_id = ? ORDER BY id ASC LIMIT 1',
                [tx_id])
            if line:
                line_id = as_int(line.get('id'))
        if not line:
            raise OmniError('RETAIL_LINE_NOT_FOUND', '零售交易行不存在',
                            {'retail_transaction_id': tx_id, 'line_id': line_id},
                            http_status=404)
        qty = as_float(payload.get('qty'), as_float(line.get('quantity'), 1.0) or 1.0)
        if qty <= 0:
            raise OmniError('AFTER_SALE_QTY_INVALID', '售后数量必须大于 0',
                            {'qty': qty}, http_status=400)
        unit_price = as_float(line.get('unit_price'), 0.0)
        amount = as_float(payload.get('amount'),
                          round(unit_price * qty, 2) if unit_price else 0.0)
        store_id = as_int(tx.get('store_id'))
        return {
            'source_type': 'retail_transaction',
            'source_id': tx_id,
            'order': tx,
            'order_no': tx.get('receipt_no') or ('RT%s' % tx_id),
            'line': line,
            'line_id': line_id,
            'item_id': as_int(line.get('item_id')),
            'uom_id': as_int(line.get('uom_id')) or 1,
            'qty': qty,
            'amount': amount,
            'org_id': as_int(payload.get('org_id')) or 1,
            'currency': tx.get('currency') or payload.get('currency') or 'CNY',
            'channel_raw': payload.get('channel') or 'retail',
            'shop_id': as_int(payload.get('shop_id')),
            'external_order_no': tx.get('external_order_ref')
            or payload.get('external_order_no'),
            'order_date': tx.get('business_date') or (tx.get('occurred_at') or '')[:10],
            'delivered_at': payload.get('delivered_at') or tx.get('occurred_at'),
            'location_id': store_id and self._store_location(store_id) or as_int(
                payload.get('store_location_id')),
            'store_id': store_id,
            'register_id': as_int(tx.get('register_id')),
            'shift_id': as_int(tx.get('shift_id')),
            'original_refund_mode': 'original',
            'original_refund_channel': 'pos_original',
            'exchange_mode': payload.get('exchange_mode'),
            'line_type_id': None,
            'item_group_id': None,
        }

    def _store_location(self, store_id: int) -> int:
        for table, col in (('store_profiles', 'location_id'),
                           ('locations', 'id')):
            if not self._has_table(table):
                continue
            try:
                if table == 'store_profiles':
                    found = self._first(
                        'SELECT location_id FROM store_profiles WHERE store_id = ? LIMIT 1',
                        [store_id])
                    if found and as_int(found.get('location_id')):
                        return as_int(found.get('location_id'))
                else:
                    found = self._first(
                        'SELECT id FROM locations WHERE id = ? LIMIT 1', [store_id])
                    if found:
                        return store_id
            except Exception:  # noqa: BLE001
                continue
        return 0

    def _return_location(self, source: Dict[str, Any], params: Dict[str, Any],
                         payload: Dict[str, Any]) -> Dict[str, Any]:
        """退货地点优先级：规则指定 > BORIS 通店共享/退货中心 > 平台店铺默认 > 门店 profile > 请求值。"""
        explicit = as_int(params.get('location_id') or params.get('return_location_id'))
        if explicit:
            return {'location_id': explicit, 'reason': 'rule_action_location'}
        prefer_center = as_bool(params.get('prefer_return_center'), False) or (
            str(params.get('share_policy') or '') == 'shared')
        store_location = source.get('location_id') or 0
        if prefer_center and self._has_table('location_fulfillment_profiles'):
            profile = None
            if store_location:
                profile = self._first(
                    "SELECT * FROM location_fulfillment_profiles WHERE location_id = ? "
                    "AND status = 'active' LIMIT 1", [store_location])
            if not profile and source.get('store_id'):
                profile = self._first(
                    "SELECT * FROM location_fulfillment_profiles WHERE location_id IN "
                    "(SELECT location_id FROM store_profiles WHERE store_id = ?) "
                    "AND status = 'active' LIMIT 1", [source['store_id']]) \
                    if self._has_table('store_profiles') else None
            if profile:
                enabled = as_bool(profile.get('is_return_center_enabled'), False)
                shared = str(profile.get('share_policy') or '') == 'shared'
                to_loc = as_int(profile.get('return_to_location_id'))
                if enabled and to_loc:
                    return {'location_id': to_loc, 'reason': 'boris_return_center'}
                if shared and to_loc:
                    return {'location_id': to_loc, 'reason': 'boris_share_policy_shared'}
                if shared and store_location:
                    return {'location_id': store_location,
                            'reason': 'boris_share_policy_shared_store'}
        shop_id = source.get('shop_id')
        if shop_id and self._has_table('channel_shops'):
            shop = self._first('SELECT * FROM channel_shops WHERE id = ?', [shop_id])
            if shop and as_int(shop.get('default_return_location_id')):
                return {'location_id': as_int(shop.get('default_return_location_id')),
                        'reason': 'channel_shop_default_return_location'}
        if self._has_table('location_fulfillment_profiles') and store_location:
            profile = self._first(
                "SELECT * FROM location_fulfillment_profiles WHERE location_id = ? "
                "AND status = 'active' LIMIT 1", [store_location])
            if profile and as_int(profile.get('return_to_location_id')):
                return {'location_id': as_int(profile.get('return_to_location_id')),
                        'reason': 'location_fulfillment_profile_return_to'}
        if source.get('store_id') and self._has_table('store_profiles'):
            prof = self._first(
                'SELECT return_to_location_id FROM store_profiles WHERE store_id = ? LIMIT 1',
                [source['store_id']]) if table_has_column(
                self.ds, 'store_profiles', 'return_to_location_id') else None
            if prof and as_int(prof.get('return_to_location_id')):
                return {'location_id': as_int(prof.get('return_to_location_id')),
                        'reason': 'store_profile_return_to'}
        req_loc = as_int(payload.get('return_location_id') or payload.get('location_id'))
        if req_loc:
            return {'location_id': req_loc, 'reason': 'request_location'}
        if store_location:
            return {'location_id': store_location, 'reason': 'store_location'}
        order_loc = as_int((source.get('line') or {}).get('plant_location_id'))
        return {'location_id': order_loc or None, 'reason': 'fallback_none'}

    def _flatten_actions(self, actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for item in actions or []:
            if not isinstance(item, dict):
                continue
            if item.get('type') == 'batch':
                out.extend(self._flatten_actions(
                    list((item.get('params') or {}).get('actions') or [])))
            else:
                out.append(item)
        return out

    def _build_context(self, source: Dict[str, Any], payload: Dict[str, Any],
                       as_of: datetime) -> Dict[str, Any]:
        order_date = _parse_dt(source.get('order_date')) or as_of
        delivered = _parse_dt(source.get('delivered_at')) or order_date
        days_order = max(0, (as_of.date() - order_date.date()).days)
        days_delivered = max(0, (as_of.date() - delivered.date()).days)
        category_id = payload.get('category_id')
        if category_id is None and source.get('item_id') and self._has_table('items'):
            item = self._first('SELECT * FROM items WHERE id = ?', [source['item_id']])
            if item:
                category_id = item.get('category_id') or item.get('item_group_id')
                source['item_group_id'] = item.get('item_group_id')
        channel = _rule_channel(payload.get('rule_channel') or source.get('channel_raw'))
        return {
            'channel': channel,
            'shop_id': source.get('shop_id') or None,
            'order_source': payload.get('order_source') or source.get('source_type'),
            'days_since_delivered': payload.get('days_since_delivered',
                                                days_delivered),
            'days_since_order': payload.get('days_since_order', days_order),
            'category_id': category_id,
            'item_id': source.get('item_id'),
            'item_tag': payload.get('item_tag'),
            'is_opened': as_bool(payload.get('is_opened'), False),
            'is_quality_issue': as_bool(payload.get('is_quality_issue'), False),
            'order_fulfillment_type': payload.get('order_fulfillment_type') or 'delivery',
            'member_tier_rank': as_int(payload.get('member_tier_rank')),
            'store_location_id': as_int(payload.get('store_location_id'))
            or source.get('location_id') or None,
            'after_sale_type': str(payload.get('after_sale_type') or 'return'),
            'platform_arbitration_status': payload.get('platform_arbitration_status'),
            'external_order_no': source.get('external_order_no'),
            'refund_amount': source.get('amount'),
            'is_logistics_intercepted': as_bool(payload.get('is_logistics_intercepted')),
            'payment_status': payload.get('payment_status') or (
                (source.get('order') or {}).get('payment_status')),
        }

    def _decide(self, source: Dict[str, Any], payload: Dict[str, Any],
                as_of: datetime, trace_key: str) -> Dict[str, Any]:
        context = self._build_context(source, payload, as_of)
        channel = context['channel']
        result = self.policy.evaluate_rules(
            'after_sale', context, channel=channel,
            shop_id=source.get('shop_id') or None,
            biz_object_type=source['source_type'],
            biz_object_id=source['source_id'],
            biz_line_id=source.get('line_id'),
            trace_key=trace_key, persist=True, at=as_of.strftime('%Y-%m-%d'))
        if not result.get('matched'):
            raise OmniError('AFTER_SALE_POLICY_UNRESOLVED',
                            '未匹配任何售后策略（无策略 fail-closed）',
                            {'trace_key': trace_key}, http_status=409)
        actions = self._flatten_actions(result.get('actions') or [])
        after_sale_type = str(payload.get('after_sale_type') or 'return')
        if after_sale_type not in AFTER_SALE_TYPES:
            raise OmniError('AFTER_SALE_TYPE_INVALID', '售后类型非法',
                            {'after_sale_type': after_sale_type}, http_status=400)
        allow_return = None
        deny_action = None
        exchange_action = None
        route_params: Optional[Dict[str, Any]] = None
        refund_params: Optional[Dict[str, Any]] = None
        inspect_params: Optional[Dict[str, Any]] = None
        sync_params: Optional[Dict[str, Any]] = None
        for action in actions:
            atype = str(action.get('type') or '')
            params = dict(action.get('params') or {})
            if atype == 'allow_return':
                allow_return = params
            elif atype == 'deny_return':
                deny_action = params
            elif atype == 'allow_exchange':
                exchange_action = params
            elif atype == 'route_return_location':
                route_params = params
            elif atype == 'refund_mode':
                refund_params = params
            elif atype == 'require_inspection':
                inspect_params = params
            elif atype == 'require_platform_sync':
                sync_params = params
        window_days = None
        if allow_return is not None:
            raw_window = allow_return.get('window_days',
                                          allow_return.get('max_days_since_delivered'))
            if raw_window is not None:
                window_days = as_int(raw_window, DEFAULT_WINDOW_DAYS)
        days_delivered = context['days_since_delivered']
        can_exchange = after_sale_type == 'exchange' and exchange_action is not None \
            and as_bool(exchange_action.get('allowed'), True)
        can_return = after_sale_type in ('return', 'exchange') and allow_return is not None
        if allow_return is not None and isinstance(allow_return.get('allowed'), bool):
            can_return = can_return and allow_return.get('allowed')
        can_return = can_return and after_sale_type != 'refund_only' or (
            after_sale_type == 'refund_only' and allow_return is not None)
        rejection_code = None
        rejection_message = None
        if deny_action is not None:
            rejection_code = deny_action.get('reason_code') or 'AFTER_SALE_POLICY_DENIED'
            rejection_message = deny_action.get('message') or '策略拒绝售后'
        elif window_days is not None and as_int(days_delivered) > window_days:
            rejection_code = 'AFTER_SALE_WINDOW_EXPIRED'
            rejection_message = '已超过售后可退换窗口（%s 天）' % window_days
        elif after_sale_type == 'exchange' and not can_exchange:
            rejection_code = 'AFTER_SALE_EXCHANGE_NOT_ALLOWED'
            rejection_message = '当前策略不允许换货'
        elif after_sale_type == 'return' and not can_return:
            rejection_code = 'AFTER_SALE_RETURN_NOT_ALLOWED'
            rejection_message = '当前策略不允许退货'
        route = self._return_location(source, route_params or {}, payload) \
            if after_sale_type in ('return', 'exchange') else {
            'location_id': as_int(payload.get('return_location_id'))
            or as_int(payload.get('location_id')) or None,
            'reason': 'refund_only',
        }
        refund_mode = str((refund_params or {}).get('mode')
                          or (refund_params or {}).get('refund_mode')
                          or 'original')
        if refund_mode not in REFUND_MODES:
            refund_mode = 'original'
        refund_channel = (refund_params or {}).get('channel') \
            or (refund_params or {}).get('refund_channel')
        if not refund_channel:
            refund_channel = ('pos_original' if source['source_type'] == 'retail_transaction'
                              else 'online_original') if refund_mode == 'original' else (
                'cash' if refund_mode == 'offline' else 'manual')
        if inspect_params is not None and inspect_params.get('required') is not None:
            require_inspection = as_bool(inspect_params.get('required'), True)
        else:
            require_inspection = after_sale_type != 'refund_only'
        is_platform_order = bool(source.get('shop_id') and source.get('external_order_no'))
        if sync_params is not None and sync_params.get('required') is not None:
            require_platform_sync = as_bool(sync_params.get('required'), False) \
                or is_platform_order
        else:
            require_platform_sync = is_platform_order
        if payload.get('require_platform_sync') is not None:
            require_platform_sync = as_bool(payload.get('require_platform_sync'))
        if payload.get('require_inspection') is not None:
            require_inspection = as_bool(payload.get('require_inspection'))
        sla_hours = as_int(payload.get('platform_sla_hours'),
                           as_int((sync_params or {}).get('sla_hours'),
                                  DEFAULT_PLATFORM_SLA_HOURS))
        platform_due_at = payload.get('platform_due_at')
        if not platform_due_at and require_platform_sync:
            platform_due_at = (as_of + timedelta(hours=max(sla_hours, 1))).strftime(
                '%Y-%m-%d %H:%M:%S')
        threshold = as_float((refund_params or {}).get('approval_threshold'),
                             DEFAULT_APPROVAL_THRESHOLD)
        hits = []
        for hit in result.get('hits') or []:
            if not isinstance(hit, dict):
                continue
            hits.append({
                'rule_id': hit.get('rule_id'),
                'rule_key': hit.get('rule_key'),
                'rule_version': hit.get('rule_version'),
            })
        return {
            'decision': 'rejected' if rejection_code else 'accepted',
            'can_return': bool(can_return) and not rejection_code,
            'can_exchange': bool(can_exchange) and not rejection_code,
            'after_sale_type': after_sale_type,
            'refund_mode': refund_mode,
            'refund_channel': refund_channel,
            'require_inspection': bool(require_inspection),
            'require_platform_sync': bool(require_platform_sync),
            'return_location_id': route.get('location_id'),
            'return_location_reason': route.get('reason'),
            'window_days': window_days,
            'days_since_delivered': days_delivered,
            'rejection_code': rejection_code,
            'rejection_message': rejection_message,
            'rule_ids': [hit.get('rule_id') for hit in hits],
            'rule_hits': hits,
            'rule_outcome': result.get('outcome'),
            'trace_key': result.get('trace_key') or trace_key,
            'platform_due_at': platform_due_at,
            'platform_after_sale_no': payload.get('platform_after_sale_no'),
            'approval_threshold': threshold,
            'external_order_no': source.get('external_order_no'),
            'shop_id': source.get('shop_id'),
        }

    # ------------------------------------------------------------------ case helpers
    def _case_type_id(self, code: str) -> int:
        if not self._has_table('case_types'):
            raise OmniError('CASE_TYPE_NOT_FOUND', 'case_types 表不存在',
                            {'code': code}, http_status=500)
        found = self._first(
            'SELECT id FROM case_types WHERE tenant_id = ? AND code = ?',
            [tenant_id(), code]) or self._first(
            'SELECT id FROM case_types WHERE code = ?', [code])
        if not found:
            raise OmniError('CASE_TYPE_NOT_FOUND', '售后 case 类型未配置',
                            {'code': code}, http_status=500)
        return as_int(found.get('id'))

    def _case_no(self, prefix: str = 'AS') -> str:
        return '%s%s%s' % (prefix, datetime.now().strftime('%y%m%d%H%M%S'),
                           uuid.uuid4().hex[:4].upper())

    def _get_case(self, case_id: Any) -> Dict[str, Any]:
        found = self._first(
            'SELECT * FROM cases WHERE id = ? AND tenant_id = ?',
            [as_int(case_id), tenant_id()]) or self._first(
            'SELECT * FROM cases WHERE id = ?', [as_int(case_id)])
        if not found:
            raise OmniError('CASE_NOT_FOUND', '售后 case 不存在',
                            {'case_id': case_id}, http_status=404)
        return found

    def _after_sale_case(self, case_id: Any) -> Dict[str, Any]:
        case = self._get_case(case_id)
        if str(case.get('case_type_code') or '') != AFTER_SALE_CASE_TYPE:
            raise OmniError('CASE_NOT_AFTER_SALE', '该 case 不是售后 case',
                            {'case_id': case_id,
                             'case_type_code': case.get('case_type_code')},
                            http_status=400)
        return case

    def _make_task(self, code: str, title: str, kind: str,
                   inputs: Dict[str, Any], moment: str, priority: str = 'P1',
                   description: str = '') -> str:
        if not self._has_table('tasks'):
            return ''
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = self._first('SELECT id FROM tasks WHERE code = ?', [code])
            if existing:
                return str(existing.get('id'))
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': description or title,
            'type': 'task', 'status': 'pending', 'priority': priority,
            'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(_mask_pii(inputs or {})),
            'created_at': moment, 'created_by': 'system:omni',
        }
        try:
            self._insert('tasks', row)
        except Exception:  # noqa: BLE001
            return ''
        return code

    def _finish_task(self, code: str, moment: str,
                     outputs: Optional[Dict[str, Any]] = None) -> None:
        if not code or not self._has_table('tasks') or not table_has_column(
                self.ds, 'tasks', 'code'):
            return
        found = self._first('SELECT * FROM tasks WHERE code = ?', [code])
        if not found:
            return
        values: Dict[str, Any] = {'status': 'done', 'updated_at': moment}
        if outputs is not None and table_has_column(self.ds, 'tasks', 'outputs'):
            values['outputs'] = dumps_json(_mask_pii(outputs))
        if table_has_column(self.ds, 'tasks', 'completed_at'):
            values['completed_at'] = moment
        self._update('tasks', found.get('id'), values)

    # ------------------------------------------------------------------ 创建售后
    def create_after_sale(self, payload: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        source = self._load_source(payload)
        platform_no = str(payload.get('platform_after_sale_no') or '').strip()
        request_seq = payload.get('request_seq')
        external_ref = platform_no
        if not external_ref and request_seq is not None:
            external_ref = 'idem:%s:%s:%s:%s' % (
                source['source_type'], source['source_id'],
                source.get('line_id') or 0, request_seq)
        if not external_ref:
            source_key = str(payload.get('idempotency_key') or '').strip()
            external_ref = source_key or ('idem:%s:%s:%s:%s' % (
                source['source_type'], source['source_id'],
                source.get('line_id') or 0, uuid.uuid4().hex[:12]))
        existing = self._first(
            'SELECT * FROM cases WHERE tenant_id = ? AND case_type_code = ? '
            'AND external_ref = ? ORDER BY id ASC LIMIT 1',
            [tenant_id(), AFTER_SALE_CASE_TYPE, external_ref])
        if existing:
            detail = self.get_after_sale(existing.get('id'))
            detail['idempotent'] = True
            return detail
        raw_as_of = payload.get('as_of') or payload.get('now')
        as_of = _parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()
        moment = as_of.strftime('%Y-%m-%d %H:%M:%S')
        case_no = self._case_no('AS')
        trace_key = 'after_sale:%s' % case_no
        decision = self._decide(source, payload, as_of, trace_key)
        channel_key = str(payload.get('entry_channel')
                          or payload.get('source_channel')
                          or source.get('channel_raw') or 'api').strip().lower()
        case_channel = CASE_CHANNEL_MAP.get(channel_key, 'API')
        case_type_id = self._case_type_id(AFTER_SALE_CASE_TYPE)
        rejected = decision['decision'] == 'rejected'
        status = 'cancelled' if rejected else 'open'
        row = {
            'case_no': case_no, 'case_type_id': case_type_id,
            'case_type_code': AFTER_SALE_CASE_TYPE,
            'source_object_type': source['source_type'],
            'source_object_id': str(source['source_id']),
            'source_doc_no': source.get('order_no'),
            'channel': case_channel,
            'title': '售后申请 %s' % source.get('order_no'),
            'description': str(payload.get('description') or '')[:2000],
            'reason_code': payload.get('reason_code') or (
                'after_sale_%s' % decision['after_sale_type']),
            'reason_text': payload.get('reason_text') or payload.get('reason') or '',
            'severity': 'major' if rejected else (payload.get('severity') or 'minor'),
            'status': status, 'stage': 'triage',
            'owner_user_id': payload.get('default_owner_user_id') or payload.get('owner_user_id'),
            'org_id': source.get('org_id'),
            'currency': source.get('currency'),
            'total_qty': source.get('qty'),
            'total_amount': source.get('amount'),
            'opened_at': moment, 'opened_by': str(actor or 'system:omni'),
            'due_at': decision.get('platform_due_at'),
            'resolved_at': moment if rejected else None,
            'resolved_by': str(actor or 'system:omni') if rejected else None,
            'resolution_note': decision.get('rejection_code') if rejected else None,
            'external_ref': external_ref,
            'remark': 'after_sale',
            'created_at': moment, 'created_by': str(actor or 'system:omni'),
            'updated_by': str(actor or 'system:omni'),
            'updated_at': moment, 'tenant_id': tenant_id(),
        }
        case_id = self._insert('cases', row)
        snapshot = dict(decision)
        snapshot.update({
            'case_no': case_no, 'source_type': source['source_type'],
            'source_id': source['source_id'], 'line_id': source.get('line_id'),
            'item_id': source.get('item_id'), 'qty': source.get('qty'),
            'amount': source.get('amount'), 'currency': source.get('currency'),
            'org_id': source.get('org_id'), 'external_ref': external_ref,
            'shop_id': source.get('shop_id'),
            'external_order_no': source.get('external_order_no'),
            'return_location_reason': decision.get('return_location_reason'),
        })
        self._audit(case_id, STATE_PREJUDGE, snapshot, actor=actor,
                    moment=moment)
        if rejected:
            self._audit(case_id, STATE_REJECTED, {
                'reason_code': decision.get('rejection_code'),
                'reason_text': decision.get('rejection_message'),
            }, actor=actor, moment=moment)
        else:
            self._emit(case_id, EVENT_REQUESTED, {
                'case_id': case_id, 'sales_order_id': source['source_id']
                if source['source_type'] == 'sales_order' else None,
                'return_order_id': None, 'refund_mode': None,
            }, actor=actor, moment=moment)
            if decision.get('require_platform_sync'):
                self._audit(case_id, STATE_PLATFORM_SYNC, {
                    'status': 'pending',
                    'external_after_sale_no': decision.get('platform_after_sale_no'),
                    'due_at': decision.get('platform_due_at'),
                    'shop_id': decision.get('shop_id'),
                }, actor=actor, moment=moment)
                self._make_task(
                    'after_sale_deadline:%s' % case_id,
                    '平台售后时效跟进：%s' % case_no,
                    'channel_after_sale_deadline',
                    {'case_id': case_id, 'case_no': case_no,
                     'shop_id': decision.get('shop_id'),
                     'external_after_sale_no': decision.get('platform_after_sale_no'),
                     'due_at': decision.get('platform_due_at')},
                    moment, priority='P1')
        detail = self.get_after_sale(case_id)
        detail['idempotent'] = False
        if (not rejected and as_bool(payload.get('auto_create'), False)
                and decision.get('can_return')):
            approved = self.approve_after_sale(
                case_id, {'auto': True,
                          'exchange_mode': source.get('exchange_mode')},
                actor=actor)
            approved['idempotent'] = False
            return approved
        return detail

    # ------------------------------------------------------------------ 查询详情
    def get_after_sale(self, case_id: Any) -> Dict[str, Any]:
        case = self._after_sale_case(case_id)
        events = self._events(case_id)
        prejudge_ev = self._latest(events, STATE_PREJUDGE)
        approved_ev = self._latest(events, STATE_APPROVED)
        rejected_ev = self._latest(events, STATE_REJECTED)
        inspected_ev = self._latest(events, STATE_INSPECTED)
        refunds = self._collect_refunds(events)
        platform = self._platform_block(case, events, prejudge_ev)
        core = {
            'id': case.get('id'), 'case_no': case.get('case_no'),
            'case_type_code': case.get('case_type_code'),
            'status': case.get('status'), 'stage': case.get('stage'),
            'channel': case.get('channel'),
            'source_object_type': case.get('source_object_type'),
            'source_object_id': case.get('source_object_id'),
            'source_doc_no': case.get('source_doc_no'),
            'title': case.get('title'), 'reason_code': case.get('reason_code'),
            'reason_text': case.get('reason_text'),
            'currency': case.get('currency'), 'total_qty': case.get('total_qty'),
            'total_amount': case.get('total_amount'),
            'owner_user_id': case.get('owner_user_id'),
            'due_at': case.get('due_at'), 'external_ref': case.get('external_ref'),
            'parent_case_id': case.get('parent_case_id'),
            'resolution_note': case.get('resolution_note'),
            'opened_at': case.get('opened_at'), 'resolved_at': case.get('resolved_at'),
            'created_at': case.get('created_at'),
        }
        return {
            'case': core,
            'prejudge': (prejudge_ev or {}).get('payload'),
            'execution': (approved_ev or {}).get('payload'),
            'rejection': (rejected_ev or {}).get('payload'),
            'inspection': (inspected_ev or {}).get('payload'),
            'refunds': refunds,
            'platform': platform,
            'events': [{'action': ev['action'], 'payload': ev['payload'],
                        'at': ev['at']} for ev in events
                       if str(ev.get('action') or '').startswith('omni.after_sale.')],
        }

    def _collect_refunds(self, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        latest: Dict[int, Dict[str, Any]] = {}
        for ev in events:
            if ev.get('action') != STATE_REFUND:
                continue
            field = str(ev.get('field_name') or '')
            if not field.startswith('refund:'):
                continue
            try:
                seq = int(field.split(':', 1)[1])
            except ValueError:
                continue
            latest[seq] = dict(ev.get('payload') or {})
        return [latest[seq] for seq in sorted(latest)]

    def _platform_block(self, case: Dict[str, Any], events: List[Dict[str, Any]],
                        prejudge_ev: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        snapshot = (prejudge_ev or {}).get('payload') or {}
        required = bool(snapshot.get('require_platform_sync'))
        due_at = snapshot.get('platform_due_at') or case.get('due_at')
        sync_ev = self._latest(events, STATE_PLATFORM_SYNC)
        overdue_ev = self._latest(events, STATE_PLATFORM_OVERDUE)
        sync_state = str((sync_ev or {}).get('payload', {}).get('status')
                         or ('pending' if required else 'not_required'))
        as_of = _parse_dt(now()) or datetime.now()
        due_dt = _parse_dt(due_at)
        seconds_remaining = None
        overdue = False
        if due_dt is not None:
            seconds_remaining = int((due_dt - as_of).total_seconds())
            overdue = seconds_remaining < 0 and bool(required)
        if overdue_ev is not None:
            overdue = True
        return {
            'required': required,
            'status': 'overdue' if overdue and sync_state != 'synced' else sync_state,
            'external_after_sale_no': snapshot.get('platform_after_sale_no'),
            'shop_id': snapshot.get('shop_id'),
            'due_at': due_at,
            'seconds_remaining': seconds_remaining,
            'overdue': overdue,
            'escalated': overdue_ev is not None,
            'arbitration_case_id': (overdue_ev or {}).get('payload', {}).get(
                'arbitration_case_id'),
            'arbitration_task_id': (overdue_ev or {}).get('payload', {}).get(
                'task_id'),
        }

    # ------------------------------------------------------------------ 审核通过 / 生成执行单
    def approve_after_sale(self, case_id: Any, payload: Dict[str, Any],
                           actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        events = self._events(case_id)
        if self._latest(events, STATE_REJECTED):
            raise OmniError('AFTER_SALE_ALREADY_REJECTED', '售后申请已被拒绝，不可审核通过',
                            {'case_id': case.get('id')}, http_status=409)
        approved_ev = self._latest(events, STATE_APPROVED)
        if approved_ev:
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = True
            return detail
        if not self._latest(events, STATE_PREJUDGE):
            raise OmniError('AFTER_SALE_PREJUDGE_MISSING', '缺少售后预判快照',
                            {'case_id': case.get('id')}, http_status=409)
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()).strftime(
            '%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        threshold = as_float(payload.get('approval_threshold'),
                             as_float(snapshot.get('approval_threshold'),
                                      DEFAULT_APPROVAL_THRESHOLD))
        amount = as_float(snapshot.get('amount'), 0.0)
        approved_flag = payload.get('approved')
        explicit_ok = as_bool(approved_flag, True) if approved_flag is not None else (
            as_bool(payload.get('auto'), False))
        if amount > threshold + EPS and not explicit_ok:
            task_code = self._make_task(
                'after_sale_approval:%s' % case.get('id'),
                '售后金额超阈值待审批：%s' % case.get('case_no'),
                'channel_order_exception',
                {'case_id': case.get('id'), 'case_no': case.get('case_no'),
                 'amount': amount, 'threshold': threshold,
                 'currency': snapshot.get('currency')},
                moment, priority='P1')
            detail = self.get_after_sale(case.get('id'))
            detail['pending_approval'] = True
            detail['approval_task_id'] = task_code
            detail['threshold'] = threshold
            return detail
        after_sale_type = str(snapshot.get('after_sale_type') or 'return')
        execution: Dict[str, Any] = {
            'after_sale_type': after_sale_type,
            'return_order_id': None, 'return_order_no': None,
            'document_category': None, 'lines': [],
            'return_location_id': snapshot.get('return_location_id'),
            'refund_mode': snapshot.get('refund_mode'),
            'require_inspection': snapshot.get('require_inspection'),
            'approved_amount': amount,
        }
        if after_sale_type in ('return', 'exchange'):
            if snapshot.get('source_type') == 'retail_transaction':
                created = self._create_retail_return(case, snapshot, payload,
                                                     actor_name, moment, after_sale_type)
            else:
                category = 'return' if after_sale_type == 'return' else 'exchange'
                created = self._create_return_order(case, snapshot, payload,
                                                    actor_name, moment, category)
            execution.update(created)
        self._update('cases', case.get('id'), {
            'stage': 'resolution', 'updated_by': actor_name, 'updated_at': moment,
        })
        approved_payload = dict(execution)
        approved_payload.update({
            'auto': as_bool(payload.get('auto'), False),
            'approved_by': actor_name, 'approved_at': moment,
        })
        self._audit(case.get('id'), STATE_APPROVED, approved_payload,
                    actor=actor_name, moment=moment)
        self._emit(case.get('id'), EVENT_APPROVED, {
            'case_id': case.get('id'), 'case_no': case.get('case_no'),
            'after_sale_type': after_sale_type,
            'return_order_id': execution.get('return_order_id'),
            'retail_return_id': execution.get('retail_return_id'),
            'refund_mode': snapshot.get('refund_mode'),
        }, actor=actor_name, moment=moment)
        self._finish_task('after_sale_approval:%s' % case.get('id'), moment,
                          {'approved': True, 'case_id': case.get('id')})
        if as_bool(snapshot.get('require_inspection'), False) and \
                after_sale_type in ('return', 'exchange'):
            self._make_task(
                'after_sale_inspect:%s' % case.get('id'),
                '售后退回验货：%s' % case.get('case_no'),
                'return_inspect',
                {'case_id': case.get('id'), 'case_no': case.get('case_no'),
                 'return_order_id': execution.get('return_order_id'),
                 'retail_return_id': execution.get('retail_return_id'),
                 'location_id': execution.get('return_location_id'),
                 'qty': snapshot.get('qty'), 'item_id': snapshot.get('item_id'),
                 'source_type': snapshot.get('source_type'),
                 'source_id': snapshot.get('source_id')},
                moment, priority='P1')
        detail = self.get_after_sale(case.get('id'))
        detail['idempotent'] = False
        detail['pending_approval'] = False
        return detail

    def reject_after_sale(self, case_id: Any, payload: Dict[str, Any],
                          actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        reason_code = str(payload.get('reason_code') or '').strip()
        if not reason_code:
            raise OmniError('AFTER_SALE_REJECT_REASON_REQUIRED', '拒绝售后必须填写原因码',
                            {'case_id': case.get('id')}, http_status=400)
        events = self._events(case.get('id'))
        if self._latest(events, STATE_REJECTED):
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = True
            return detail
        if self._latest(events, STATE_APPROVED):
            raise OmniError('AFTER_SALE_ALREADY_APPROVED', '售后申请已审核通过，不可拒绝',
                            {'case_id': case.get('id')}, http_status=409)
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()).strftime(
            '%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        reason_text = str(payload.get('reason_text') or payload.get('message') or '')
        self._update('cases', case.get('id'), {
            'status': 'cancelled', 'stage': 'triage',
            'resolved_at': moment, 'resolved_by': actor_name,
            'resolution_note': reason_code[:100],
            'updated_by': actor_name, 'updated_at': moment,
        })
        self._audit(case.get('id'), STATE_REJECTED, {
            'reason_code': reason_code, 'reason_text': reason_text,
            'rejected_by': actor_name, 'rejected_at': moment,
        }, actor=actor_name, moment=moment)
        for code in ('after_sale_approval:%s' % case.get('id'),
                     'after_sale_inspect:%s' % case.get('id'),
                     'after_sale_deadline:%s' % case.get('id')):
            self._finish_task(code, moment, {'rejected': True,
                                             'reason_code': reason_code})
        detail = self.get_after_sale(case.get('id'))
        detail['idempotent'] = False
        return detail

    def _doc_type_id(self, category: str) -> int:
        if not self._has_table('type_definitions'):
            return 0
        found = self._first(
            'SELECT id FROM type_definitions WHERE document_category = ? '
            'ORDER BY id ASC LIMIT 1', [category])
        if not found:
            found = self._first(
                'SELECT id FROM type_definitions ORDER BY id ASC LIMIT 1')
        return as_int((found or {}).get('id'))

    def _line_type_id(self, snapshot: Dict[str, Any], doc_type_id: int) -> int:
        line = self._first(
            'SELECT line_type_id FROM sales_order_lines WHERE id = ?',
            [as_int(snapshot.get('line_id'))]) if snapshot.get('line_id') else None
        if line and as_int(line.get('line_type_id')):
            return as_int(line.get('line_type_id'))
        return doc_type_id

    def _create_return_order(self, case: Dict[str, Any], snapshot: Dict[str, Any],
                             payload: Dict[str, Any], actor: str, moment: str,
                             category: str) -> Dict[str, Any]:
        case_id = as_int(case.get('id'))
        case_no = str(case.get('case_no') or ('AS%s' % case_id))
        source_order_id = as_int(snapshot.get('source_id'))
        existing = self._first(
            'SELECT id, order_no FROM sales_orders WHERE tenant_id = ? '
            'AND source_order_id = ? AND customer_po_no = ? ORDER BY id ASC LIMIT 1',
            [tenant_id(), source_order_id, case_no])
        if existing:
            return {
                'return_order_id': as_int(existing.get('id')),
                'return_order_no': existing.get('order_no'),
                'document_category': category,
                'lines': self._execution_lines(as_int(existing.get('id'))),
                'execution_idempotent': True,
            }
        source_order = self._first(
            'SELECT * FROM sales_orders WHERE id = ?', [source_order_id]) or {}
        doc_type_id = self._doc_type_id(category)
        amount = as_float(snapshot.get('amount'), 0.0)
        prefix = 'ASR' if category == 'return' else 'ASE'
        order_no = '%s%s' % (prefix, case_no)
        location_id = as_int(payload.get('return_location_id')
                             or snapshot.get('return_location_id'))
        disposition = str(payload.get('inventory_disposition')
                          or ('restock' if category == 'return' else 'inspection'))
        if disposition not in RETURN_DISPOSITIONS:
            disposition = 'restock' if category == 'return' else 'inspection'
        order_row = {
            'order_no': order_no, 'document_type_id': doc_type_id or 1,
            'order_date': moment[:10],
            'project_id': source_order.get('project_id'),
            'contract_id': source_order.get('contract_id'),
            'customer_account_id': source_order.get('customer_account_id') or 1,
            'bill_to_account_id': source_order.get('bill_to_account_id'),
            'payer_account_id': source_order.get('payer_account_id'),
            'org_id': source_order.get('org_id') or snapshot.get('org_id') or 1,
            'sales_org_id': source_order.get('sales_org_id')
            or source_order.get('org_id') or 1,
            'currency_id': source_order.get('currency_id')
            or snapshot.get('currency') or 'CNY',
            'exchange_rate': source_order.get('exchange_rate') or 1,
            'status': 'confirmed',
            'customer_po_no': case_no,
            'source_order_id': source_order_id,
            'source_order_no': snapshot.get('order_no')
            or source_order.get('order_no'),
            'description': '售后%s单 %s' % ('退货' if category == 'return' else '换货',
                                            case_no),
            'net_amount': amount, 'gross_amount': amount,
            'channel': source_order.get('channel'),
            'order_source': 'after_sale',
            'refund_mode': snapshot.get('refund_mode'),
            'exchange_mode': snapshot.get('exchange_mode'),
            'tenant_id': tenant_id(),
            'created_at': moment, 'updated_at': moment,
        }
        new_order_id = self._insert('sales_orders', order_row)
        line_row = {
            'order_id': new_order_id, 'line_no': 1,
            'line_type_id': self._line_type_id(snapshot, doc_type_id) or 1,
            'item_id': as_int(snapshot.get('item_id')) or None,
            'description': '售后行 %s' % case_no,
            'qty': as_float(snapshot.get('qty'), 1.0),
            'uom_id': as_int(payload.get('uom_id')) or 1,
            'unit_price': as_float(snapshot.get('amount'), 0.0)
            / max(as_float(snapshot.get('qty'), 1.0), 1.0),
            'net_amount': amount,
            'plant_location_id': location_id or None,
            'reference_line_id': as_int(snapshot.get('line_id')) or None,
            'return_reason': case.get('reason_code'),
            'inventory_disposition': disposition,
            'replacement_action': 'replacement' if category == 'exchange' else None,
            'tenant_id': tenant_id(),
        }
        new_line_id = self._insert('sales_order_lines', line_row)
        return {
            'return_order_id': new_order_id,
            'return_order_no': order_no,
            'document_category': category,
            'lines': [{'id': new_line_id, 'line_no': 1,
                       'item_id': line_row['item_id'],
                       'qty': line_row['qty'],
                       'inventory_disposition': disposition,
                       'replacement_action': line_row['replacement_action']}],
            'execution_idempotent': False,
        }

    def _execution_lines(self, order_id: int) -> List[Dict[str, Any]]:
        try:
            found = rows(
                self.ds,
                'SELECT id, line_no, item_id, qty, inventory_disposition, '
                'replacement_action FROM sales_order_lines WHERE order_id = ? '
                'ORDER BY id ASC', [order_id])
        except Exception:  # noqa: BLE001
            return []
        return [{'id': as_int(x.get('id')), 'line_no': as_int(x.get('line_no')),
                 'item_id': as_int(x.get('item_id')), 'qty': as_float(x.get('qty')),
                 'inventory_disposition': x.get('inventory_disposition'),
                 'replacement_action': x.get('replacement_action')} for x in found]

    def _create_retail_return(self, case: Dict[str, Any], snapshot: Dict[str, Any],
                              payload: Dict[str, Any], actor: str, moment: str,
                              after_sale_type: str) -> Dict[str, Any]:
        case_id = as_int(case.get('id'))
        case_no = str(case.get('case_no') or ('AS%s' % case_id))
        existing = None
        if self._has_table('retail_returns'):
            existing = self._first(
                "SELECT id, return_no FROM retail_returns WHERE tenant_id = ? "
                "AND device_id = 'omni_as' AND local_seq = ? LIMIT 1",
                [tenant_id(), case_id])
        if existing:
            return {
                'retail_return_id': as_int(existing.get('id')),
                'return_no': existing.get('return_no'),
                'document_category': 'return',
                'lines': [],
                'execution_idempotent': True,
            }
        tx_id = as_int(snapshot.get('source_id'))
        tx = self._first('SELECT * FROM retail_transactions WHERE id = ?', [tx_id]) or {}
        store_id = as_int(tx.get('store_id')) or as_int(payload.get('store_id')) or 1
        amount = as_float(snapshot.get('amount'), 0.0)
        return_no = 'AS%s' % case_no
        header = {
            'store_id': store_id,
            'original_store_id': as_int(tx.get('store_id')) or store_id,
            'register_id': as_int(tx.get('register_id')) or 1,
            'shift_id': as_int(tx.get('shift_id')) or 1,
            'business_date': moment[:10],
            'return_no': return_no,
            'device_id': 'omni_as',
            'local_seq': case_id,
            'original_transaction_id': tx_id,
            'return_type': 'customer',
            'status': 'approved',
            'refund_tender_mode': 'override' if snapshot.get('refund_mode') != 'original'
            else 'same_as_original',
            'refund_total': amount,
            'occurred_at': moment, 'submitted_at': moment,
            'operated_by_employee_id': as_int(tx.get('operated_by_employee_id')) or 1,
            'created_at': moment, 'created_by': actor, 'updated_at': moment,
            'updated_by': actor, 'tenant_id': tenant_id(),
        }
        return_id = self._insert('retail_returns', header)
        disposition = str(payload.get('inventory_disposition') or 'restock')
        if disposition not in RETURN_DISPOSITIONS:
            disposition = 'restock'
        line = {
            'retail_return_id': return_id, 'line_no': 1,
            'original_line_id': as_int(snapshot.get('line_id')) or None,
            'item_id': as_int(snapshot.get('item_id')) or None,
            'uom_id': as_int(payload.get('uom_id')) or 1,
            'quantity': as_float(snapshot.get('qty'), 1.0),
            'unit_price': as_float(snapshot.get('amount'), 0.0)
            / max(as_float(snapshot.get('qty'), 1.0), 1.0),
            'line_refund_amount': amount,
            'reason_code': case.get('reason_code'),
            'inventory_disposition': disposition,
            'tenant_id': tenant_id(),
        }
        line_id = self._insert('retail_return_lines', line)
        return {
            'retail_return_id': return_id,
            'return_no': return_no,
            'document_category': 'return' if after_sale_type == 'return' else 'exchange',
            'lines': [{'id': line_id, 'line_no': 1,
                       'item_id': line.get('item_id'), 'qty': line['quantity'],
                       'inventory_disposition': disposition}],
            'execution_idempotent': False,
        }

    # ------------------------------------------------------------------ 验货 / 库存回补
    def _txn_type_id(self) -> int:
        for table in ('inventory_transaction_types', 'inventory_transaction_type'):
            if not self._has_table(table):
                continue
            try:
                found = rows(self.ds, 'SELECT id, code FROM %s ORDER BY id ASC' % table)
            except Exception:  # noqa: BLE001
                continue
            if not found:
                continue
            by_code = {str(item.get('code') or '').upper(): as_int(item.get('id'))
                       for item in found}
            for code in ('RCV_RETURN', 'RETURN_IN', 'RCV_PO', 'OPENING'):
                if by_code.get(code):
                    return by_code[code]
            return as_int(found[0].get('id'))
        return 1

    def _ledger_by_event_key(self, event_key: str) -> Optional[Dict[str, Any]]:
        where = 'source_event_key = ?'
        params = [event_key]
        if 'tenant_id' in self._cols('inventory_transactions'):
            where = 'tenant_id = ? AND ' + where
            params = [tenant_id()] + params
        return self._first(
            'SELECT id FROM inventory_transactions WHERE %s LIMIT 1' % where,
            params)

    def _post_inbound(self, case_id: int, snapshot: Dict[str, Any],
                      payload: Dict[str, Any], moment: str, actor: str,
                      movements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """库存回补/隔离/报损。movements: [{qty, stock_status|None, kind}]。"""
        if not movements or not self._has_table('inventory_transactions'):
            return []
        org_id = as_int(snapshot.get('org_id')) or 1
        item_id = as_int(payload.get('item_id')) or as_int(snapshot.get('item_id'))
        uom_id = as_int(payload.get('uom_id')) or 1
        location_id = as_int(payload.get('location_id')
                             or payload.get('return_location_id')
                             or snapshot.get('return_location_id'))
        source_line_id = as_int(snapshot.get('line_id')) or 0
        txn_type_id = self._txn_type_id()
        postings: List[Dict[str, Any]] = []
        for idx, move in enumerate(movements):
            qty = as_float(move.get('qty'), 0.0)
            if qty <= EPS:
                continue
            kind = str(move.get('kind') or 'sellable')
            stock_status = move.get('stock_status')
            if not stock_status:
                postings.append({'kind': kind, 'qty': qty, 'stock_status': None,
                                 'posted': False, 'reason': 'scrap'})
                continue
            if not location_id or not item_id:
                postings.append({'kind': kind, 'qty': qty,
                                 'stock_status': stock_status, 'posted': False,
                                 'reason': 'missing_location_or_item'})
                continue
            event_key = 'after_sale:%s:inspect:%s' % (case_id, kind)
            dup = self._ledger_by_event_key(event_key)
            if dup:
                postings.append({'kind': kind, 'qty': qty,
                                 'stock_status': stock_status, 'posted': True,
                                 'idempotent': True,
                                 'transaction_id': as_int(dup.get('id')),
                                 'location_id': location_id})
                continue
            balance = None
            if self._has_table('inventory_balances'):
                balance_where = (
                    "org_id = ? AND location_id = ? AND item_id = ? AND batch_id = 0 "
                    "AND stock_status = ? AND stock_segment_type = 'owned'")
                balance_params = [org_id, location_id, item_id, stock_status]
                if 'tenant_id' in self._cols('inventory_balances'):
                    balance_where = 'tenant_id = ? AND ' + balance_where
                    balance_params = [tenant_id()] + balance_params
                balance = self._first(
                    'SELECT id, qty_on_hand FROM inventory_balances WHERE %s '
                    'LIMIT 1' % balance_where, balance_params)
                if balance:
                    self._update('inventory_balances', balance.get('id'), {
                        'qty_on_hand': as_float(balance.get('qty_on_hand'), 0.0) + qty,
                        'updated_at': moment,
                    })
                else:
                    self._insert('inventory_balances', {
                        'org_id': org_id, 'location_id': location_id,
                        'item_id': item_id, 'batch_id': 0,
                        'stock_status': stock_status, 'qty_on_hand': qty,
                        'qty_reserved': 0, 'stock_segment_type': 'owned',
                        'updated_at': moment, 'tenant_id': tenant_id(),
                    })
            txn_no = 'AS%s-%s%d' % (case_id, kind[:2].upper(), idx)
            txn_row = {
                'transaction_no': txn_no[:30],
                'transaction_type_id': txn_type_id,
                'transaction_date': moment,
                'org_id': org_id, 'location_id': location_id,
                'item_id': item_id, 'uom_id': uom_id,
                'qty': qty, 'base_qty': qty, 'direction': 'in',
                'batch_id': None, 'stock_status': stock_status,
                'stock_segment_type': 'owned',
                'source_doc_type': 'after_sale',
                'source_doc_id': case_id,
                'source_line_id': source_line_id,
                'source_event_key': event_key,
                'remark': '售后退回验货 %s' % kind,
                'created_by': actor, 'created_at': moment,
                'tenant_id': tenant_id(),
            }
            txn_id = 0
            try:
                txn_id = self._insert('inventory_transactions', txn_row)
            except Exception:  # noqa: BLE001 - 流水冲突按幂等处理
                dup = self._ledger_by_event_key(event_key)
                txn_id = as_int((dup or {}).get('id'))
            postings.append({'kind': kind, 'qty': qty,
                             'stock_status': stock_status, 'posted': True,
                             'transaction_id': txn_id,
                             'location_id': location_id})
        return postings

    def inspect_after_sale(self, case_id: Any, payload: Dict[str, Any],
                           actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        events = self._events(case.get('id'))
        if self._latest(events, STATE_INSPECTED):
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = True
            return detail
        approved_ev = self._latest(events, STATE_APPROVED)
        if not approved_ev:
            raise OmniError('AFTER_SALE_NOT_APPROVED', '售后申请尚未审核通过，不可验货',
                            {'case_id': case.get('id')}, http_status=409)
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        execution = approved_ev.get('payload') or {}
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()).strftime(
            '%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        total_qty = as_float(snapshot.get('qty'), 1.0)
        inspect_qty = as_float(payload.get('inspect_qty'), total_qty)
        defective_qty = as_float(payload.get('defective_qty'), 0.0)
        hold_qty = as_float(payload.get('hold_qty'), 0.0)
        if inspect_qty < 0 or defective_qty < 0 or hold_qty < 0:
            raise OmniError('AFTER_SALE_INSPECT_QTY_INVALID', '验货数量不能为负',
                            {'inspect_qty': inspect_qty,
                             'defective_qty': defective_qty,
                             'hold_qty': hold_qty}, http_status=400)
        if inspect_qty > total_qty + EPS:
            raise OmniError('AFTER_SALE_INSPECT_QTY_EXCEEDED',
                            '验货数量不能超过申请数量',
                            {'inspect_qty': inspect_qty, 'qty': total_qty},
                            http_status=409)
        if defective_qty + hold_qty > inspect_qty + EPS:
            raise OmniError('AFTER_SALE_INSPECT_QTY_INVALID',
                            '不良数量与暂扣数量之和不能超过验货数量',
                            {'inspect_qty': inspect_qty,
                             'defective_qty': defective_qty,
                             'hold_qty': hold_qty}, http_status=400)
        sellable_qty = round(inspect_qty - defective_qty - hold_qty, 6)
        disposition = str(payload.get('disposition')
                          or self._first_disposition(execution) or 'restock')
        if disposition not in RETURN_DISPOSITIONS:
            raise OmniError('AFTER_SALE_DISPOSITION_INVALID', '库存处置方式非法',
                            {'disposition': disposition,
                             'allowed': list(RETURN_DISPOSITIONS)}, http_status=400)
        defective_disposition = str(payload.get('defective_disposition') or 'scrap')
        if defective_disposition not in ('scrap', 'inspection'):
            raise OmniError('AFTER_SALE_DISPOSITION_INVALID', '不良品处置方式非法',
                            {'defective_disposition': defective_disposition},
                            http_status=400)
        movements = [
            {'kind': 'sellable', 'qty': sellable_qty,
             'stock_status': {'restock': 'unrestricted',
                              'inspection': 'inspection'}.get(disposition)},
            {'kind': 'hold', 'qty': hold_qty, 'stock_status': 'inspection'},
            {'kind': 'defective', 'qty': defective_qty,
             'stock_status': 'inspection'
             if defective_disposition == 'inspection' else None},
        ]
        location_id = as_int(payload.get('location_id')
                             or execution.get('return_location_id')
                             or snapshot.get('return_location_id'))
        postings = self._post_inbound(as_int(case.get('id')), snapshot,
                                      dict(payload, location_id=location_id),
                                      moment, actor_name, movements)
        result = {
            'inspect_qty': inspect_qty, 'defective_qty': defective_qty,
            'hold_qty': hold_qty, 'sellable_qty': sellable_qty,
            'disposition': disposition,
            'defective_disposition': defective_disposition,
            'location_id': location_id,
            'postings': postings,
            'note': str(payload.get('note') or '')[:500],
            'inspected_by': actor_name, 'inspected_at': moment,
        }
        if payload.get('photos'):
            result['photos'] = payload.get('photos')
        self._audit(case.get('id'), STATE_INSPECTED, result,
                    actor=actor_name, moment=moment)
        self._emit(case.get('id'), EVENT_INSPECTED, {
            'case_id': case.get('id'), 'case_no': case.get('case_no'),
            'inspect_qty': inspect_qty, 'defective_qty': defective_qty,
            'sellable_qty': sellable_qty, 'disposition': disposition,
        }, actor=actor_name, moment=moment)
        self._finish_task('after_sale_inspect:%s' % case.get('id'), moment,
                          {'inspect_qty': inspect_qty,
                           'sellable_qty': sellable_qty})
        self._update('cases', case.get('id'), {
            'updated_by': actor_name, 'updated_at': moment,
        })
        detail = self.get_after_sale(case.get('id'))
        detail['idempotent'] = False
        return detail

    @staticmethod
    def _first_disposition(execution: Dict[str, Any]) -> Optional[str]:
        for line in execution.get('lines') or []:
            if isinstance(line, dict) and line.get('inventory_disposition'):
                return str(line.get('inventory_disposition'))
        return None

    # ------------------------------------------------------------------ 退款请求
    def request_refund(self, case_id: Any, payload: Dict[str, Any],
                       actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        events = self._events(case.get('id'))
        if self._latest(events, STATE_REJECTED):
            raise OmniError('AFTER_SALE_ALREADY_REJECTED', '售后申请已被拒绝，不可退款',
                            {'case_id': case.get('id')}, http_status=409)
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        if not snapshot:
            raise OmniError('AFTER_SALE_PREJUDGE_MISSING', '缺少售后预判快照',
                            {'case_id': case.get('id')}, http_status=409)
        after_sale_type = str(snapshot.get('after_sale_type') or 'return')
        if after_sale_type != 'refund_only' and not self._latest(events, STATE_APPROVED):
            raise OmniError('AFTER_SALE_NOT_APPROVED', '售后申请尚未审核通过，不可退款',
                            {'case_id': case.get('id')}, http_status=409)
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()).strftime(
            '%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        existing_refunds = self._collect_refunds(events)
        raw_seq = payload.get('refund_seq') if payload.get('refund_seq') is not None \
            else payload.get('seq')
        if raw_seq is None:
            seq = max([as_int(x.get('refund_seq'), 0) for x in existing_refunds] or [0]) + 1
        else:
            seq = as_int(raw_seq, 0)
            if seq <= 0:
                raise OmniError('AFTER_SALE_REFUND_SEQ_INVALID', '退款序号非法',
                                {'refund_seq': raw_seq}, http_status=400)
        prev = self._latest_refund(events, seq)
        if prev:
            prev_payload = prev.get('payload') or {}
            if str(prev_payload.get('status') or '') in (
                    'pending_l1', 'submitted', 'succeeded', 'processing'):
                detail = self.get_after_sale(case.get('id'))
                detail['refund'] = prev_payload
                detail['idempotent'] = True
                return detail
        mode = str(payload.get('mode') or payload.get('refund_mode')
                   or snapshot.get('refund_mode') or 'original')
        if mode not in REFUND_MODES:
            raise OmniError('AFTER_SALE_REFUND_MODE_INVALID', '退款方式非法',
                            {'mode': mode, 'allowed': list(REFUND_MODES)},
                            http_status=400)
        default_channel = snapshot.get('refund_channel') or (
            'pos_original' if snapshot.get('source_type') == 'retail_transaction'
            else 'online_original') if mode == 'original' else (
            'cash' if mode == 'offline' else 'manual')
        channel = str(payload.get('channel') or payload.get('refund_channel')
                      or default_channel)
        if channel not in REFUND_CHANNELS[mode]:
            raise OmniError('AFTER_SALE_REFUND_CHANNEL_INVALID', '退款渠道与退款方式不匹配',
                            {'mode': mode, 'channel': channel,
                             'allowed': list(REFUND_CHANNELS[mode])},
                            http_status=400)
        if mode != 'original' and snapshot.get('original_refund_mode') and \
                not as_bool(payload.get('override_confirmed'), False):
            if mode != str(snapshot.get('original_refund_mode')):
                pass
        total_amount = as_float(snapshot.get('amount'), 0.0)
        requested_amount = as_float(payload.get('amount'), total_amount)
        if requested_amount <= EPS:
            raise OmniError('AFTER_SALE_REFUND_AMOUNT_INVALID', '退款金额必须大于 0',
                            {'amount': requested_amount}, http_status=400)
        used = 0.0
        for item in existing_refunds:
            if str(item.get('status') or '') in ('failed', 'cancelled'):
                continue
            if as_int(item.get('refund_seq'), 0) == seq:
                continue
            used += as_float(item.get('amount'), 0.0)
        remaining = round(total_amount - used, 2)
        if total_amount > EPS and requested_amount > remaining + EPS:
            raise OmniError('AFTER_SALE_REFUND_EXCEEDS',
                            '退款金额超过剩余可退金额',
                            {'amount': requested_amount, 'remaining': remaining,
                             'total_amount': total_amount}, http_status=409)
        record: Dict[str, Any] = {
            'refund_seq': seq, 'mode': mode, 'channel': channel,
            'amount': requested_amount,
            'currency': snapshot.get('currency') or case.get('currency') or 'CNY',
            'status': 'pending_l1', 'requested_at': moment,
            'requested_by': actor_name, 'provider_ref': None, 'error': None,
        }
        if self.refund_port is not None:
            try:
                request = {
                    'case_id': case.get('id'), 'case_no': case.get('case_no'),
                    'refund_seq': seq, 'amount': requested_amount,
                    'currency': record['currency'], 'mode': mode,
                    'channel': channel,
                    'source_type': snapshot.get('source_type'),
                    'source_id': snapshot.get('source_id'),
                    'line_id': snapshot.get('line_id'),
                    'return_order_id': ((self._latest(events, STATE_APPROVED)
                                         or {}).get('payload') or {}).get(
                        'return_order_id'),
                    'retail_return_id': ((self._latest(events, STATE_APPROVED)
                                          or {}).get('payload') or {}).get(
                        'retail_return_id'),
                }
                if hasattr(self.refund_port, 'request_refund'):
                    response = self.refund_port.request_refund(request)
                elif callable(self.refund_port):
                    response = self.refund_port(request)
                else:
                    raise RuntimeError('refund_port 不支持调用')
                response = response if isinstance(response, dict) else {
                    'refund_id': response}
                record['status'] = str(response.get('status') or 'submitted')
                record['provider_ref'] = (response.get('refund_id')
                                          or response.get('provider_ref')
                                          or response.get('id'))
                if response.get('l1_refund_id'):
                    record['l1_refund_id'] = response.get('l1_refund_id')
            except Exception as exc:  # noqa: BLE001 - 端口失败挂重试任务
                record['status'] = 'failed'
                record['error'] = str(exc)[:300]
                self._make_task(
                    'after_sale_refund_retry:%s:%s' % (case.get('id'), seq),
                    '售后退款重试：%s #%s' % (case.get('case_no'), seq),
                    'channel_order_exception',
                    {'case_id': case.get('id'), 'case_no': case.get('case_no'),
                     'refund_seq': seq, 'amount': requested_amount,
                     'mode': mode, 'channel': channel,
                     'error': record['error']},
                    moment, priority='P1')
        if record['status'] != 'failed':
            self._finish_task('after_sale_refund_retry:%s:%s' % (
                case.get('id'), seq), moment, {'refunded': True})
        self._audit(case.get('id'), STATE_REFUND, record, actor=actor_name,
                    field_name='refund:%s' % seq, moment=moment)
        self._emit(case.get('id'), EVENT_REFUND_REQUESTED, {
            'case_id': case.get('id'), 'refund_seq': seq,
            'amount': requested_amount, 'mode': mode, 'channel': channel,
            'status': record['status'],
        }, actor=actor_name, moment=moment)
        self._update('cases', case.get('id'), {
            'updated_by': actor_name, 'updated_at': moment,
        })
        detail = self.get_after_sale(case.get('id'))
        detail['refund'] = record
        detail['idempotent'] = False
        return detail

    # ------------------------------------------------------------------ 平台协同 / SLA
    def record_platform_sync(self, case_id: Any, payload: Dict[str, Any],
                             actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        status = str(payload.get('status') or 'synced').strip().lower()
        if status not in PLATFORM_SYNC_STATES:
            raise OmniError('AFTER_SALE_PLATFORM_SYNC_STATUS_INVALID',
                            '平台回传状态非法',
                            {'status': status,
                             'allowed': list(PLATFORM_SYNC_STATES)},
                            http_status=400)
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()).strftime(
            '%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        events = self._events(case.get('id'))
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        record = {
            'status': status,
            'external_after_sale_no': payload.get('external_after_sale_no')
            or snapshot.get('platform_after_sale_no'),
            'platform_status': payload.get('platform_status'),
            'message': str(payload.get('message') or '')[:500],
            'updated_at': moment, 'updated_by': actor_name,
        }
        self._audit(case.get('id'), STATE_PLATFORM_SYNC, record,
                    actor=actor_name, moment=moment)
        if status == 'failed':
            self._make_task(
                'after_sale_platform_retry:%s' % case.get('id'),
                '售后结果平台回传重试：%s' % case.get('case_no'),
                'channel_order_exception',
                {'case_id': case.get('id'), 'case_no': case.get('case_no'),
                 'external_after_sale_no': record['external_after_sale_no'],
                 'message': record['message']}, moment, priority='P1')
        else:
            self._finish_task('after_sale_platform_retry:%s' % case.get('id'),
                              moment, {'synced': status == 'synced'})
            if status == 'synced':
                self._finish_task('after_sale_deadline:%s' % case.get('id'),
                                  moment, {'synced': True})
        detail = self.get_after_sale(case.get('id'))
        detail['idempotent'] = False
        return detail

    def check_platform_sla(self, case_id: Any, payload: Dict[str, Any],
                           actor: Any = None) -> Dict[str, Any]:
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        events = self._events(case.get('id'))
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        raw_as_of = payload.get('as_of') or payload.get('now')
        as_of = _parse_dt(raw_as_of) or _parse_dt(now()) or datetime.now()
        moment = as_of.strftime('%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        required = bool(snapshot.get('require_platform_sync'))
        sync_ev = self._latest(events, STATE_PLATFORM_SYNC)
        sync_state = str((sync_ev or {}).get('payload', {}).get('status')
                         or ('pending' if required else 'not_required'))
        due_at = snapshot.get('platform_due_at') or case.get('due_at')
        due_dt = _parse_dt(due_at)
        seconds_remaining = None
        if due_dt is not None:
            seconds_remaining = int((due_dt - as_of).total_seconds())
        overdue = bool(required and due_dt is not None
                       and seconds_remaining is not None
                       and seconds_remaining < 0 and sync_state != 'synced')
        overdue_ev = self._latest(events, STATE_PLATFORM_OVERDUE)
        if not overdue:
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = False
            detail['sla'] = {
                'required': required, 'status': sync_state,
                'due_at': due_at, 'seconds_remaining': seconds_remaining,
                'overdue': False,
                'escalated': overdue_ev is not None,
            }
            return detail
        if overdue_ev:
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = True
            detail['sla'] = {
                'required': required, 'status': 'overdue',
                'due_at': due_at,
                'seconds_remaining': seconds_remaining, 'overdue': True,
                'escalated': True,
            }
            return detail
        case_id_int = as_int(case.get('id'))
        arb_no = self._case_no('AR')
        arb_row = {
            'case_no': arb_no,
            'case_type_id': self._case_type_id(ARBITRATION_CASE_TYPE),
            'case_type_code': ARBITRATION_CASE_TYPE,
            'source_object_type': 'case',
            'source_object_id': str(case_id_int),
            'source_doc_no': case.get('case_no'),
            'channel': case.get('channel') or 'API',
            'title': '平台售后时效超时仲裁：%s' % case.get('case_no'),
            'description': str(payload.get('description') or
                              '平台售后回传超时，升级仲裁')[:2000],
            'reason_code': 'platform_after_sale_overdue',
            'reason_text': '平台售后时效超时',
            'severity': 'major',
            'status': 'open', 'stage': 'escalated',
            'owner_user_id': payload.get('owner_user_id')
            or case.get('owner_user_id'),
            'org_id': case.get('org_id'),
            'currency': case.get('currency'),
            'total_qty': case.get('total_qty'),
            'total_amount': case.get('total_amount'),
            'opened_at': moment, 'opened_by': actor_name,
            'parent_case_id': case_id_int,
            'external_ref': 'arb:%s' % case_id_int,
            'remark': 'after_sale_arbitration',
            'created_at': moment, 'created_by': actor_name,
            'updated_by': actor_name, 'updated_at': moment,
            'tenant_id': tenant_id(),
        }
        arbitration_case_id = self._insert('cases', arb_row)
        task_code = self._make_task(
            'after_sale_arbitration:%s' % case_id_int,
            '平台售后超时仲裁：%s' % case.get('case_no'),
            'channel_arbitration',
            {'case_id': case_id_int, 'case_no': case.get('case_no'),
             'arbitration_case_id': arbitration_case_id,
             'arbitration_case_no': arb_no,
             'external_after_sale_no': snapshot.get('platform_after_sale_no'),
             'shop_id': snapshot.get('shop_id'),
             'due_at': due_at, 'overdue_seconds': abs(seconds_remaining or 0)},
            moment, priority='P0')
        payload_overdue = {
            'arbitration_case_id': arbitration_case_id,
            'arbitration_case_no': arb_no,
            'task_id': task_code,
            'due_at': due_at,
            'overdue_seconds': abs(seconds_remaining or 0),
            'external_after_sale_no': snapshot.get('platform_after_sale_no'),
            'as_of': moment,
        }
        self._audit(case_id_int, STATE_PLATFORM_OVERDUE, payload_overdue,
                    actor=actor_name, moment=moment)
        self._emit(case_id_int, EVENT_PLATFORM_OVERDUE, {
            'case_id': case_id_int, 'case_no': case.get('case_no'),
            'arbitration_case_id': arbitration_case_id,
            'task_id': task_code,
        }, actor=actor_name, moment=moment)
        self._finish_task('after_sale_deadline:%s' % case_id_int, moment,
                          {'escalated': True,
                           'arbitration_case_id': arbitration_case_id})
        self._update('cases', case_id_int, {
            'stage': 'escalated', 'updated_by': actor_name,
            'updated_at': moment,
        })
        detail = self.get_after_sale(case_id_int)
        detail['idempotent'] = False
        detail['sla'] = {
            'required': required, 'status': 'overdue',
            'due_at': due_at, 'seconds_remaining': seconds_remaining,
            'overdue': True, 'escalated': True,
            'arbitration_case_id': arbitration_case_id,
            'arbitration_task_id': task_code,
        }
        return detail

