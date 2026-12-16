# -*- coding: utf-8 -*-
"""B2C 电商 P2 平台售后镜像与全渠道售后执行桥（入口）。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md
      §2.8 / §3.5 / §4.4 / §7.3 / §11.4 P2-T1/P2-T2

实现拆分:
  · channel_after_sale_common.py 常量与时间/哈希工具
  · channel_after_sale_sync.py 平台镜像同步 + 时效/仲裁巡检
  · channel_after_sale_bridge.py 全渠道执行桥 / 凭证 / 退货面单 / 退货物流
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.repository_support import column_exists, table_exists
from meta.services.channel_after_sale_bridge import (
    ChannelAfterSaleBridgeMixin,
)
from meta.services.channel_after_sale_common import (
    ACTIVE_ARBITRATION, AFTER_SALE_OBJECT, AFTER_SALE_STATUSES,
    AFTER_SALE_TABLE, AFTER_SALE_TYPES, ARBITRATION_VALUES, EPS,
    EXTERNAL_STATUS_MAP, INTERCEPT_VALUES, MIRROR_FIELDS, OMNI_TYPE_MAP,
    READONLY_REF_FIELDS, STATUS_RANK, TERMINAL_STATUSES, TYPE_ALIASES,
    _fmt, _parse_dt, _short_hash,
)
from meta.services.channel_after_sale_sync import ChannelAfterSaleSyncMixin
from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, transaction_scope, write_audit,
)


class ChannelAfterSaleService(ChannelAfterSaleSyncMixin,
                               ChannelAfterSaleBridgeMixin):
    def __init__(self, data_source, after_sale_service: Any = None,
                 refund_port: Any = None):
        self.ds = data_source
        self._after_sale_impl = after_sale_service
        self._refund_port = refund_port

    # ------------------------------------------------------------------ helpers
    def _has_table(self, table: str) -> bool:
        return table_exists(self.ds, table)

    def _after_sale(self):
        if self._after_sale_impl is None:
            from meta.services.omni_after_sale_service import OmniAfterSaleService
            self._after_sale_impl = OmniAfterSaleService(
                self.ds, refund_port=self._refund_port)
        return self._after_sale_impl

    def _shop(self, shop_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                     [as_int(shop_id)])
        if not found:
            raise OmniError('CHANNEL_SHOP_NOT_FOUND', '渠道店铺不存在',
                            {'shop_id': as_int(shop_id)}, http_status=404)
        return found[0]

    def _ensure_task(self, code: str, title: str, kind: str,
                     inputs: Dict[str, Any], moment: str,
                     priority: str = 'P1') -> str:
        """幂等异常 task：以确定性 code 作为 tasks.id，重复命中直接返回。"""
        code = str(code)[:40]
        if not self._has_table('tasks'):
            return ''
        def has(col):
            return column_exists(self.ds, 'tasks', col)
        if has('code'):
            existing = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return str(existing[0].get('id') or code)
        elif has('id'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE id = ?',
                            [code])
            if existing:
                return str(existing[0].get('id') or code)
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': title, 'type': 'exception', 'status': 'pending',
            'priority': priority, 'executor_type': 'human',
            'task_kind': kind, 'inputs': dumps_json(inputs or {}),
            'created_at': moment, 'created_by': 'system:omni',
        }
        insert_cols = [key for key in row if has(key)]
        if not insert_cols:
            return ''
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [row[key] for key in insert_cols])
        return code

    def _close_task(self, code: str, moment: str) -> None:
        if not code or not self._has_table('tasks'):
            return
        def has(col):
            return column_exists(self.ds, 'tasks', col)
        if has('code'):
            found = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?', [code])
        elif has('id'):
            found = rows(self.ds, 'SELECT * FROM tasks WHERE id = ?', [code])
        else:
            return
        if not found:
            return
        updates: Dict[str, Any] = {}
        if has('status'):
            updates['status'] = 'done'
        if has('updated_at'):
            updates['updated_at'] = moment
        if not updates:
            return
        self.ds.execute(
            'UPDATE tasks SET %s WHERE id = ?'
            % ', '.join('%s = ?' % key for key in updates),
            list(updates.values()) + [found[0].get('id')])

    def _audit(self, after_sale_id: int, action: str, old: Any = None,
               new: Any = None, actor: Any = None,
               extra: Optional[Dict[str, Any]] = None) -> None:
        write_audit(self.ds, AFTER_SALE_OBJECT, as_int(after_sale_id), action,
                    old=old, new=new, actor=actor, extra=extra)

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        keys = [key for key in row if column_exists(self.ds, table, key)]
        if not keys:
            return 0
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _update(self, table: str, row_id: Any, values: Dict[str, Any]) -> None:
        updates = {key: value for key, value in (values or {}).items()
                   if column_exists(self.ds, table, key)}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [row_id])

    def _decode(self, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        out = dict(row)
        mapping = loads_json(out.get('items_mapping'), None)
        if isinstance(mapping, str):
            mapping = None
        out['items_mapping'] = mapping if isinstance(mapping, list) else []
        refs = loads_json(out.get('platform_evidence_refs'), None)
        if isinstance(refs, str):
            refs = None
        out['platform_evidence_refs'] = refs if isinstance(refs, list) else []
        return out

    def _row(self, after_sale_id: Any) -> Dict[str, Any]:
        found = rows(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % AFTER_SALE_TABLE,
            [as_int(after_sale_id)])
        if not found:
            raise OmniError('CHANNEL_AFTER_SALE_NOT_FOUND', '渠道售后单不存在',
                            {'after_sale_id': as_int(after_sale_id)},
                            http_status=404)
        return found[0]

    def _resolve_order(self, shop: Dict[str, Any], external_order_no: str,
                       sales_order_id: Any = None) -> Optional[int]:
        sid = as_int(sales_order_id)
        if sid:
            found = rows(self.ds, 'SELECT id FROM sales_orders WHERE id = ?',
                         [sid])
            return sid if found else None
        order_no = str(external_order_no or '').strip()
        if not order_no:
            return None
        if self._has_table('channel_order_exts'):
            ext = rows(
                self.ds,
                'SELECT sales_order_id FROM channel_order_exts '
                'WHERE shop_id = ? AND external_order_no = ? LIMIT 1',
                [as_int(shop.get('id')), order_no])
            if ext and as_int(ext[0].get('sales_order_id')):
                return as_int(ext[0].get('sales_order_id'))
        code = shop.get('channel_code')
        found = rows(
            self.ds,
            'SELECT id FROM sales_orders WHERE source_order_no = ? '
            'AND (order_source = ? OR channel = ?) ORDER BY id DESC LIMIT 1',
            [order_no, code, code])
        if found:
            return as_int(found[0].get('id'))
        # 平台单号可能直接落在 order_no
        found = rows(
            self.ds,
            'SELECT id FROM sales_orders WHERE order_no = ? LIMIT 1',
            [order_no])
        return as_int(found[0].get('id')) if found else None

    def _resolve_item_by_sku(self, shop_id: int,
                             external_sku_id: Any) -> Optional[int]:
        sku = str(external_sku_id or '').strip()
        if not sku or not self._has_table('channel_listings'):
            return None
        found = rows(
            self.ds,
            'SELECT item_id FROM channel_listings '
            'WHERE shop_id = ? AND external_sku_id = ? '
            "ORDER BY CASE mapping_status WHEN 'mapped' THEN 0 ELSE 1 END, "
            'id ASC LIMIT 1',
            [shop_id, sku])
        return as_int(found[0].get('item_id')) if found else None

    def _find_order_line(self, sales_order_id: int,
                         item_id: int) -> Optional[Dict[str, Any]]:
        if not item_id:
            return None
        found = rows(
            self.ds,
            'SELECT * FROM sales_order_lines WHERE order_id = ? AND item_id = ? '
            'ORDER BY id ASC LIMIT 1',
            [as_int(sales_order_id), as_int(item_id)])
        return found[0] if found else None

    def _normalize_items(self, shop_id: int, sales_order_id: Optional[int],
                         raw_items: Optional[List[Any]]) -> tuple:
        if raw_items is None:
            return None, False
        items: List[Dict[str, Any]] = []
        mapping_missing = False
        for raw in raw_items or []:
            if isinstance(raw, dict):
                entry = dict(raw)
            else:
                entry = {'external_sku_id': str(raw)}
            sku = (entry.get('external_sku_id') or entry.get('sku')
                   or entry.get('sku_id'))
            if sku is not None:
                entry['external_sku_id'] = str(sku)
            item_id = as_int(entry.get('item_id'))
            if not item_id and sku:
                item_id = as_int(self._resolve_item_by_sku(shop_id, sku))
                if item_id:
                    entry['item_id'] = item_id
            if item_id and sales_order_id:
                entry['item_id'] = item_id
                if not as_int(entry.get('sales_order_line_id')):
                    line = self._find_order_line(sales_order_id, item_id)
                    if line:
                        entry['sales_order_line_id'] = as_int(line.get('id'))
            if not item_id:
                mapping_missing = True
            if entry.get('qty') is not None:
                entry['qty'] = as_float(entry.get('qty'), 1.0)
            items.append(entry)
        return items, mapping_missing

    def _refundable_amount(self, sales_order_id: Optional[int],
                           items: Optional[List[Dict[str, Any]]]) -> Optional[float]:
        if not sales_order_id:
            return None
        lines = rows(
            self.ds,
            'SELECT * FROM sales_order_lines WHERE order_id = ?',
            [as_int(sales_order_id)])
        if not lines:
            return None
        item_ids = {
            as_int(item.get('item_id')) for item in (items or [])
            if as_int(item.get('item_id'))
        }
        if item_ids:
            scoped = [line for line in lines
                      if as_int(line.get('item_id')) in item_ids]
            if scoped:
                lines = scoped
        total = 0.0
        for line in lines:
            if line.get('net_amount') is not None:
                total += as_float(line.get('net_amount'))
            elif line.get('gross_amount') is not None:
                total += as_float(line.get('gross_amount'))
            else:
                total += (as_float(line.get('qty')) *
                          as_float(line.get('unit_price')))
        return round(total, 4)

    def _completion_allowed(self, record: Dict[str, Any],
                            after_sale_type: str,
                            actual_refund: Any = None) -> bool:
        if as_int(record.get('internal_return_order_id')):
            return True
        if as_int(record.get('internal_exchange_order_id')):
            return True
        if record.get('refund_request_ref'):
            return True
        if after_sale_type == 'refund_only' and actual_refund is not None:
            return as_float(actual_refund) > 0
        return False

    # ------------------------------------------------------------------ 查询
    def get_after_sale(self, after_sale_id: Any) -> Dict[str, Any]:
        return self._decode(self._row(after_sale_id)) or {}

    def list_after_sales(self, filters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        data = dict(filters or {})
        clauses: List[str] = ['1 = 1']
        params: List[Any] = []
        for key in ('shop_id', 'sales_order_id', 'status', 'after_sale_type',
                    'external_order_no', 'arbitration_status'):
            if data.get(key) not in (None, ''):
                value = (as_int(data.get(key))
                         if key in ('shop_id', 'sales_order_id')
                         else str(data.get(key)))
                clauses.append('%s = ?' % key)
                params.append(value)
        found = rows(
            self.ds,
            'SELECT * FROM %s WHERE %s ORDER BY id DESC'
            % (AFTER_SALE_TABLE, ' AND '.join(clauses)),
            params)
        return [self._decode(item) for item in found]

