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

from meta.services.omni_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    rows, scoped_rows, table_has_column, tenant_id,
)
from meta.core.alert_type_profile import ALERT_TYPE_CODES
from meta.services import alert_event_service
from meta.services.omni_policy_service import OmniPolicyService
from meta.core.parameter_reader import read_parameter

AFTER_SALE_CASE_TYPE = 'omni_after_sale'
ARBITRATION_CASE_TYPE = 'omni_arbitration'
CASE_OBJECT_TYPE = 'case'

AFTER_SALE_TYPES = ('return', 'exchange', 'refund_only', 'cancel')
REFUND_MODES = ('original', 'offline', 'manual')
REFUND_CHANNELS = {
    'original': ('online_original', 'pos_original'),
    'offline': ('cash', 'authorized'),
    'manual': ('manual',),
}
RETURN_DISPOSITIONS = (
    'restock', 'inspection', 'scrap', 'refurbish', 'quarantine',
    'return_to_vendor',
)
DISPOSITION_STOCK_STATUS = {
    'restock': 'unrestricted',
    'inspection': 'inspection',
    'refurbish': 'inspection',
    'quarantine': 'inspection',
    'scrap': None,
    'return_to_vendor': 'blocked',
}
RETURN_FEE_TYPES = ('restocking', 'return_shipping', 'manual')
PLATFORM_SYNC_STATES = ('pending', 'synced', 'failed')

DEFAULT_WINDOW_DAYS = 7
DEFAULT_PLATFORM_SLA_HOURS = 48
DEFAULT_PLATFORM_WARN_HOURS = 12
DEFAULT_APPROVAL_THRESHOLD = 1000.0
EPS = 0.005

# 参数注册表参数码（优先级：店铺/渠道规则 > 参数注册表 > 代码兜底）
PARAM_WINDOW_DAYS = 'after_sale.window_days'
PARAM_PLATFORM_SLA_HOURS = 'after_sale.platform_sla_hours'
PARAM_PLATFORM_WARN_HOURS = 'after_sale.platform_warn_hours'
PARAM_REFUND_APPROVAL_AMOUNT = 'after_sale.refund_approval_amount'
PARAM_CANCEL_FEE_RATE = 'after_sale.cancel_fee_rate'
PARAM_CANCEL_FEE_FIXED = 'after_sale.cancel_fee_fixed'

# check_returnable 行级可退状态码（锁定）
RETURNABLE_CODE_ORDER_NOT_FULFILLED = 'AFTER_SALE_ORDER_NOT_FULFILLED'
RETURNABLE_CODE_LINE_NOT_RETURNABLE = 'AFTER_SALE_LINE_NOT_RETURNABLE'
RETURNABLE_CODE_NON_SHIPPABLE = 'AFTER_SALE_NON_SHIPPABLE_ITEM'
RETURNABLE_CODE_ASSETABLE = 'AFTER_SALE_ASSETABLE_ITEM'
RETURNABLE_CODE_ADDON_BUNDLED = 'AFTER_SALE_ADDON_BUNDLED'
RETURNABLE_CODE_QTY_EXCEEDED = 'AFTER_SALE_QTY_EXCEEDED'
RETURNABLE_CODE_WINDOW_EXPIRED = 'AFTER_SALE_WINDOW_EXPIRED'
RETURNABLE_CODE_PLATFORM_NOT_ALLOWED = 'AFTER_SALE_PLATFORM_NOT_ALLOWED'
RETURNABLE_CODE_EXCHANGE_NOT_ALLOWED = 'AFTER_SALE_EXCHANGE_NOT_ALLOWED'
RETURNABLE_CODE_ALREADY_REFUNDED = 'AFTER_SALE_ALREADY_REFUNDED'
RETURNABLE_CODE_ALREADY_IN_PROGRESS = 'AFTER_SALE_ALREADY_IN_PROGRESS'
RETURNABLE_CODE_ARBITRATION_IN_PROGRESS = 'AFTER_SALE_ARBITRATION_IN_PROGRESS'
RETURNABLE_CODE_CANCEL_NOT_ALLOWED = 'AFTER_SALE_CANCEL_NOT_ALLOWED'
RETURNABLE_ORDER_STATUSES = ('fulfilled', 'partially_fulfilled', 'partial')
OPEN_CASE_STATUSES_EXCLUDED = ('closed', 'cancelled', 'resolved', 'rejected')

STATE_PREJUDGE = 'after_sale_prejudge'
STATE_APPROVED = 'after_sale_approved'
STATE_REJECTED = 'after_sale_rejected'
STATE_INSPECTED = 'after_sale_inspected'
STATE_REFUND = 'after_sale_refund_requested'
STATE_PLATFORM_SYNC = 'after_sale_platform_sync'
STATE_PLATFORM_OVERDUE = 'after_sale_platform_overdue'
STATE_DISPOSITION = 'after_sale_disposition'
STATE_CHARGEBACK = 'after_sale_chargeback'
STATE_EARLY_REFUND = 'after_sale_early_refund'
STATE_NEGOTIATION = 'after_sale_negotiation'

EVENT_REQUESTED = 'omni.after_sale.requested'
EVENT_APPROVED = 'omni.after_sale.approved'
EVENT_INSPECTED = 'omni.after_sale.inspected'
EVENT_REFUND_REQUESTED = 'omni.after_sale.refund_requested'
EVENT_PLATFORM_OVERDUE = 'omni.after_sale.platform_overdue'
EVENT_NEGOTIATION = 'omni.after_sale.negotiation'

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

    # ------------------------------------------------------------------ 参数读取
    def _param(self, code: str, default: Any, org_id: Any = None) -> Any:
        """读参数注册表（优先级：规则 > 参数注册表 > 代码兜底）。"""
        try:
            value = read_parameter(self.ds, code, default,
                                   org_id=as_int(org_id) or None)
        except Exception:  # noqa: BLE001 - 参数表缺失时回退代码兜底
            return default
        return default if value is None else value

    def _param_float(self, code: str, default: float,
                     org_id: Any = None) -> float:
        return as_float(self._param(code, default, org_id=org_id), default)

    def _param_int(self, code: str, default: int, org_id: Any = None) -> int:
        return as_int(self._param(code, default, org_id=org_id), default)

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
            'buyer_tier': payload.get('buyer_tier'),
            'return_rate': payload.get('return_rate'),
            'return_count_90d': payload.get('return_count_90d'),
            'warranty_status': payload.get('warranty_status'),
            'disposition_suggested': payload.get('disposition_suggested'),
            'sales_channel': payload.get('sales_channel')
            or (source.get('order') or {}).get('sales_channel')
            or (source.get('order') or {}).get('channel'),
            'customer_tier': payload.get('customer_tier')
            or payload.get('buyer_tier'),
            'contract_id': payload.get('contract_id')
            or as_int((source.get('order') or {}).get('contract_id')) or None,
        }

    @staticmethod
    def _source_ref(snapshot: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'source_type': snapshot.get('source_type') or 'sales_order',
            'source_id': snapshot.get('source_id'),
            'line_id': snapshot.get('line_id'),
        }

    def _record_rule_action(self, source: Dict[str, Any], trace_key: str,
                            action_type: str, action_result: Any,
                            outcome: str = 'applied', matched: bool = True,
                            rule_hit: Optional[Dict[str, Any]] = None,
                            actor: Any = None, moment: Optional[str] = None
                            ) -> None:
        """新扩展动作写 rule_hit_log（同 trace 追加 action_type 后缀，只追加）。"""
        rule_id = as_int((rule_hit or {}).get('rule_id')) if rule_hit else 0
        rule_version = (as_int((rule_hit or {}).get('rule_version'), 1)
                        if rule_hit else 1)
        trace = '%s:%s:%s' % (trace_key, action_type, outcome)
        if isinstance(action_result, dict) and action_result.get('reason') \
                and outcome != 'applied':
            trace = '%s:%s' % (trace, action_result.get('reason'))
        try:
            self.policy.log_rule_hit(
                rule_id, rule_version, 'after_sale',
                source.get('source_type') or 'sales_order',
                as_int(source.get('source_id')) or 0,
                source.get('line_id'),
                trace, matched, outcome,
                {'action': action_type, 'result': action_result},
                decided_at=moment or now(),
                actor=str(actor) if actor else None)
        except Exception:  # noqa: BLE001 - 留痕失败不阻断售后执行
            pass

    def _compute_return_fee(self, params: Dict[str, Any],
                            context: Dict[str, Any],
                            source: Dict[str, Any]
                            ) -> Optional[Dict[str, Any]]:
        if not params:
            return None
        fee_type = str(params.get('fee_type') or 'manual')
        if fee_type not in RETURN_FEE_TYPES:
            raise OmniError('AFTER_SALE_RETURN_FEE_INVALID', '退货费类型非法',
                            {'fee_type': fee_type,
                             'allowed': list(RETURN_FEE_TYPES)}, http_status=400)
        waive_on = str(params.get('waive_on') or '').strip()
        waived = False
        waive_reason = None
        if waive_on == 'quality_issue' and as_bool(context.get('is_quality_issue')):
            waived, waive_reason = True, 'quality_issue'
        elif waive_on == 'warranty' and str(
                context.get('warranty_status') or '') == 'active':
            waived, waive_reason = True, 'warranty'
        elif waive_on == 'tier' and context.get('buyer_tier') is not None:
            tiers = params.get('waive_tiers')
            tier_value = context.get('buyer_tier')
            if isinstance(tiers, (list, tuple, set)):
                allowed = {str(item) for item in tiers}
                if str(tier_value) in allowed:
                    waived, waive_reason = True, 'tier'
            elif tiers is None or str(tiers) == str(tier_value):
                waived, waive_reason = True, 'tier'
        base = as_float(source.get('amount'), 0.0) or as_float(
            context.get('refund_amount'), 0.0)
        amount = 0.0
        if params.get('rate') is not None:
            amount = base * as_float(params.get('rate'), 0.0)
        if params.get('amount') is not None:
            amount = as_float(params.get('amount'), 0.0)
        if params.get('fixed') is not None:
            amount = as_float(params.get('fixed'), 0.0)
        if params.get('min') is not None:
            amount = max(amount, as_float(params.get('min'), 0.0))
        if params.get('max') is not None:
            amount = min(amount, as_float(params.get('max'), 0.0))
        cap = params.get('cap_amount')
        if cap is not None:
            amount = min(amount, as_float(cap, 0.0))
        amount = round(max(amount, 0.0), 2)
        if waived:
            amount = 0.0
        return {
            'fee_type': fee_type, 'amount': amount,
            'rate': params.get('rate'), 'fixed': params.get('fixed'),
            'min': params.get('min'), 'max': params.get('max'),
            'cap_amount': cap,
            'waived': waived, 'waive_reason': waive_reason,
            'waive_on': waive_on or None,
        }

    def _compute_cancel_fee(self, params: Optional[Dict[str, Any]],
                            context: Dict[str, Any],
                            source: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """未发货取消手续费（规则 apply_cancel_fee > 参数注册表 > 0）。"""
        params = dict(params or {})
        org_id = source.get('org_id')
        rate = params.get('rate')
        if rate is None:
            rate = self._param_float(PARAM_CANCEL_FEE_RATE, 0.0, org_id=org_id)
        fixed = params.get('fixed')
        if fixed is None:
            fixed = self._param_float(PARAM_CANCEL_FEE_FIXED, 0.0, org_id=org_id)
        base = as_float(source.get('amount'), 0.0) or as_float(
            context.get('refund_amount'), 0.0)
        amount = as_float(fixed, 0.0)
        if as_float(rate, 0.0) > 0:
            amount = max(amount, base * as_float(rate, 0.0))
        if params.get('min') is not None:
            amount = max(amount, as_float(params.get('min'), 0.0))
        if params.get('max') is not None:
            amount = min(amount, as_float(params.get('max'), 0.0))
        waive_on = str(params.get('waive_on') or '').strip()
        waived = False
        waive_reason = None
        if waive_on == 'quality_issue' and as_bool(context.get('is_quality_issue')):
            waived, waive_reason = True, 'quality_issue'
        elif waive_on == 'tier' and context.get('buyer_tier') is not None:
            tiers = params.get('waive_tiers')
            if isinstance(tiers, (list, tuple, set)):
                if str(context.get('buyer_tier')) in {str(t) for t in tiers}:
                    waived, waive_reason = True, 'tier'
            elif tiers is None or str(tiers) == str(context.get('buyer_tier')):
                waived, waive_reason = True, 'tier'
        amount = round(max(amount, 0.0), 2)
        if waived:
            amount = 0.0
        return {
            'amount': amount, 'rate': as_float(rate, 0.0),
            'fixed': as_float(fixed, 0.0),
            'min': params.get('min'), 'max': params.get('max'),
            'waived': waived, 'waive_reason': waive_reason,
        }

    @staticmethod
    def _parse_evidence(payload: Dict[str, Any]) -> List[str]:
        evidence: List[str] = []
        for key in ('evidence', 'evidence_refs', 'evidence_ref',
                    'attachment_ids', 'attachments', 'case_evidence'):
            value = payload.get(key)
            if value in (None, '', []):
                continue
            items = value if isinstance(value, (list, tuple)) else [value]
            for item in items:
                text = str(item or '').strip()
                if text and text not in evidence:
                    evidence.append(text)
        return evidence

    @staticmethod
    def _chargeback_amount(rule: Dict[str, Any], snapshot: Dict[str, Any],
                           diff_qty: float) -> float:
        raw = rule.get('amount_rule')
        amount = 0.0
        if isinstance(raw, dict):
            mode = str(raw.get('mode') or raw.get('type') or 'fixed')
            value = raw.get('amount', raw.get('value', 0))
            if mode in ('per_unit', 'per_qty', 'per_item'):
                amount = as_float(value, 0.0) * max(diff_qty, 0.0)
            elif mode in ('rate', 'ratio'):
                base = as_float(snapshot.get('amount'), 0.0)
                rate = raw.get('rate', value)
                amount = base * as_float(rate, 0.0)
            else:
                amount = as_float(value, 0.0)
        elif raw is not None:
            amount = as_float(raw, 0.0)
        else:
            amount = as_float(rule.get('amount'), 0.0)
        if rule.get('cap_amount') is not None:
            amount = min(amount, as_float(rule.get('cap_amount'), 0.0))
        limit = as_float(snapshot.get('amount'), 0.0)
        if limit > EPS:
            amount = min(amount, limit)
        return round(max(amount, 0.0), 2)

    def _evaluate_chargeback(self, case: Dict[str, Any],
                             snapshot: Dict[str, Any],
                             payload: Dict[str, Any],
                             diff_qty: float, moment: str, actor: str
                             ) -> Optional[Dict[str, Any]]:
        rule = snapshot.get('chargeback')
        if not isinstance(rule, dict) or not rule:
            return None
        case_id = as_int(case.get('id'))
        trace = str(snapshot.get('trace_key') or 'after_sale:%s'
                    % case.get('case_no'))
        source = self._source_ref(snapshot)
        if diff_qty <= EPS and payload.get('discrepancy_amount') in (None, '', 0):
            result = {'status': 'skipped', 'reason': 'no_inspection_difference',
                      'amount': 0.0}
            self._record_rule_action(source, trace, 'chargeback_deduction',
                                     result, outcome='skipped',
                                     actor=actor, moment=moment)
            return result
        require_evidence = as_bool(rule.get('require_evidence'), True)
        evidence = self._parse_evidence(payload)
        if require_evidence and not evidence:
            result = {'status': 'blocked',
                      'error_code': 'AFTER_SALE_CHARGEBACK_NO_EVIDENCE',
                      'reason': rule.get('reason')}
            self._record_rule_action(source, trace, 'chargeback_deduction',
                                     result, outcome='blocked',
                                     actor=actor, moment=moment)
            self._audit(case_id, STATE_CHARGEBACK, result, actor=actor,
                        moment=moment)
            raise OmniError(
                'AFTER_SALE_CHARGEBACK_NO_EVIDENCE',
                'chargeback 扣款缺少验收证据/差异依据，拒绝自动扣款',
                {'case_id': case_id, 'reason': rule.get('reason')},
                http_status=409)
        amount = self._chargeback_amount(rule, snapshot, diff_qty)
        if payload.get('discrepancy_amount') not in (None, ''):
            amount = min(amount or as_float(payload.get('discrepancy_amount')),
                         as_float(payload.get('discrepancy_amount')))
        threshold = as_float(snapshot.get('approval_threshold'),
                             DEFAULT_APPROVAL_THRESHOLD)
        approved = (as_bool(payload.get('chargeback_approved'))
                    or as_bool(payload.get('approved'))
                    or bool(payload.get('approval_id')))
        result: Dict[str, Any] = {
            'status': 'applied', 'reason': rule.get('reason'),
            'amount': amount, 'evidence': evidence,
            'amount_rule': rule.get('amount_rule'),
            'require_evidence': require_evidence,
            'threshold': threshold,
        }
        if amount > threshold + EPS and not approved:
            task_code = self._make_task(
                'after_sale_chargeback_approval:%s' % case_id,
                '售后扣款超阈值待审批：%s' % case.get('case_no'),
                'channel_order_exception',
                {'case_id': case_id, 'case_no': case.get('case_no'),
                 'amount': amount, 'threshold': threshold,
                 'reason': rule.get('reason'), 'evidence': evidence},
                moment, priority='P1')
            approval_id = None
            if self._has_table('approvals'):
                try:
                    approval_id = self._insert('approvals', {
                        'status': 'pending', 'approval_type': 'chargeback_deduction',
                        'object_type': 'case', 'object_id': case_id,
                        'requested_by': actor, 'created_at': moment,
                        'tenant_id': tenant_id(),
                    })
                except Exception:  # noqa: BLE001
                    approval_id = None
            result.update({'status': 'pending_approval',
                           'approval_task_id': task_code,
                           'approval_id': approval_id or None})
            self._record_rule_action(source, trace, 'chargeback_deduction',
                                     result, outcome='blocked',
                                     actor=actor, moment=moment)
        else:
            self._record_rule_action(source, trace, 'chargeback_deduction',
                                     result, outcome='applied',
                                     actor=actor, moment=moment)
        self._audit(case_id, STATE_CHARGEBACK, result, actor=actor,
                    moment=moment)
        return result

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
        cancel_action = None
        route_params: Optional[Dict[str, Any]] = None
        refund_params: Optional[Dict[str, Any]] = None
        inspect_params: Optional[Dict[str, Any]] = None
        sync_params: Optional[Dict[str, Any]] = None
        return_fee_params: Optional[Dict[str, Any]] = None
        chargeback_params: Optional[Dict[str, Any]] = None
        early_refund_params: Optional[Dict[str, Any]] = None
        disposition_params: Optional[Dict[str, Any]] = None
        cancel_fee_params: Optional[Dict[str, Any]] = None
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
            elif atype == 'apply_return_fee':
                return_fee_params = params
            elif atype == 'chargeback_deduction':
                chargeback_params = params
            elif atype == 'early_refund_on_first_scan':
                early_refund_params = params
            elif atype == 'assign_disposition':
                disposition_params = params
            elif atype == 'allow_cancel':
                cancel_action = params
            elif atype == 'apply_cancel_fee':
                cancel_fee_params = params
        window_candidates: List[int] = []
        if allow_return is not None:
            raw_window = allow_return.get('window_days',
                                          allow_return.get('max_days_since_delivered'))
            if raw_window is not None:
                window_candidates.append(as_int(raw_window, DEFAULT_WINDOW_DAYS))
            for key in ('platform_window_days', 'platform_return_window_days',
                        'channel_window_days'):
                if allow_return.get(key) is not None:
                    window_candidates.append(as_int(allow_return.get(key)))
        for key in ('platform_window_days', 'platform_return_window_days',
                    'channel_window_days'):
            if payload.get(key) is not None:
                window_candidates.append(as_int(payload.get(key)))
        window_days = min(window_candidates) if window_candidates else self._param_int(
            PARAM_WINDOW_DAYS, DEFAULT_WINDOW_DAYS, org_id=source.get('org_id'))
        days_delivered = context['days_since_delivered']
        can_exchange = after_sale_type == 'exchange' and exchange_action is not None \
            and as_bool(exchange_action.get('allowed'), True)
        can_cancel = after_sale_type == 'cancel' and cancel_action is not None \
            and as_bool(cancel_action.get('allowed'), True)
        can_return = after_sale_type in ('return', 'exchange') and allow_return is not None
        if allow_return is not None and isinstance(allow_return.get('allowed'), bool):
            can_return = can_return and allow_return.get('allowed')
        can_return = can_return and after_sale_type != 'refund_only' or (
            after_sale_type == 'refund_only' and allow_return is not None)
        # 品类/标签禁退（allow_return.exclude_categories / exclude_tags）
        excluded = False
        if allow_return is not None:
            ex_cats = allow_return.get('exclude_categories')
            if isinstance(ex_cats, (list, tuple, set)):
                if str(context.get('category_id')) in {str(c) for c in ex_cats}:
                    excluded = True
            ex_tags = allow_return.get('exclude_tags')
            if isinstance(ex_tags, (list, tuple, set)):
                item_tag = context.get('item_tag')
                tags = {str(t) for t in ex_tags}
                if isinstance(item_tag, (list, tuple, set)):
                    if {str(t) for t in item_tag} & tags:
                        excluded = True
                elif item_tag is not None and str(item_tag) in tags:
                    excluded = True
        platform_blocked = False
        if allow_return is not None and allow_return.get('platform_allowed') is False:
            platform_blocked = True
        if payload.get('platform_allowed') is False:
            platform_blocked = True
        rejection_code = None
        rejection_message = None
        if deny_action is not None:
            rejection_code = deny_action.get('reason_code') or 'AFTER_SALE_POLICY_DENIED'
            rejection_message = deny_action.get('message') or '策略拒绝售后'
        elif after_sale_type == 'cancel':
            if not can_cancel:
                rejection_code = 'AFTER_SALE_CANCEL_NOT_ALLOWED'
                rejection_message = '当前策略不允许未发货取消'
        elif excluded:
            rejection_code = 'AFTER_SALE_LINE_NOT_RETURNABLE'
            rejection_message = '该品类/标签商品不支持售后'
        elif window_days is not None and as_int(days_delivered) > window_days:
            rejection_code = 'AFTER_SALE_WINDOW_EXPIRED'
            rejection_message = '已超过售后可退换窗口（%s 天）' % window_days
        elif platform_blocked:
            rejection_code = 'AFTER_SALE_PLATFORM_NOT_ALLOWED'
            rejection_message = '平台限制不允许该售后'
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
                                  self._param_int(PARAM_PLATFORM_SLA_HOURS,
                                                  DEFAULT_PLATFORM_SLA_HOURS,
                                                  org_id=source.get('org_id'))))
        platform_due_at = (payload.get('platform_due_at')
                           or payload.get('platform_deadline_at'))
        if not platform_due_at and require_platform_sync:
            platform_due_at = (as_of + timedelta(hours=max(sla_hours, 1))).strftime(
                '%Y-%m-%d %H:%M:%S')
        warn_hours = as_int(payload.get('platform_warn_hours'),
                            self._param_int(PARAM_PLATFORM_WARN_HOURS,
                                            DEFAULT_PLATFORM_WARN_HOURS,
                                            org_id=source.get('org_id')))
        platform_warn_at = None
        if platform_due_at:
            due_dt = _parse_dt(platform_due_at)
            if due_dt:
                platform_warn_at = (due_dt - timedelta(
                    hours=max(warn_hours, 0))).strftime('%Y-%m-%d %H:%M:%S')
        threshold = as_float((refund_params or {}).get('approval_threshold'),
                             self._param_float(PARAM_REFUND_APPROVAL_AMOUNT,
                                               DEFAULT_APPROVAL_THRESHOLD,
                                               org_id=source.get('org_id')))
        hits = []
        for hit in result.get('hits') or []:
            if not isinstance(hit, dict):
                continue
            hits.append({
                'rule_id': hit.get('rule_id'),
                'rule_key': hit.get('rule_key'),
                'rule_version': hit.get('rule_version'),
            })
        if disposition_params is not None:
            suggested = str(disposition_params.get('disposition') or '')
            if suggested not in RETURN_DISPOSITIONS:
                raise OmniError(
                    'AFTER_SALE_DISPOSITION_INVALID', '库存处置方式非法',
                    {'disposition': suggested,
                     'allowed': list(RETURN_DISPOSITIONS)}, http_status=400)
        return_fee = self._compute_return_fee(
            return_fee_params, context, source) if return_fee_params else None
        cancel_fee = self._compute_cancel_fee(
            cancel_fee_params, context, source) \
            if after_sale_type == 'cancel' and not rejection_code else None
        return {
            'decision': 'rejected' if rejection_code else 'accepted',
            'can_return': bool(can_return) and not rejection_code,
            'can_exchange': bool(can_exchange) and not rejection_code,
            'can_cancel': bool(can_cancel) and not rejection_code,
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
            'platform_warn_at': platform_warn_at,
            'platform_warn_hours': warn_hours,
            'platform_after_sale_no': payload.get('platform_after_sale_no'),
            'approval_threshold': threshold,
            'external_order_no': source.get('external_order_no'),
            'shop_id': source.get('shop_id'),
            'return_fee': return_fee,
            'cancel_fee': cancel_fee,
            'chargeback': dict(chargeback_params) if chargeback_params else None,
            'early_refund': dict(early_refund_params) if early_refund_params else None,
            'assign_disposition': dict(disposition_params)
            if disposition_params else None,
            'buyer_tier': context.get('buyer_tier'),
            'return_rate': context.get('return_rate'),
            'return_count_90d': context.get('return_count_90d'),
            'warranty_status': context.get('warranty_status'),
            'disposition_suggested': context.get('disposition_suggested'),
        }

    # ------------------------------------------------------------------ 可退性 / 预估退款
    @staticmethod
    def _parse_line_refs(lines: Any) -> List[Dict[str, Any]]:
        """解析行入参：[1, 2] / [{'line_id': 1, 'qty': 2}] / 单值。"""
        if lines in (None, '', []):
            return []
        if isinstance(lines, (int, str, dict)):
            lines = [lines]
        refs: List[Dict[str, Any]] = []
        for item in lines:
            if isinstance(item, dict):
                line_id = as_int(item.get('line_id') or item.get('id'))
                raw_qty = item.get('qty')
                refs.append({
                    'line_id': line_id,
                    'qty': as_float(raw_qty) if raw_qty not in (None, '') else None,
                })
            else:
                refs.append({'line_id': as_int(item), 'qty': None})
        return [ref for ref in refs if ref.get('line_id')]

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        order = self._first(
            'SELECT * FROM sales_orders WHERE id = ? AND tenant_id = ?',
            [as_int(order_id), tenant_id()])
        if not order:
            order = self._first('SELECT * FROM sales_orders WHERE id = ?',
                                [as_int(order_id)])
        return order

    @staticmethod
    def _order_is_sales(order: Dict[str, Any]) -> bool:
        category = order.get('document_category')
        if category in (None, ''):
            return True
        return str(category).strip().lower() in (
            'sales', 'sale', 'order', 'sales_order', 'standard')

    @staticmethod
    def _order_is_fulfilled(order: Dict[str, Any]) -> bool:
        fulfillment = str(order.get('fulfillment_status') or '').strip().lower()
        if fulfillment:
            return fulfillment in RETURNABLE_ORDER_STATUSES
        status = str(order.get('status') or '').strip().lower()
        return status in RETURNABLE_ORDER_STATUSES

    @staticmethod
    def _order_fulfilled_at(order: Dict[str, Any]) -> Optional[str]:
        return (order.get('fulfilled_at') or order.get('fulfillment_derived_at')
                or order.get('delivered_at') or order.get('order_date')
                or order.get('created_at'))

    def _line_returned_qty(self, line_id: Any) -> float:
        """已退数量（退货单行 reference_line_id 汇总，口径同 sales_order_return_actions）。"""
        if not (self._has_table('sales_order_lines') and self._has_table('sales_orders')):
            return 0.0
        if 'reference_line_id' not in self._cols('sales_order_lines'):
            return 0.0
        sql = ("SELECT COALESCE(SUM(rl.qty), 0) AS qty FROM sales_order_lines rl "
               "JOIN sales_orders ro ON ro.id = rl.order_id "
               "WHERE rl.reference_line_id = ? "
               "AND COALESCE(rl.status, '') <> 'cancelled' "
               "AND COALESCE(ro.status, '') <> 'cancelled'")
        if 'document_category' in self._cols('sales_orders'):
            sql += " AND COALESCE(ro.document_category, 'return') = 'return'"
        found = rows(self.ds, sql, [as_int(line_id)])
        return as_float((found[0] if found else {}).get('qty'), 0.0)

    def _line_reserved_qty(self, line_id: Any, exclude_case_id: Any = None) -> float:
        """占用数量（未结售后 case 行 qty_affected 汇总）。"""
        if not (self._has_table('case_lines') and self._has_table('cases')):
            return 0.0
        cl_cols = self._cols('case_lines')
        if 'source_line_id' not in cl_cols or 'source_line_type' not in cl_cols:
            return 0.0
        placeholders = ','.join('?' for _ in OPEN_CASE_STATUSES_EXCLUDED)
        sql = ("SELECT COALESCE(SUM(cl.qty_affected), 0) AS qty FROM case_lines cl "
               "JOIN cases c ON c.id = cl.case_id "
               "WHERE c.case_type_code = ? AND c.status NOT IN (%s) "
               "AND cl.source_line_type = 'sales_order_line' "
               "AND CAST(cl.source_line_id AS TEXT) = ?" % placeholders)
        params: List[Any] = [AFTER_SALE_CASE_TYPE] \
            + list(OPEN_CASE_STATUSES_EXCLUDED) + [str(as_int(line_id))]
        if exclude_case_id:
            sql += " AND c.id <> ?"
            params.append(as_int(exclude_case_id))
        found = rows(self.ds, sql, params)
        return as_float((found[0] if found else {}).get('qty'), 0.0)

    def _line_open_case(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if not (self._has_table('case_lines') and self._has_table('cases')):
            return None
        if 'source_line_id' not in self._cols('case_lines'):
            return None
        placeholders = ','.join('?' for _ in OPEN_CASE_STATUSES_EXCLUDED)
        sql = ("SELECT c.* FROM cases c JOIN case_lines cl ON cl.case_id = c.id "
               "WHERE c.tenant_id = ? AND c.case_type_code = ? "
               "AND c.status NOT IN (%s) "
               "AND cl.source_line_type = 'sales_order_line' "
               "AND CAST(cl.source_line_id AS TEXT) = ? ORDER BY c.id ASC LIMIT 1"
               % placeholders)
        return self._first(sql, [tenant_id(), AFTER_SALE_CASE_TYPE]
                           + list(OPEN_CASE_STATUSES_EXCLUDED)
                           + [str(as_int(line_id))])

    def _order_arbitration_in_progress(self, order: Dict[str, Any]) -> bool:
        if not self._has_table('channel_after_sales'):
            return False
        cols = self._cols('channel_after_sales')
        if 'arbitration_status' not in cols:
            return False
        conds: List[str] = []
        params: List[Any] = []
        if 'sales_order_id' in cols and order.get('id'):
            conds.append('sales_order_id = ?')
            params.append(as_int(order.get('id')))
        ext_no = order.get('source_order_no') or order.get('order_no')
        if 'external_order_no' in cols and ext_no:
            conds.append('external_order_no = ?')
            params.append(ext_no)
        if not conds:
            return False
        sql = ("SELECT 1 AS ok FROM channel_after_sales WHERE (%s) "
               "AND arbitration_status IN ('buyer_requested', 'platform_intervened') "
               "LIMIT 1" % ' OR '.join(conds))
        return bool(self._first(sql, params))

    @staticmethod
    def _line_paid_share(line: Dict[str, Any],
                         qty: Optional[float] = None) -> float:
        """行实付分摊 = net_amount + 抬头折扣分摊 + 税额（按请求数量比例）。"""
        line_qty = as_float(line.get('qty'), 0.0)
        net = line.get('net_amount')
        if net in (None, ''):
            net = line_qty * as_float(line.get('unit_price'), 0.0)
        paid_full = (as_float(net, 0.0)
                     + as_float(line.get('header_discount_amount'), 0.0)
                     + as_float(line.get('tax_amount'), 0.0))
        if qty is not None and line_qty > EPS and as_float(qty, 0.0) < line_qty - EPS:
            paid_full = paid_full * (max(as_float(qty, 0.0), 0.0) / line_qty)
        return round(paid_full, 2)

    def _line_refunded_amount(self, order_id: Any, line_id: Any) -> float:
        if not (self._has_table('cases') and self._has_table('audit_logs')):
            return 0.0
        found = rows(
            self.ds,
            "SELECT id FROM cases WHERE tenant_id = ? AND case_type_code = ? "
            "AND source_object_type = 'sales_order' "
            "AND CAST(source_object_id AS TEXT) = ?",
            [tenant_id(), AFTER_SALE_CASE_TYPE, str(as_int(order_id))])
        total = 0.0
        for item in found or []:
            events = self._events(item.get('id'))
            snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
            if as_int(snapshot.get('line_id')) != as_int(line_id):
                continue
            for refund in self._collect_refunds(events):
                if str(refund.get('status') or '') in ('failed', 'cancelled'):
                    continue
                total += as_float(refund.get('net_amount', refund.get('amount')), 0.0)
        return round(total, 2)

    def _evaluate_order_policy(self, order: Dict[str, Any], order_id: int,
                               channel: Any, shop_id: Any, at_dt: datetime,
                               after_sale_type: str = 'return',
                               line: Optional[Dict[str, Any]] = None,
                               payload: Optional[Dict[str, Any]] = None
                               ) -> Dict[str, Any]:
        ext = None
        if self._has_table('channel_order_exts'):
            ext = self._first(
                'SELECT * FROM channel_order_exts WHERE sales_order_id = ? LIMIT 1',
                [order_id])
        line_qty = as_float((line or {}).get('qty'), 1.0) or 1.0
        unit_price = as_float((line or {}).get('unit_price'), 0.0)
        amount = as_float((line or {}).get('net_amount'),
                          round(unit_price * line_qty, 2) if unit_price else 0.0)
        source = {
            'source_type': 'sales_order', 'source_id': order_id, 'order': order,
            'order_no': order.get('order_no'),
            'line': line, 'line_id': as_int((line or {}).get('id')) or None,
            'item_id': as_int((line or {}).get('item_id')),
            'uom_id': as_int((line or {}).get('uom_id')) or 1,
            'qty': line_qty, 'amount': amount,
            'org_id': as_int(order.get('org_id')) or 1,
            'currency': order.get('currency_id') or 'CNY',
            'channel_raw': channel or order.get('channel') or 'ecommerce',
            'shop_id': as_int(shop_id) or as_int((ext or {}).get('shop_id')),
            'external_order_no': (ext or {}).get('external_order_no')
            or order.get('source_order_no'),
            'order_date': order.get('order_date')
            or (order.get('created_at') or '')[:10],
            'delivered_at': self._order_fulfilled_at(order),
            'location_id': None,
            'original_refund_mode': order.get('refund_mode'),
            'original_refund_channel': order.get('refund_channel'),
            'exchange_mode': order.get('exchange_mode'),
            'line_type_id': as_int((line or {}).get('line_type_id')),
            'item_group_id': None,
        }
        context_payload = dict(payload or {})
        context_payload.setdefault('after_sale_type', after_sale_type)
        context = self._build_context(source, context_payload, at_dt)
        trace_key = 'after_sale_check:%s:%s' % (
            order_id, source.get('line_id') or 0)
        result = self.policy.evaluate_rules(
            'after_sale', context, channel=context['channel'],
            shop_id=source.get('shop_id') or None,
            biz_object_type='sales_order', biz_object_id=order_id,
            biz_line_id=source.get('line_id'),
            trace_key=trace_key, persist=False,
            at=at_dt.strftime('%Y-%m-%d'))
        if not result.get('matched'):
            raise OmniError('AFTER_SALE_POLICY_UNRESOLVED',
                            '未匹配任何售后策略（无策略 fail-closed）',
                            {'sales_order_id': order_id, 'trace_key': trace_key},
                            http_status=409)
        parsed: Dict[str, Any] = {
            'allow_return': None, 'deny_return': None,
            'allow_exchange': None, 'allow_cancel': None,
            'apply_return_fee': None, 'apply_cancel_fee': None,
        }
        for action in self._flatten_actions(result.get('actions') or []):
            atype = str(action.get('type') or '')
            if atype in parsed:
                parsed[atype] = dict(action.get('params') or {})
        parsed.update({
            'context': context, 'source': source, 'result': result,
            'hits': result.get('hits') or [],
        })
        return parsed

    def _return_window_days(self, allow_return: Optional[Dict[str, Any]],
                            payload: Optional[Dict[str, Any]],
                            source: Optional[Dict[str, Any]] = None
                            ) -> Optional[int]:
        candidates: List[int] = []
        if allow_return:
            for key in ('window_days', 'max_days_since_delivered',
                        'platform_window_days', 'platform_return_window_days',
                        'channel_window_days'):
                if allow_return.get(key) is not None:
                    candidates.append(as_int(allow_return.get(key),
                                             DEFAULT_WINDOW_DAYS))
        for key in ('platform_window_days', 'platform_return_window_days',
                    'channel_window_days'):
            if (payload or {}).get(key) is not None:
                candidates.append(as_int(payload.get(key)))
        if candidates:
            return min(candidates)
        return self._param_int(PARAM_WINDOW_DAYS, DEFAULT_WINDOW_DAYS,
                               org_id=(source or {}).get('org_id'))

    def check_returnable(self, order_id: Any = None,
                         line_ids: Any = None, channel: Any = None,
                         shop_id: Any = None, at: Any = None,
                         request_seq: Any = None,
                         payload: Optional[Dict[str, Any]] = None
                         ) -> Dict[str, Any]:
        """可退性判定（§4.1，只读，不落库）。"""
        payload = dict(payload or {})
        order_id = as_int(order_id if order_id is not None
                          else payload.get('order_id')
                          or payload.get('sales_order_id'))
        if not order_id:
            raise OmniError('AFTER_SALE_SOURCE_REQUIRED', '必须提供 order_id',
                            http_status=400)
        after_sale_type = str(payload.get('after_sale_type') or 'return')
        if after_sale_type not in AFTER_SALE_TYPES:
            raise OmniError('AFTER_SALE_TYPE_INVALID', '售后类型非法',
                            {'after_sale_type': after_sale_type},
                            http_status=400)
        at_dt = _parse_dt(at or payload.get('at')) or _parse_dt(now()) \
            or datetime.now()
        order = self._load_order(order_id)
        if not order or not self._order_is_sales(order) \
                or not self._order_is_fulfilled(order):
            return {'returnable': False,
                    'code': RETURNABLE_CODE_ORDER_NOT_FULFILLED,
                    'lines': []}
        refs = self._parse_line_refs(
            line_ids if line_ids is not None else payload.get('line_ids'))
        if not refs:
            found_lines = rows(
                self.ds,
                'SELECT id FROM sales_order_lines WHERE order_id = ? ORDER BY id ASC',
                [order_id])
            refs = [{'line_id': as_int(row.get('id')), 'qty': None}
                    for row in found_lines or []]
        if self._order_arbitration_in_progress(order):
            return {
                'returnable': False,
                'code': RETURNABLE_CODE_ARBITRATION_IN_PROGRESS,
                'lines': [{'line_id': ref['line_id'], 'available_qty': 0.0,
                           'returnable': False,
                           'code': RETURNABLE_CODE_ARBITRATION_IN_PROGRESS}
                          for ref in refs],
            }
        results: List[Dict[str, Any]] = []
        for ref in refs:
            line_id = ref['line_id']
            line = self._first(
                'SELECT * FROM sales_order_lines WHERE id = ? AND order_id = ?',
                [line_id, order_id])
            if not line:
                raise OmniError('SALES_ORDER_LINE_NOT_FOUND',
                                '订单行不存在或不属于该订单',
                                {'line_id': line_id, 'order_id': order_id},
                                http_status=404)
            policy = self._evaluate_order_policy(
                order, order_id, channel, shop_id, at_dt, after_sale_type,
                line=line, payload=payload)
            allow_return = policy.get('allow_return')
            shipped_qty = as_float(line.get('shipped_qty'),
                                   as_float(line.get('qty'), 0.0))
            returned_qty = self._line_returned_qty(line_id)
            reserved_qty = self._line_reserved_qty(line_id)
            available_qty = round(
                max(shipped_qty - returned_qty - reserved_qty, 0.0), 4)
            requested_qty = ref.get('qty')
            if requested_qty is None and payload.get('qty') is not None:
                requested_qty = as_float(payload.get('qty'))
            result: Dict[str, Any] = {
                'line_id': line_id, 'available_qty': available_qty,
                'returnable': True, 'code': None,
            }
            code: Optional[str] = None
            if after_sale_type == 'cancel':
                cancel_action = policy.get('allow_cancel')
                if cancel_action is None or not as_bool(
                        cancel_action.get('allowed'), True):
                    code = RETURNABLE_CODE_CANCEL_NOT_ALLOWED
                elif (allow_return is not None
                      and allow_return.get('platform_allowed') is False) \
                        or payload.get('platform_allowed') is False:
                    code = RETURNABLE_CODE_PLATFORM_NOT_ALLOWED
                result['returnable'] = code is None
                result['code'] = code
                results.append(result)
                continue
            # ② 数量
            if requested_qty is not None and as_float(requested_qty) \
                    > available_qty + EPS:
                code = RETURNABLE_CODE_QTY_EXCEEDED
            elif available_qty <= EPS:
                code = RETURNABLE_CODE_QTY_EXCEEDED
            # ③ 商品属性 / 品类标签禁退
            item = None
            if self._has_table('items') and line.get('item_id'):
                item = self._first('SELECT * FROM items WHERE id = ?',
                                   [as_int(line.get('item_id'))])
            if not code and item:
                if str(item.get('item_type') or '').lower() == 'service':
                    code = RETURNABLE_CODE_NON_SHIPPABLE
                elif as_bool(item.get('asset_managed')):
                    code = RETURNABLE_CODE_ASSETABLE
            if not code and allow_return is not None:
                category_id = (item or {}).get('category_id') \
                    or (item or {}).get('item_group_id')
                ex_cats = allow_return.get('exclude_categories')
                if isinstance(ex_cats, (list, tuple, set)) \
                        and category_id is not None \
                        and str(category_id) in {str(c) for c in ex_cats}:
                    code = RETURNABLE_CODE_LINE_NOT_RETURNABLE
                ex_tags = allow_return.get('exclude_tags')
                item_tag = payload.get('item_tag')
                if not code and isinstance(ex_tags, (list, tuple, set)) \
                        and item_tag is not None:
                    tags = {str(t) for t in ex_tags}
                    if isinstance(item_tag, (list, tuple, set)):
                        if {str(t) for t in item_tag} & tags:
                            code = RETURNABLE_CODE_LINE_NOT_RETURNABLE
                    elif str(item_tag) in tags:
                        code = RETURNABLE_CODE_LINE_NOT_RETURNABLE
            # ④ 子行捆绑（主行未整行退完）
            if not code and as_int(line.get('parent_line_id')):
                parent = self._first(
                    'SELECT * FROM sales_order_lines WHERE id = ?',
                    [as_int(line.get('parent_line_id'))])
                if parent:
                    parent_shipped = as_float(
                        parent.get('shipped_qty'),
                        as_float(parent.get('qty'), 0.0))
                    parent_returned = self._line_returned_qty(
                        as_int(parent.get('id')))
                    if parent_returned + EPS < parent_shipped:
                        code = RETURNABLE_CODE_ADDON_BUNDLED
            # ⑤ 时限
            if not code:
                window_days = self._return_window_days(
                    allow_return, payload, policy.get('source'))
                fulfilled_dt = _parse_dt(
                    (policy.get('source') or {}).get('delivered_at'))
                if window_days is not None and fulfilled_dt and at_dt \
                        > fulfilled_dt + timedelta(days=window_days):
                    code = RETURNABLE_CODE_WINDOW_EXPIRED
            # ⑥ 平台限制
            if not code:
                if (allow_return is not None
                    and allow_return.get('platform_allowed') is False) \
                        or payload.get('platform_allowed') is False:
                    code = RETURNABLE_CODE_PLATFORM_NOT_ALLOWED
            # ⑦ 同行未结售后（幂等命中返回既有单）
            if not code:
                open_case = self._line_open_case(line_id)
                if open_case:
                    expected_ref = None
                    if request_seq is not None:
                        expected_ref = 'idem:%s:%s:%s:%s' % (
                            'sales_order', order_id, line_id, request_seq)
                    if expected_ref and str(
                            open_case.get('external_ref') or '') == expected_ref:
                        result['existing_case_id'] = as_int(
                            open_case.get('id'))
                        result['idempotent'] = True
                    else:
                        code = RETURNABLE_CODE_ALREADY_IN_PROGRESS
                        result['existing_case_id'] = as_int(
                            open_case.get('id'))
            # ⑧ 换货 / 已退款
            if not code and after_sale_type == 'exchange':
                exchange_action = policy.get('allow_exchange')
                if exchange_action is None or not as_bool(
                        exchange_action.get('allowed'), True):
                    code = RETURNABLE_CODE_EXCHANGE_NOT_ALLOWED
            if not code:
                paid_share = self._line_paid_share(line, qty=shipped_qty)
                refunded = self._line_refunded_amount(order_id, line_id)
                if paid_share > EPS and refunded + EPS >= paid_share \
                        and returned_qty >= shipped_qty - EPS:
                    code = RETURNABLE_CODE_ALREADY_REFUNDED
            if code:
                result['returnable'] = False
                result['code'] = code
            results.append(result)
        first_bad = next((item['code'] for item in results
                          if item.get('code')), None)
        return {
            'returnable': bool(results) and first_bad is None,
            'code': first_bad,
            'lines': results,
        }

    def estimate_refund(self, order_id: Any = None, lines: Any = None,
                        channel: Any = None, shop_id: Any = None,
                        at: Any = None,
                        payload: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
        """预估可退金额（§4.2，只读纯计算，不落库）。"""
        payload = dict(payload or {})
        order_id = as_int(order_id if order_id is not None
                          else payload.get('order_id')
                          or payload.get('sales_order_id'))
        if not order_id:
            raise OmniError('AFTER_SALE_SOURCE_REQUIRED', '必须提供 order_id',
                            http_status=400)
        at_dt = _parse_dt(at or payload.get('at')) or _parse_dt(now()) \
            or datetime.now()
        order = self._load_order(order_id)
        if not order:
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在',
                            {'sales_order_id': order_id}, http_status=404)
        refs = self._parse_line_refs(
            lines if lines is not None else payload.get('lines'))
        if not refs:
            found_lines = rows(
                self.ds,
                'SELECT id FROM sales_order_lines WHERE order_id = ? ORDER BY id ASC',
                [order_id])
            refs = [{'line_id': as_int(row.get('id')), 'qty': None}
                    for row in found_lines or []]
        out_lines: List[Dict[str, Any]] = []
        rule_refs: List[Any] = []
        total = 0.0
        currency = str(order.get('currency_id') or payload.get('currency')
                       or 'CNY')
        manual_required = False
        if payload.get('currency') and str(payload.get('currency')) \
                != currency:
            manual_required = True
        for ref in refs:
            line_id = ref['line_id']
            line = self._first(
                'SELECT * FROM sales_order_lines WHERE id = ? AND order_id = ?',
                [line_id, order_id])
            if not line:
                raise OmniError('SALES_ORDER_LINE_NOT_FOUND',
                                '订单行不存在或不属于该订单',
                                {'line_id': line_id, 'order_id': order_id},
                                http_status=404)
            shipped_qty = as_float(line.get('shipped_qty'),
                                   as_float(line.get('qty'), 0.0))
            returned_qty = self._line_returned_qty(line_id)
            reserved_qty = self._line_reserved_qty(line_id)
            available_qty = round(
                max(shipped_qty - returned_qty - reserved_qty, 0.0), 4)
            req_qty = ref.get('qty')
            if req_qty is None:
                req_qty = available_qty
            req_qty = min(as_float(req_qty, 0.0), available_qty) \
                if available_qty > EPS else 0.0
            paid_share = self._line_paid_share(line, qty=req_qty) \
                if req_qty > EPS else 0.0
            policy = self._evaluate_order_policy(
                order, order_id, channel, shop_id, at_dt, 'return',
                line=line, payload=payload)
            fee_params = policy.get('apply_return_fee')
            source = policy.get('source') or {}
            context = policy.get('context') or {}
            source['amount'] = paid_share
            context['refund_amount'] = paid_share
            restocking_fee = 0.0
            if fee_params:
                computed = self._compute_return_fee(
                    fee_params, context, source) or {}
                restocking_fee = round(
                    as_float(computed.get('amount'), 0.0), 2)
            already_refunded = self._line_refunded_amount(order_id, line_id)
            refundable = round(max(
                0.0, paid_share - already_refunded - restocking_fee), 2)
            total += refundable
            for hit in policy.get('hits') or []:
                if isinstance(hit, dict) and hit.get('rule_id') is not None \
                        and hit.get('rule_id') not in rule_refs:
                    rule_refs.append(hit.get('rule_id'))
            out_lines.append({
                'line_id': line_id, 'qty': round(req_qty, 4),
                'paid_share': paid_share,
                'restocking_fee': restocking_fee,
                'already_refunded': already_refunded,
                'refundable': refundable,
            })
        return {
            'lines': out_lines,
            'total': round(total, 2),
            'currency': currency,
            'rule_refs': rule_refs,
            'manual_required': manual_required,
        }

    @staticmethod
    def _order_is_cancellable(order: Dict[str, Any]) -> bool:
        """未发货可取消：已履约 / 已发货（partially 也算）不可走取消。"""
        fulfillment = str(order.get('fulfillment_status') or '').strip().lower()
        if fulfillment in ('fulfilled', 'partially_fulfilled', 'partial'):
            return False
        status = str(order.get('status') or '').strip().lower()
        return status not in ('shipped', 'fulfilled', 'partially_fulfilled',
                              'partial', 'cancelled', 'voided')

    def estimate_cancel_refund(self, order_id: Any = None,
                               channel: Any = None, shop_id: Any = None,
                               at: Any = None,
                               payload: Optional[Dict[str, Any]] = None
                               ) -> Dict[str, Any]:
        """未发货取消：规则判定（allow_cancel / apply_cancel_fee）+ 预估退款。

        优先级：规则 > 参数注册表（after_sale.cancel_fee_rate/fixed）> 0；
        无规则命中时默认允许取消、手续费走参数注册表（兼容既有取消路径）。
        """
        payload = dict(payload or {})
        order_id = as_int(order_id if order_id is not None
                          else payload.get('order_id')
                          or payload.get('sales_order_id'))
        if not order_id:
            raise OmniError('AFTER_SALE_SOURCE_REQUIRED', '必须提供 order_id',
                            http_status=400)
        order = self._load_order(order_id)
        if not order or not self._order_is_sales(order):
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在',
                            {'sales_order_id': order_id}, http_status=404)
        at_dt = _parse_dt(at or payload.get('at')) or _parse_dt(now()) \
            or datetime.now()
        currency = str(order.get('currency_id') or payload.get('currency')
                       or 'CNY')
        if not self._order_is_cancellable(order):
            return {
                'allowed': False, 'code': RETURNABLE_CODE_CANCEL_NOT_ALLOWED,
                'order_amount': 0.0, 'cancel_fee': 0.0, 'refundable': 0.0,
                'currency': currency, 'rule_refs': [],
            }
        lines = rows(
            self.ds,
            'SELECT * FROM sales_order_lines WHERE order_id = ? ORDER BY id ASC',
            [order_id]) or []
        order_amount = 0.0
        for line in lines:
            order_amount += self._line_paid_share(
                line, qty=as_float(line.get('qty'), 0.0))
        if not lines:
            order_amount = (as_float(order.get('net_amount'), 0.0)
                            + as_float(order.get('header_discount_amount'), 0.0)
                            + as_float(order.get('tax_amount'), 0.0))
            if order_amount <= EPS:
                order_amount = as_float(order.get('gross_amount'), 0.0)
        order_amount = round(max(order_amount, 0.0), 2)

        parsed = None
        try:
            parsed = self._evaluate_order_policy(
                order, order_id, channel, shop_id, at_dt, 'cancel',
                line=lines[0] if lines else None, payload=payload)
        except OmniError as exc:
            if exc.code != 'AFTER_SALE_POLICY_UNRESOLVED':
                raise
        if parsed:
            allow_cancel = parsed.get('allow_cancel')
            fee_params = parsed.get('apply_cancel_fee')
            source = dict(parsed.get('source') or {})
            context = dict(parsed.get('context') or {})
            hits = parsed.get('hits') or []
        else:
            allow_cancel = None
            fee_params = None
            source = {'org_id': as_int(order.get('org_id')) or 1,
                      'amount': order_amount}
            context = {'refund_amount': order_amount,
                       'channel': str(channel or order.get('channel')
                                      or 'ecommerce').lower()}
            hits = []
        rule_refs = [hit.get('rule_id') for hit in hits
                     if isinstance(hit, dict) and hit.get('rule_id') is not None]
        if allow_cancel is not None and not as_bool(
                allow_cancel.get('allowed'), True):
            return {
                'allowed': False, 'code': RETURNABLE_CODE_CANCEL_NOT_ALLOWED,
                'order_amount': order_amount, 'cancel_fee': 0.0,
                'refundable': 0.0, 'currency': currency,
                'rule_refs': rule_refs,
            }
        source['amount'] = order_amount
        source.setdefault('org_id', as_int(order.get('org_id')) or 1)
        context['refund_amount'] = order_amount
        fee = self._compute_cancel_fee(fee_params, context, source) \
            or {'amount': 0.0}
        fee_amount = round(as_float(fee.get('amount'), 0.0), 2)
        refundable = round(max(0.0, order_amount - fee_amount), 2)
        return {
            'allowed': True, 'code': None,
            'order_amount': order_amount,
            'cancel_fee': fee_amount,
            'cancel_fee_detail': fee,
            'refundable': refundable,
            'currency': currency,
            'rule_refs': rule_refs,
            'rule_hits': [
                {'rule_id': hit.get('rule_id'),
                 'rule_key': hit.get('rule_key'),
                 'rule_version': hit.get('rule_version')}
                for hit in hits if isinstance(hit, dict)],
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

    def _case_service(self):
        """按 SSOT 口径，case 状态写入统一委托 CaseService（G-GEN-3）。"""
        from meta.services.case_service import CaseService
        return CaseService(self.ds)

    _ALERT_KIND_PREFIXES = (
        ('after_sale_deadline:', 'after_sale_deadline'),
        ('after_sale_arbitration:', 'after_sale_arbitration'),
        ('after_sale_chargeback_approval:', 'channel_order_exception'),
        ('after_sale_approval:', 'channel_order_exception'),
        ('after_sale_refund_retry:', 'channel_order_exception'),
        ('after_sale_early_refund_approval:', 'channel_order_exception'),
        ('after_sale_platform_retry:', 'channel_order_exception'),
    )

    def _make_task(self, code: str, title: str, kind: str,
                   inputs: Dict[str, Any], moment: str, priority: str = 'P1',
                   description: str = '',
                   due_at: Optional[str] = None) -> str:
        if kind in ALERT_TYPE_CODES:
            payload = dict(_mask_pii(inputs or {}))
            if due_at:
                payload['due_at'] = due_at
            result = alert_event_service.report(
                self.ds, alert_type=kind, alert_key=code, title=title[:200],
                summary=title, payload=payload,
                source='omni_after_sale')
            return str(result.get('alert_key') or code)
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
        if due_at and table_has_column(self.ds, 'tasks', 'due_at'):
            row['due_at'] = due_at
        try:
            self._insert('tasks', row)
        except Exception:  # noqa: BLE001
            return ''
        return code

    def _finish_task(self, code: str, moment: str,
                     outputs: Optional[Dict[str, Any]] = None) -> None:
        if not code:
            return
        for prefix, kind in self._ALERT_KIND_PREFIXES:
            if code.startswith(prefix):
                alert_event_service.report(
                    self.ds, alert_type=kind, alert_key=code,
                    summary='流程处理完成，关闭告警', event_action='resolve')
                return
        if not self._has_table('tasks') or not table_has_column(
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
        rejected = decision['decision'] == 'rejected'
        actor_name = str(actor or 'system:omni')
        source_line_type = ('sales_order_line'
                            if source['source_type'] == 'sales_order'
                            else 'retail_transaction_line')
        opened = self._case_service().open_case({
            'case_no': case_no,
            'case_type_code': AFTER_SALE_CASE_TYPE,
            'source_object_type': (payload.get('source_object_type')
                                   or source['source_type']),
            'source_object_id': str(
                payload.get('source_object_id')
                if payload.get('source_object_id') is not None
                else source['source_id']),
            'source_doc_no': source.get('order_no'),
            'channel': case_channel,
            'title': '售后申请 %s' % source.get('order_no'),
            'description': str(payload.get('description') or '')[:2000],
            'reason_code': payload.get('reason_code') or (
                'after_sale_%s' % decision['after_sale_type']),
            'reason_text': payload.get('reason_text') or payload.get('reason') or '',
            'severity': 'major' if rejected else (payload.get('severity') or 'minor'),
            'owner_user_id': payload.get('default_owner_user_id') or payload.get('owner_user_id'),
            'org_id': source.get('org_id'),
            'currency': source.get('currency'),
            'detected_at': moment,
            'due_at': decision.get('platform_due_at'),
            'external_ref': external_ref,
            'remark': 'after_sale',
            'lines': [{
                'source_line_type': source_line_type,
                'source_line_id': str(source.get('line_id') or ''),
                'item_id': source.get('item_id'),
                'uom_id': source.get('uom_id'),
                'qty_affected': source.get('qty'),
                'amount': source.get('amount'),
                'currency': source.get('currency'),
                'location_id': decision.get('return_location_id'),
            }],
        }, actor=actor_name, commit=True)
        case_id = as_int(opened.get('id'))
        if rejected:
            self._case_service().cancel_case(
                case_id, reason=str(decision.get('rejection_code') or ''),
                actor=actor_name, commit=True)
        snapshot = dict(decision)
        snapshot.update({
            'case_no': case_no, 'source_type': source['source_type'],
            'source_id': source['source_id'], 'line_id': source.get('line_id'),
            'item_id': source.get('item_id'), 'uom_id': source.get('uom_id'),
            'qty': source.get('qty'),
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
            if decision.get('return_fee') is not None:
                fee = decision.get('return_fee') or {}
                self._record_rule_action(
                    self._source_ref(snapshot), trace_key,
                    'apply_return_fee', fee,
                    outcome='applied' if as_float(fee.get('amount')) > EPS
                    else 'skipped', actor=actor, moment=moment)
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
                    'after_sale_deadline',
                    {'case_id': case_id, 'case_no': case_no,
                     'shop_id': decision.get('shop_id'),
                     'external_after_sale_no': decision.get('platform_after_sale_no'),
                     'due_at': decision.get('platform_due_at'),
                     'warn_at': decision.get('platform_warn_at')},
                    moment, priority='P1',
                    due_at=decision.get('platform_due_at'))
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
            'return_fee': snapshot.get('return_fee'),
            'chargeback': snapshot.get('chargeback'),
            'early_refund': snapshot.get('early_refund'),
            'assign_disposition': snapshot.get('assign_disposition'),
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
        case_svc = self._case_service()
        if str(case.get('status') or '') == 'open':
            case_svc.begin_processing(
                case.get('id'), actor=actor_name, commit=True)
        case_svc.set_stage(
            case.get('id'), 'resolution', actor=actor_name, commit=True)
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
        self._case_service().cancel_case(
            case.get('id'), reason=reason_code[:100], actor=actor_name,
            commit=True)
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
        line_type_id = self._line_type_id(snapshot, doc_type_id) or 1
        amount = as_float(snapshot.get('amount'), 0.0)
        qty = as_float(snapshot.get('qty'), 1.0)
        if qty <= EPS:
            qty = 1.0
        location_id = as_int(payload.get('return_location_id')
                             or snapshot.get('return_location_id'))
        disposition = str(payload.get('inventory_disposition') or 'restock')
        if disposition not in RETURN_DISPOSITIONS:
            disposition = 'restock'
        replacement_action = 'replace' if category == 'exchange' else 'none'
        line_id = as_int(snapshot.get('line_id'))
        if not line_id:
            raise OmniError('AFTER_SALE_RETURN_LINE_MISSING', '售后执行缺少原单行',
                            {'case_id': case_id}, http_status=409)
        from meta.services.sales_order_return_actions import (
            create_sales_return_handler)
        header_extras = {
            'customer_po_no': case_no,
            'source_order_id': source_order_id,
            'source_order_no': (snapshot.get('order_no')
                                or source_order.get('order_no')),
            'order_source': 'after_sale',
            'channel': source_order.get('channel'),
            'description': '售后%s单 %s' % (
                '退货' if category == 'return' else '换货', case_no),
        }
        line_extras = {
            'description': '售后行 %s' % case_no,
            'inventory_disposition': disposition,
            'replacement_action': replacement_action,
        }
        if location_id:
            line_extras['plant_location_id'] = location_id
        params = {
            'source_order_id': source_order_id,
            'return_date': moment[:10],
            'lines': [{
                'source_line_id': line_id,
                'qty': qty,
                'return_reason': case.get('reason_code') or 'after_sale',
                'unit_price': amount / qty,
                'extras': line_extras,
            }],
            'header_extras': header_extras,
            'line_extras': line_extras,
            'price_override': True,
            '_idempotency_key': 'after_sale:return:%s:%s' % (case_id, line_id),
        }
        if doc_type_id:
            params['document_type_id'] = doc_type_id
        if line_type_id:
            params['line_type_id'] = line_type_id
        result = create_sales_return_handler(
            params, context={'data_source': self.ds}) or {}
        if not result.get('success'):
            raise OmniError(
                'AFTER_SALE_RETURN_CREATE_FAILED',
                str(result.get('message') or '售后单创建失败'),
                {'case_id': case_id, 'code': result.get('code')},
                http_status=409)
        data = result.get('data') or {}
        new_order_id = as_int(data.get('order_id'))
        return {
            'return_order_id': new_order_id,
            'return_order_no': data.get('order_no'),
            'document_category': category,
            'lines': self._execution_lines(new_order_id),
            'execution_idempotent': bool(data.get('already_applied')),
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
        disposition = str(payload.get('inventory_disposition') or 'restock')
        if disposition not in RETURN_DISPOSITIONS:
            disposition = 'restock'
        quantity = as_float(snapshot.get('qty'), 1.0)
        if quantity <= EPS:
            quantity = 1.0
        from meta.services.retail_return_service import RetailReturnService
        from meta.services import retail_return_posting as return_posting
        raw_reason = str(case.get('reason_code') or 'other').strip().lower()
        if raw_reason not in ('quality', 'wrong_item', 'no_receipt',
                              'cross_store', 'price_adjust', 'other'):
            raw_reason = 'other'
        service = RetailReturnService(self.ds)
        receipt = service.create_return({
            'original_transaction_id': tx_id,
            'store_id': store_id,
            'register_id': as_int(tx.get('register_id')) or 1,
            'shift_id': as_int(tx.get('shift_id')) or 1,
            'device_id': 'omni_as',
            'local_seq': case_id,
            'return_type': 'customer',
            'refund_tender_mode': ('override' if snapshot.get('refund_mode') != 'original'
                                   else 'same_as_original'),
            'operated_by_employee_id': (as_int(tx.get('operated_by_employee_id')) or 1),
            'occurred_at': moment,
            'lines': [{
                'original_line_id': as_int(snapshot.get('line_id')),
                'quantity': quantity,
                'inventory_disposition': disposition,
                'reason_code': raw_reason,
                'uom_id': as_int(payload.get('uom_id')) or as_int(snapshot.get('uom_id')) or 1,
            }],
        }, actor=actor) or {}
        return_row = receipt.get('return') or {}
        return_id = as_int(receipt.get('return_id') or return_row.get('id'))
        return_no = receipt.get('return_no') or return_row.get('return_no')
        stored_lines = service.list_lines(return_id)
        for line_row in stored_lines:
            return_posting.post_disposition(self.ds, return_row, line_row, actor)
        return {
            'retail_return_id': return_id,
            'return_no': return_no,
            'document_category': 'return' if after_sale_type == 'return' else 'exchange',
            'lines': [{
                'id': as_int(line_row.get('id')),
                'line_no': as_int(line_row.get('line_no')),
                'item_id': as_int(line_row.get('item_id')),
                'qty': as_float(line_row.get('quantity')),
                'inventory_disposition': line_row.get('inventory_disposition'),
            } for line_row in stored_lines],
            'execution_idempotent': bool(receipt.get('duplicate')),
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
        """库存回补/隔离/报损。movements: [{qty, stock_status|None, kind}]。

        库存事实写统一委托 InventoryPostingService（G-GEN-3）。
        """
        if not movements:
            return []
        from meta.services.inventory_posting_service import InventoryPostingService
        org_id = as_int(snapshot.get('org_id')) or 1
        item_id = as_int(payload.get('item_id')) or as_int(snapshot.get('item_id'))
        uom_id = (as_int(payload.get('uom_id'))
                  or as_int(snapshot.get('uom_id')) or 1)
        location_id = as_int(payload.get('location_id')
                             or payload.get('return_location_id')
                             or snapshot.get('return_location_id'))
        source_line_id = as_int(snapshot.get('line_id')) or 1
        postings: List[Dict[str, Any]] = []
        posting = InventoryPostingService(self.ds)
        for move in movements:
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
            loc_rows = self.ds.query(
                'SELECT org_id FROM locations WHERE id = ?', [location_id])
            if loc_rows and loc_rows[0].get('org_id') not in (None, ''):
                org_id = as_int(loc_rows[0].get('org_id')) or org_id
            event_key = 'after_sale:%s:inspect:%s' % (case_id, kind)
            remark = '售后退回验货 %s' % kind
            source = {
                'source_event_key': event_key,
                'source_doc_type': 'after_sale',
                'source_doc_id': case_id,
                'created_by': actor,
                'transaction_date': moment,
                'remark': remark,
            }
            entry = {
                'source_line_id': source_line_id,
                'org_id': org_id,
                'location_id': location_id,
                'item_id': item_id,
                'uom_id': uom_id,
                'qty': qty,
                'direction': 'in',
                'transaction_type': 'RCV_PO',
                'stock_status': stock_status,
                'transaction_date': moment,
                'remark': remark,
            }
            result = posting.post_entries([entry], source,
                                  allow_non_unrestricted=True,
                                  ignore_switch=False)
            created = result.get('transactions') or []
            existing = result.get('existing') or []
            if created:
                txn_id = as_int(created[0].get('id'))
                postings.append({'kind': kind, 'qty': qty,
                                 'stock_status': stock_status, 'posted': True,
                                 'transaction_id': txn_id,
                                 'location_id': location_id})
            elif existing:
                txn_id = as_int(existing[0].get('id'))
                postings.append({'kind': kind, 'qty': qty,
                                 'stock_status': stock_status, 'posted': True,
                                 'idempotent': True,
                                 'transaction_id': txn_id,
                                 'location_id': location_id})
            elif result.get('skipped'):
                postings.append({'kind': kind, 'qty': qty,
                                 'stock_status': stock_status, 'posted': False,
                                 'reason': 'posting_disabled'})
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
        assign_rule = snapshot.get('assign_disposition') or {}
        if not isinstance(assign_rule, dict):
            assign_rule = {}
        if payload.get('disposition'):
            disposition_source = 'payload'
            disposition = str(payload.get('disposition'))
        elif assign_rule.get('disposition'):
            disposition_source = 'rule'
            disposition = str(assign_rule.get('disposition'))
        else:
            disposition_source = 'default'
            disposition = str(self._first_disposition(execution) or 'restock')
        if disposition not in RETURN_DISPOSITIONS:
            raise OmniError('AFTER_SALE_DISPOSITION_INVALID', '库存处置方式非法',
                            {'disposition': disposition,
                             'allowed': list(RETURN_DISPOSITIONS)}, http_status=400)
        defective_disposition = str(payload.get('defective_disposition') or 'scrap')
        if defective_disposition not in ('scrap', 'inspection'):
            raise OmniError('AFTER_SALE_DISPOSITION_INVALID', '不良品处置方式非法',
                            {'defective_disposition': defective_disposition},
                            http_status=400)
        diff_qty = round(max(
            defective_qty + hold_qty + max(total_qty - inspect_qty, 0.0),
            as_float(payload.get('discrepancy_qty'), 0.0), 0.0), 6)
        chargeback_result = self._evaluate_chargeback(
            case, snapshot, payload, diff_qty, moment, actor_name)
        movements = [
            {'kind': 'sellable', 'qty': sellable_qty,
             'stock_status': DISPOSITION_STOCK_STATUS.get(disposition)},
            {'kind': 'hold', 'qty': hold_qty, 'stock_status': 'inspection'},
            {'kind': 'defective', 'qty': defective_qty,
             'stock_status': 'inspection'
             if defective_disposition == 'inspection' else None},
        ]
        location_id = as_int(payload.get('location_id')
                             or payload.get('target_location_id')
                             or assign_rule.get('target_location_id')
                             or execution.get('return_location_id')
                             or snapshot.get('return_location_id'))
        postings = self._post_inbound(as_int(case.get('id')), snapshot,
                                      dict(payload, location_id=location_id),
                                      moment, actor_name, movements)
        result = {
            'inspect_qty': inspect_qty, 'defective_qty': defective_qty,
            'hold_qty': hold_qty, 'sellable_qty': sellable_qty,
            'disposition': disposition,
            'disposition_source': disposition_source,
            'stock_status': DISPOSITION_STOCK_STATUS.get(disposition),
            'disposition_rule': assign_rule or None,
            'defective_disposition': defective_disposition,
            'location_id': location_id,
            'postings': postings,
            'chargeback': chargeback_result,
            'note': str(payload.get('note') or '')[:500],
            'inspected_by': actor_name, 'inspected_at': moment,
        }
        trace = str(snapshot.get('trace_key') or 'after_sale:%s'
                    % case.get('case_no'))
        if assign_rule:
            self._record_rule_action(
                self._source_ref(snapshot), trace, 'assign_disposition', {
                    'disposition': disposition,
                    'disposition_source': disposition_source,
                    'stock_status': DISPOSITION_STOCK_STATUS.get(disposition),
                    'target_location_id': location_id,
                    'postings': postings,
                }, outcome='applied', actor=actor_name, moment=moment)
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
        self._case_service().touch_case(case.get('id'), actor=actor_name)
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
        # 退款门禁：非仅退款且 require_inspection 时须已验货（或允许首扫即退且已早退）
        if after_sale_type != 'refund_only' and snapshot.get('require_inspection'):
            early_cfg = snapshot.get('early_refund') or {}
            early_ok = bool(early_cfg) and bool(
                self._latest(events, STATE_EARLY_REFUND))
            if not (self._latest(events, STATE_INSPECTED) or early_ok):
                raise OmniError('AFTER_SALE_INSPECTION_REQUIRED',
                                '需先完成验货或首扫即退后方可退款',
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
        approved_payload = (self._latest(events, STATE_APPROVED)
                            or {}).get('payload') or {}
        return_fee = snapshot.get('return_fee') \
            or approved_payload.get('return_fee') or {}
        return_fee = return_fee if isinstance(return_fee, dict) else {}
        fee_amount = 0.0 if as_bool(return_fee.get('waived')) else round(
            as_float(return_fee.get('amount'), 0.0), 2)
        inspected_payload = (self._latest(events, STATE_INSPECTED)
                             or {}).get('payload') or {}
        chargeback = inspected_payload.get('chargeback') or {}
        chargeback = chargeback if isinstance(chargeback, dict) else {}
        chargeback_amount = round(
            as_float(chargeback.get('amount'), 0.0), 2) \
            if str(chargeback.get('status') or '') == 'applied' else 0.0
        deduction_total = round(fee_amount + chargeback_amount, 2)
        net_amount = round(requested_amount - deduction_total, 2)
        if net_amount <= EPS:
            raise OmniError(
                'AFTER_SALE_REFUND_AMOUNT_INVALID',
                '扣除退货费/扣款后净退款金额必须大于 0',
                {'amount': requested_amount, 'return_fee': fee_amount,
                 'chargeback_deduction': chargeback_amount,
                 'net_amount': net_amount}, http_status=400)
        if self.refund_port is None:
            raise OmniError('AFTER_SALE_REFUND_PORT_UNAVAILABLE',
                            '退款端口未配置（fail-closed）',
                            {'case_id': case.get('id')}, http_status=503)
        record: Dict[str, Any] = {
            'refund_seq': seq, 'mode': mode, 'channel': channel,
            'amount': requested_amount,
            'gross_amount': requested_amount,
            'return_fee': fee_amount,
            'chargeback_deduction': chargeback_amount,
            'net_amount': net_amount,
            'return_fee_detail': return_fee or None,
            'chargeback_detail': chargeback or None,
            'currency': snapshot.get('currency') or case.get('currency') or 'CNY',
            'status': 'pending_l1', 'requested_at': moment,
            'requested_by': actor_name, 'provider_ref': None, 'error': None,
        }
        try:
            request = {
                'case_id': case.get('id'), 'case_no': case.get('case_no'),
                'refund_seq': seq, 'amount': requested_amount,
                'gross_amount': requested_amount,
                'return_fee': fee_amount,
                'chargeback_deduction': chargeback_amount,
                'net_amount': net_amount,
                'return_fee_detail': return_fee or None,
                'chargeback_deduction_detail': chargeback or None,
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
        self._case_service().touch_case(case.get('id'), actor=actor_name)
        detail = self.get_after_sale(case.get('id'))
        detail['refund'] = record
        detail['idempotent'] = False
        return detail

    # ------------------------------------------------------------------ 首扫即退 / 处置
    def early_refund_on_first_scan(self, case_id: Any,
                                   payload: Optional[Dict[str, Any]] = None,
                                   actor: Any = None) -> Dict[str, Any]:
        """承运商首扫触发：阈值/风控/审批全过才发起退款，否则回落收货后退款。"""
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        events = self._events(case.get('id'))
        if self._latest(events, STATE_REJECTED):
            raise OmniError('AFTER_SALE_ALREADY_REJECTED',
                            '售后申请已被拒绝，不可首扫即退',
                            {'case_id': case.get('id')}, http_status=409)
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        if not snapshot:
            raise OmniError('AFTER_SALE_PREJUDGE_MISSING', '缺少售后预判快照',
                            {'case_id': case.get('id')}, http_status=409)
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now())
                  or datetime.now()).strftime('%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        trace = str(snapshot.get('trace_key') or 'after_sale:%s'
                    % case.get('case_no'))
        source = self._source_ref(snapshot)
        rule = snapshot.get('early_refund')
        rule = rule if isinstance(rule, dict) else {}
        amount = as_float(payload.get('amount'),
                          as_float(snapshot.get('amount'), 0.0))
        threshold = as_float(snapshot.get('approval_threshold'),
                             DEFAULT_APPROVAL_THRESHOLD)

        def _blocked(reason: str, message: str,
                     extra: Optional[Dict[str, Any]] = None) -> None:
            details: Dict[str, Any] = {
                'case_id': case.get('id'), 'reason': reason,
                'fallback': 'refund_after_receipt',
                'error_code': 'AFTER_SALE_EARLY_REFUND_BLOCKED',
                'amount': amount, 'threshold': threshold,
            }
            if extra:
                details.update(extra)
            result = dict(details)
            result['status'] = 'blocked'
            self._record_rule_action(
                source, trace, 'early_refund_on_first_scan', result,
                outcome='blocked', matched=bool(rule), actor=actor_name,
                moment=moment)
            self._audit(case.get('id'), STATE_EARLY_REFUND, result,
                        actor=actor_name, moment=moment)
            if reason == 'APPROVAL_REQUIRED':
                self._make_task(
                    'after_sale_early_refund_approval:%s' % case.get('id'),
                    '首扫即退待审批：%s' % case.get('case_no'),
                    'channel_order_exception',
                    {'case_id': case.get('id'), 'case_no': case.get('case_no'),
                     'amount': amount, 'threshold': threshold},
                    moment, priority='P1')
            raise OmniError('AFTER_SALE_EARLY_REFUND_BLOCKED', message,
                            details, http_status=409)

        if not rule:
            _blocked('NO_EARLY_REFUND_RULE',
                     '未配置首扫即退策略，回落收货后退款')
        max_amount = rule.get('max_amount')
        if max_amount is not None and amount > as_float(max_amount, 0.0) + EPS:
            _blocked('AMOUNT_EXCEEDS_MAX',
                     '首扫即退金额超过阈值，回落收货后退款',
                     {'max_amount': as_float(max_amount, 0.0)})
        max_rate = rule.get('max_rate')
        return_rate = payload.get('return_rate')
        if return_rate is None:
            return_rate = snapshot.get('return_rate')
        if max_rate is not None:
            if return_rate is None:
                _blocked('RISK_FIELD_MISSING',
                         '缺少退货率字段，首扫即退 fail-closed',
                         {'max_rate': as_float(max_rate, 0.0)})
            if as_float(return_rate, 0.0) > as_float(max_rate, 0.0) + EPS:
                _blocked('RETURN_RATE_EXCEEDED',
                         '退货率超过首扫即退阈值，回落收货后退款',
                         {'max_rate': as_float(max_rate, 0.0),
                          'return_rate': as_float(return_rate, 0.0)})
        if as_bool(payload.get('is_blacklisted')) or as_bool(
                payload.get('risk_blacklisted')):
            _blocked('RISK_BLACKLISTED', '买家命中风控黑名单，回落收货后退款')
        require_risk_pass = as_bool(rule.get('require_risk_pass'), True)
        risk_pass = payload.get('risk_pass')
        if risk_pass is None:
            risk_pass = snapshot.get('risk_pass')
        if require_risk_pass and not as_bool(risk_pass, False):
            _blocked('RISK_NOT_PASSED',
                     '风控未通过或缺少风控结论，回落收货后退款')
        approved = (as_bool(payload.get('approved'))
                    or bool(payload.get('approval_id')))
        if amount > threshold + EPS and not approved:
            _blocked('APPROVAL_REQUIRED',
                     '首扫即退金额超过审批阈值，回落收货后退款',
                     {'approval_threshold': threshold})
        existing_refunds = self._collect_refunds(events)
        raw_seq = payload.get('refund_seq') if payload.get(
            'refund_seq') is not None else payload.get('seq')
        if raw_seq is None:
            for item in existing_refunds:
                if item.get('early_refund') and str(
                        item.get('status') or '') in (
                            'pending_l1', 'submitted', 'succeeded', 'processing'):
                    detail = self.get_after_sale(case.get('id'))
                    detail['refund'] = item
                    detail['idempotent'] = True
                    return detail
            seq = max([as_int(x.get('refund_seq'), 0)
                       for x in existing_refunds] or [0]) + 1
        else:
            seq = as_int(raw_seq, 0)
            if seq <= 0:
                raise OmniError('AFTER_SALE_REFUND_SEQ_INVALID', '退款序号非法',
                                {'refund_seq': raw_seq}, http_status=400)
            prev = self._latest_refund(events, seq)
            if prev and str((prev.get('payload') or {}).get('status') or '') in (
                    'pending_l1', 'submitted', 'succeeded', 'processing'):
                detail = self.get_after_sale(case.get('id'))
                detail['refund'] = prev.get('payload') or {}
                detail['idempotent'] = True
                return detail
        mode = str(snapshot.get('refund_mode') or 'original')
        channel = str(snapshot.get('refund_channel') or (
            'online_original' if mode == 'original' else (
                'cash' if mode == 'offline' else 'manual')))
        return_fee = snapshot.get('return_fee') or {}
        fee_amount = 0.0 if as_bool(return_fee.get('waived')) else round(
            as_float(return_fee.get('amount'), 0.0), 2)
        inspected_payload = (self._latest(events, STATE_INSPECTED)
                             or {}).get('payload') or {}
        chargeback = inspected_payload.get('chargeback') or {}
        chargeback_amount = round(
            as_float(chargeback.get('amount'), 0.0), 2) \
            if str(chargeback.get('status') or '') == 'applied' else 0.0
        net_amount = round(amount - fee_amount - chargeback_amount, 2)
        if net_amount <= EPS:
            _blocked('NET_AMOUNT_INVALID',
                     '扣除退货费/扣款后净退款金额必须大于 0',
                     {'return_fee': fee_amount,
                      'chargeback_deduction': chargeback_amount,
                      'net_amount': net_amount})
        if self.refund_port is None:
            raise OmniError('AFTER_SALE_REFUND_PORT_UNAVAILABLE',
                            '退款端口未配置（fail-closed）',
                            {'case_id': case.get('id')}, http_status=503)
        approved_payload = (self._latest(events, STATE_APPROVED)
                            or {}).get('payload') or {}
        record: Dict[str, Any] = {
            'refund_seq': seq, 'mode': mode, 'channel': channel,
            'amount': amount, 'gross_amount': amount,
            'return_fee': fee_amount,
            'chargeback_deduction': chargeback_amount,
            'net_amount': net_amount,
            'currency': snapshot.get('currency') or case.get('currency') or 'CNY',
            'status': 'pending_l1', 'requested_at': moment,
            'requested_by': actor_name, 'provider_ref': None, 'error': None,
            'early_refund': True, 'trigger': 'first_scan',
        }
        try:
            request = {
                'case_id': case.get('id'), 'case_no': case.get('case_no'),
                'refund_seq': seq, 'amount': amount, 'gross_amount': amount,
                'return_fee': fee_amount,
                'chargeback_deduction': chargeback_amount,
                'net_amount': net_amount,
                'currency': record['currency'], 'mode': mode,
                'channel': channel,
                'source_type': snapshot.get('source_type'),
                'source_id': snapshot.get('source_id'),
                'line_id': snapshot.get('line_id'),
                'return_order_id': approved_payload.get('return_order_id'),
                'retail_return_id': approved_payload.get('retail_return_id'),
                'early_refund': True, 'trigger': 'first_scan',
                'sla_hours': rule.get('sla_hours'),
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
        except Exception as exc:  # noqa: BLE001
            record['status'] = 'failed'
            record['error'] = str(exc)[:300]
            self._make_task(
                'after_sale_refund_retry:%s:%s' % (case.get('id'), seq),
                '售后退款重试：%s #%s' % (case.get('case_no'), seq),
                'channel_order_exception',
                {'case_id': case.get('id'), 'case_no': case.get('case_no'),
                 'refund_seq': seq, 'amount': amount, 'mode': mode,
                 'channel': channel, 'error': record['error'],
                 'early_refund': True},
                moment, priority='P1')
        if record['status'] != 'failed':
            self._finish_task('after_sale_refund_retry:%s:%s' % (
                case.get('id'), seq), moment, {'refunded': True})
        self._audit(case.get('id'), STATE_REFUND, record,
                    actor=actor_name, field_name='refund:%s' % seq,
                    moment=moment)
        action_result = {
            'status': 'allowed', 'amount': amount, 'net_amount': net_amount,
            'refund_seq': seq, 'provider_status': record['status'],
            'max_amount': max_amount, 'max_rate': max_rate,
            'return_rate': return_rate, 'sla_hours': rule.get('sla_hours'),
        }
        self._record_rule_action(
            source, trace, 'early_refund_on_first_scan', action_result,
            outcome='applied' if record['status'] != 'failed' else 'fallback',
            matched=True, actor=actor_name, moment=moment)
        self._audit(case.get('id'), STATE_EARLY_REFUND, action_result,
                    actor=actor_name, moment=moment)
        self._emit(case.get('id'), EVENT_REFUND_REQUESTED, {
            'case_id': case.get('id'), 'refund_seq': seq,
            'amount': amount, 'net_amount': net_amount, 'mode': mode,
            'channel': channel, 'status': record['status'],
            'early_refund': True,
        }, actor=actor_name, moment=moment)
        self._case_service().touch_case(case.get('id'), actor=actor_name)
        detail = self.get_after_sale(case.get('id'))
        detail['refund'] = record
        detail['idempotent'] = False
        return detail

    def assign_disposition(self, case_id: Any,
                           payload: Optional[Dict[str, Any]] = None,
                           actor: Any = None) -> Dict[str, Any]:
        """售后处置：只调 InventoryPostingService 过账，不直写库存事实表。"""
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        events = self._events(case.get('id'))
        if self._latest(events, STATE_REJECTED):
            raise OmniError('AFTER_SALE_ALREADY_REJECTED',
                            '售后申请已被拒绝，不可处置',
                            {'case_id': case.get('id')}, http_status=409)
        snapshot = (self._latest(events, STATE_PREJUDGE) or {}).get('payload') or {}
        if not snapshot:
            raise OmniError('AFTER_SALE_PREJUDGE_MISSING', '缺少售后预判快照',
                            {'case_id': case.get('id')}, http_status=409)
        assign_rule = snapshot.get('assign_disposition') or {}
        if not isinstance(assign_rule, dict):
            assign_rule = {}
        disposition = str(payload.get('disposition')
                          or assign_rule.get('disposition')
                          or snapshot.get('disposition_suggested') or '')
        if disposition not in RETURN_DISPOSITIONS:
            raise OmniError('AFTER_SALE_DISPOSITION_INVALID', '库存处置方式非法',
                            {'disposition': disposition,
                             'allowed': list(RETURN_DISPOSITIONS)},
                            http_status=400)
        raw_as_of = payload.get('as_of') or payload.get('now')
        moment = (_parse_dt(raw_as_of) or _parse_dt(now())
                  or datetime.now()).strftime('%Y-%m-%d %H:%M:%S')
        actor_name = str(actor or 'system:omni')
        qty = as_float(payload.get('qty'), as_float(snapshot.get('qty'), 0.0))
        location_id = as_int(
            payload.get('target_location_id') or payload.get('location_id')
            or assign_rule.get('target_location_id')
            or snapshot.get('return_location_id'))
        postings = self._post_inbound(
            as_int(case.get('id')), snapshot,
            {'location_id': location_id,
             'item_id': payload.get('item_id') or snapshot.get('item_id'),
             'uom_id': payload.get('uom_id') or snapshot.get('uom_id')},
            moment, actor_name,
            [{'kind': 'disposition', 'qty': qty,
              'stock_status': DISPOSITION_STOCK_STATUS.get(disposition)}])
        result = {
            'case_id': as_int(case.get('id')), 'disposition': disposition,
            'stock_status': DISPOSITION_STOCK_STATUS.get(disposition),
            'target_location_id': location_id, 'qty': qty,
            'postings': postings, 'assigned_by': actor_name,
            'assigned_at': moment,
        }
        trace = str(snapshot.get('trace_key') or 'after_sale:%s'
                    % case.get('case_no'))
        self._record_rule_action(
            self._source_ref(snapshot), trace + ':assign_disposition',
            'assign_disposition', result, outcome='applied',
            matched=bool(assign_rule), actor=actor_name, moment=moment)
        self._audit(case.get('id'), STATE_DISPOSITION, result,
                    actor=actor_name, moment=moment)
        self._emit(case.get('id'), 'omni.after_sale.disposition_assigned',
                   result, actor=actor_name, moment=moment)
        return result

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
        warn_hours = as_int(payload.get('platform_warn_hours'),
                            self._param_int(PARAM_PLATFORM_WARN_HOURS,
                                            DEFAULT_PLATFORM_WARN_HOURS,
                                            org_id=case.get('org_id')))
        warn_at = snapshot.get('platform_warn_at')
        if not warn_at and due_dt is not None:
            warn_at = (due_dt - timedelta(
                hours=max(warn_hours, 0))).strftime('%Y-%m-%d %H:%M:%S')
        seconds_remaining = None
        if due_dt is not None:
            seconds_remaining = int((due_dt - as_of).total_seconds())
        overdue = bool(required and due_dt is not None
                       and seconds_remaining is not None
                       and seconds_remaining < 0 and sync_state != 'synced')
        warn_dt = _parse_dt(warn_at)
        warning = bool(required and not overdue and warn_dt is not None
                       and as_of >= warn_dt and sync_state != 'synced')
        overdue_ev = self._latest(events, STATE_PLATFORM_OVERDUE)
        if not overdue:
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = False
            detail['sla'] = {
                'required': required, 'status': sync_state,
                'due_at': due_at, 'warn_at': warn_at,
                'warn_hours': warn_hours,
                'seconds_remaining': seconds_remaining,
                'overdue': False, 'warning': warning,
                'escalated': overdue_ev is not None,
            }
            return detail
        if overdue_ev:
            detail = self.get_after_sale(case.get('id'))
            detail['idempotent'] = True
            detail['sla'] = {
                'required': required, 'status': 'overdue',
                'due_at': due_at, 'warn_at': warn_at,
                'warn_hours': warn_hours,
                'seconds_remaining': seconds_remaining, 'overdue': True,
                'warning': False,
                'escalated': True,
            }
            return detail
        case_id_int = as_int(case.get('id'))
        arb_no = self._case_no('AR')
        opened = self._case_service().open_case({
            'case_no': arb_no,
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
            'owner_user_id': payload.get('owner_user_id')
            or case.get('owner_user_id'),
            'org_id': case.get('org_id'),
            'currency': case.get('currency'),
            'detected_at': moment,
            'parent_case_id': case_id_int,
            'allow_cross_type_parent': True,
            'external_ref': 'arb:%s' % case_id_int,
            'remark': 'after_sale_arbitration',
        }, actor=actor_name, commit=True) or {}
        arbitration_case_id = as_int(opened.get('id'))
        self._case_service().set_stage(arbitration_case_id, 'escalated',
                                       actor=actor_name, commit=True)
        task_code = self._make_task(
            'after_sale_arbitration:%s' % case_id_int,
            '平台售后超时仲裁：%s' % case.get('case_no'),
            'after_sale_arbitration',
            {'case_id': case_id_int, 'case_no': case.get('case_no'),
             'arbitration_case_id': arbitration_case_id,
             'arbitration_case_no': arb_no,
             'external_after_sale_no': snapshot.get('platform_after_sale_no'),
             'shop_id': snapshot.get('shop_id'),
             'due_at': due_at, 'overdue_seconds': abs(seconds_remaining or 0)},
            moment, priority='P0', due_at=due_at)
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
        self._case_service().touch_case(case_id_int, actor=actor_name)
        detail = self.get_after_sale(case_id_int)
        detail['idempotent'] = False
        detail['sla'] = {
            'required': required, 'status': 'overdue',
            'due_at': due_at, 'warn_at': warn_at,
            'warn_hours': warn_hours,
            'seconds_remaining': seconds_remaining,
            'overdue': True, 'warning': False, 'escalated': True,
            'arbitration_case_id': arbitration_case_id,
            'arbitration_task_id': task_code,
        }
        return detail

    # ------------------------------------------------------------------ 协商 / 仲裁
    NEGOTIATION_RESULTS = ('ACCEPTED', 'REJECTED', 'PARTIAL', 'ESCALATED',
                           'TIMEOUT')
    NEGOTIATION_REJECT_ACTIONS = ('REJECTED', 'REJECT', 'TIMEOUT')

    def _business_dict_codes(self, enum_type_id: str) -> Optional[List[str]]:
        """读取可扩展业务字典值；字典表 / 值缺失返回 None（不阻断）。"""
        if not self._has_table('enum_values'):
            return None
        try:
            found = rows(
                self.ds,
                'SELECT code FROM enum_values WHERE enum_type_id = ? '
                'AND is_active = 1 ORDER BY sort_order ASC', [enum_type_id])
        except Exception:  # noqa: BLE001
            return None
        codes = [str(item.get('code')) for item in found if item.get('code')]
        return codes or None

    def record_negotiation_event(self, case_id: Any, payload: Dict[str, Any],
                                 actor: Any = None) -> Dict[str, Any]:
        """记录协商 / 仲裁内部动作：写 case 事件 + 可选举证（不新增状态列）。"""
        payload = dict(payload or {})
        case = self._after_sale_case(case_id)
        case_id_int = as_int(case.get('id'))
        events = self._events(case_id_int)
        moment = str(payload.get('at') or payload.get('occurred_at') or now())
        actor_name = str(actor or 'system:omni')

        result = str(payload.get('result') or payload.get('outcome') or '').strip().upper()
        action = str(payload.get('action') or '').strip().upper()
        result_codes = (self._business_dict_codes('after_sale_negotiation_result')
                        or list(self.NEGOTIATION_RESULTS))
        if result:
            if result not in result_codes:
                raise OmniError(
                    'AFTER_SALE_NEGOTIATION_RESULT_INVALID',
                    '协商结果不在业务字典中',
                    {'result': result, 'allowed': result_codes}, http_status=400)
        reason_code = str(payload.get('reason_code') or '').strip()
        if result in ('REJECTED', 'TIMEOUT') or action in ('REJECTED', 'TIMEOUT'):
            if not reason_code:
                raise OmniError(
                    'AFTER_SALE_NEGOTIATION_REASON_REQUIRED',
                    '拒绝 / 超时必须提供业务字典原因', {'result': result},
                    http_status=400)
            reject_codes = self._business_dict_codes('after_sale_reject_reason')
            if reject_codes is not None and reason_code not in reject_codes:
                raise OmniError(
                    'AFTER_SALE_NEGOTIATION_REASON_INVALID',
                    '协商拒绝原因不在业务字典中',
                    {'reason_code': reason_code,
                     'allowed': reject_codes}, http_status=400)

        seq = len([ev for ev in events
                   if ev.get('action') == STATE_NEGOTIATION]) + 1
        evidence = None
        evidence_payload = payload.get('evidence')
        has_evidence = bool(
            isinstance(evidence_payload, dict) and evidence_payload
            or payload.get('evidence_content') or payload.get('evidence_type')
            or payload.get('attachment_ids') or payload.get('attachments'))
        if has_evidence:
            from meta.services.case_evidence_service import submit_evidence
            ev_src = evidence_payload if isinstance(evidence_payload, dict) else {}
            ev_payload = {
                'case_id': case_id_int,
                'scene': ev_src.get('scene') or payload.get('scene')
                or 'after_sale_negotiation',
                'evidence_type': ev_src.get('evidence_type')
                or payload.get('evidence_type') or 'TEXT',
                'content': ev_src.get('content') or payload.get('evidence_content')
                or payload.get('content'),
                'submitted_by_type': ev_src.get('submitted_by_type')
                or payload.get('submitted_by_type') or 'AGENT',
                'submitted_by_id': ev_src.get('submitted_by_id')
                or payload.get('submitted_by_id')
                or (as_int(actor) or None),
                'attachment_ids': ev_src.get('attachment_ids')
                or payload.get('attachment_ids') or payload.get('attachments'),
                'link_role': ev_src.get('link_role') or payload.get('link_role'),
                'visibility': ev_src.get('visibility') or payload.get('visibility'),
                'remark': ev_src.get('remark') or payload.get('remark'),
            }
            evidence = submit_evidence(self.ds, ev_payload, actor=actor_name,
                                       at=moment)

        event_payload = {
            'case_id': case_id_int, 'seq': seq,
            'result': result or None,
            'reason_code': reason_code or None,
            'reason_text': payload.get('reason_text'),
            'content': payload.get('content'),
            'scene': payload.get('scene') or 'after_sale_negotiation',
            'evidence_id': (evidence or {}).get('id'),
            'at': moment,
        }
        self._audit(case_id_int, STATE_NEGOTIATION, event_payload,
                    actor=actor_name, field_name='negotiation:%s' % seq,
                    moment=moment)
        self._emit(case_id_int, EVENT_NEGOTIATION, event_payload,
                   actor=actor_name, moment=moment)
        case_service = self._case_service()
        if hasattr(case_service, 'touch_case'):
            case_service.touch_case(case_id_int, actor=actor_name)
        detail = self.get_after_sale(case_id_int)
        detail['idempotent'] = False
        detail['negotiation'] = {
            'seq': seq, 'result': result or None,
            'reason_code': reason_code or None,
            'evidence_id': (evidence or {}).get('id'),
            'at': moment,
        }
        detail['evidence'] = evidence
        return detail

    # ------------------------------------------------------------------ 平台消息转 case
    PLATFORM_MESSAGE_CASE_TYPE = 'omni_platform_message'

    def convert_platform_message(self, payload: Dict[str, Any],
                                 actor: Any = None) -> Dict[str, Any]:
        """平台消息一键转 case：channel + external_message_id 幂等。"""
        payload = dict(payload or {})
        actor_name = str(actor or 'system:omni')
        moment = str(payload.get('at') or now())
        external_message_id = str(
            payload.get('external_message_id') or payload.get('message_id')
            or payload.get('external_event_id') or '').strip()
        if not external_message_id:
            raise OmniError('PLATFORM_MESSAGE_ID_REQUIRED',
                            'external_message_id 必填', {}, http_status=400)
        shop_id = as_int(payload.get('shop_id')) or None
        channel_code = str(payload.get('channel') or '').strip()
        if not channel_code and shop_id and self._has_table('channel_shops'):
            shop_cols = self._cols('channel_shops')
            code_col = ('channel_code'
                        if 'channel_code' in shop_cols
                        else ('code' if 'code' in shop_cols else None))
            if code_col:
                shop = self._first(
                    'SELECT %s AS shop_code FROM channel_shops WHERE id = ?'
                    % code_col, [shop_id])
                channel_code = str((shop or {}).get('shop_code') or '')
        channel_code = channel_code or 'unknown'
        external_ref = 'platform_message:%s:%s' % (
            channel_code, external_message_id)
        existing = self._first(
            'SELECT * FROM cases WHERE external_ref = ? AND tenant_id = ?',
            [external_ref, tenant_id()]) or self._first(
            'SELECT * FROM cases WHERE external_ref = ?', [external_ref])
        if existing:
            return {
                'idempotent': True,
                'case': {
                    'id': as_int(existing.get('id')),
                    'case_no': existing.get('case_no'),
                    'case_type_code': existing.get('case_type_code'),
                    'status': existing.get('status'),
                    'source_object_type': existing.get('source_object_type'),
                    'source_object_id': existing.get('source_object_id'),
                    'external_ref': existing.get('external_ref'),
                },
                'channel': channel_code,
                'external_message_id': external_message_id,
            }
        case_type_code = str(
            payload.get('case_type_code') or self.PLATFORM_MESSAGE_CASE_TYPE)
        content = payload.get('content') or payload.get('body') \
            or payload.get('text') or ''
        buyer = str(payload.get('buyer_nick') or payload.get('buyer_name') or '')
        title = str(payload.get('title') or (
            '平台消息：%s' % (buyer or external_message_id)))[:200]
        opened = self._case_service().open_case({
            'case_no': self._case_no('PM'),
            'case_type_code': case_type_code,
            'source_object_type': 'platform_message',
            'source_object_id': str(external_message_id),
            'source_doc_no': str(external_message_id),
            'channel': 'API',
            'title': title,
            'description': str(content or '')[:2000],
            'severity': str(payload.get('severity') or 'minor'),
            'owner_user_id': payload.get('owner_user_id'),
            'org_id': payload.get('org_id'),
            'detected_at': moment,
            'external_ref': external_ref,
            'remark': 'platform_message',
        }, actor=actor_name, commit=True) or {}
        case_id_int = as_int(opened.get('id'))
        return {
            'idempotent': False,
            'case': {
                'id': case_id_int,
                'case_no': opened.get('case_no'),
                'case_type_code': opened.get('case_type_code') or case_type_code,
                'status': opened.get('status'),
                'source_object_type': 'platform_message',
                'source_object_id': str(external_message_id),
                'external_ref': external_ref,
            },
            'channel': channel_code,
            'external_message_id': external_message_id,
            'shop_id': shop_id,
        }

