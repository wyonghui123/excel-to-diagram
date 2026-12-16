# -*- coding: utf-8 -*-
"""B2C 电商 P2 平台账单导入 / 匹配 / 差异任务。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md
      §2.9 / §3.6 / §7.3 P2-T3 / P2-T4

实现拆分:
  · channel_settlement_common.py 常量与工具
  · channel_settlement_review.py 差异忽略 / 财务确认 / 利润只读输入
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.repository_support import column_exists, table_exists
from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, tenant_id, transaction_scope, write_audit,
)
from meta.services.channel_settlement_common import (
    AFTER_SALE_TABLE, BILL_OBJECT, BILL_STATUSES, BILL_TABLE, BILL_TYPES,
    CONFIRM_PERMISSION, DIFF_TEXT, EPS, FEE_LINE_TYPES, LINE_OBJECT,
    LINE_TABLE, LINE_TYPES, MATCH_STATUSES, _parse_dt, _round, _short_hash,
)
from meta.services.channel_settlement_review import (
    ChannelSettlementReviewMixin,
)


class ChannelSettlementService(ChannelSettlementReviewMixin):
    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ helpers
    def _has_table(self, table: str) -> bool:
        return table_exists(self.ds, table)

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

    def _shop(self, shop_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                     [as_int(shop_id)])
        if not found:
            raise OmniError('CHANNEL_SHOP_NOT_FOUND', '渠道店铺不存在',
                            {'shop_id': as_int(shop_id)}, http_status=404)
        return found[0]

    def _bill_row(self, bill_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM %s WHERE id = ?' % BILL_TABLE,
                     [as_int(bill_id)])
        if not found:
            raise OmniError('CHANNEL_SETTLEMENT_BILL_NOT_FOUND', '账单批次不存在',
                            {'bill_id': as_int(bill_id)}, http_status=404)
        return found[0]

    def _line_rows(self, bill_id: Any) -> List[Dict[str, Any]]:
        return rows(
            self.ds,
            'SELECT * FROM %s WHERE bill_id = ? ORDER BY line_no ASC, id ASC'
            % LINE_TABLE, [as_int(bill_id)])

    def _decode_line(self, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        out = dict(row)
        raw = loads_json(out.get('raw_json'), None)
        out['raw_json'] = raw if isinstance(raw, (dict, list)) else (
            None if raw in (None, '') else raw)
        return out

    def _ensure_task(self, code: str, title: str, kind: str,
                     inputs: Dict[str, Any], moment: str,
                     priority: str = 'P1') -> str:
        code = str(code)[:40]
        if not table_has_column(self.ds, 'tasks', 'id'):
            return ''
        has_code = column_exists(self.ds, 'tasks', 'code')
        if has_code:
            existing = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?',
                            [code])
        else:
            existing = rows(self.ds, 'SELECT * FROM tasks WHERE id = ?',
                            [code])
        if existing:
            return str(existing[0].get('id') or code)
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': title, 'type': 'exception', 'status': 'pending',
            'priority': priority, 'executor_type': 'human',
            'task_kind': kind, 'inputs': dumps_json(inputs or {}),
            'created_at': moment,
        }
        insert_cols = [key for key in row
                       if column_exists(self.ds, 'tasks', key)]
        if not insert_cols:
            return ''
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [row[key] for key in insert_cols])
        return code

    def _close_task(self, code: Any, moment: str) -> None:
        code = str(code or '')[:40]
        if not code or not table_has_column(self.ds, 'tasks', 'id'):
            return
        if column_exists(self.ds, 'tasks', 'code'):
            found = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?', [code])
        else:
            found = rows(self.ds, 'SELECT * FROM tasks WHERE id = ?', [code])
        if not found:
            return
        updates: Dict[str, Any] = {}
        if column_exists(self.ds, 'tasks', 'status'):
            updates['status'] = 'done'
        if column_exists(self.ds, 'tasks', 'updated_at'):
            updates['updated_at'] = moment
        if not updates:
            return
        self.ds.execute(
            'UPDATE tasks SET %s WHERE id = ?'
            % ', '.join('%s = ?' % key for key in updates),
            list(updates.values()) + [found[0].get('id')])

    def _resolve_order(self, shop: Dict[str, Any], external_order_no: Any) -> Optional[int]:
        ext_no = str(external_order_no or '').strip()
        if not ext_no:
            return None
        if table_has_column(self.ds, 'channel_order_exts', 'external_order_no'):
            found = rows(
                self.ds,
                'SELECT sales_order_id FROM channel_order_exts '
                'WHERE shop_id = ? AND external_order_no = ? '
                'ORDER BY id ASC LIMIT 1',
                [as_int(shop.get('id')), ext_no])
            if found and as_int(found[0].get('sales_order_id')):
                return as_int(found[0].get('sales_order_id'))
        order_cols = {
            col for col in ('channel', 'order_source', 'order_no')
            if column_exists(self.ds, 'sales_orders', col)}
        params: List[Any] = [ext_no]
        sql = 'SELECT id FROM sales_orders WHERE source_order_no = ?'
        if 'channel' in order_cols:
            sql += ' AND (channel = ? OR channel IS NULL)'
            params.append(shop.get('channel_code'))
        elif 'order_source' in order_cols:
            sql += ' AND (order_source = ? OR order_source IS NULL)'
            params.append(shop.get('channel_code'))
        found = rows(self.ds, sql + ' ORDER BY id ASC LIMIT 1', params)
        if not found and 'order_no' in order_cols:
            found = rows(
                self.ds,
                'SELECT id FROM sales_orders WHERE order_no = ? '
                'ORDER BY id ASC LIMIT 1', [ext_no])
        return as_int(found[0].get('id')) if found else None

    def _resolve_item_by_sku(self, shop_id: Any, external_sku_id: Any) -> Optional[int]:
        sku = str(external_sku_id or '').strip()
        if not sku or not table_has_column(self.ds, 'channel_listings', 'external_sku_id'):
            return None
        found = rows(
            self.ds,
            'SELECT item_id FROM channel_listings WHERE shop_id = ? '
            "AND external_sku_id = ? AND item_id IS NOT NULL "
            "ORDER BY CASE WHEN mapping_status = 'mapped' THEN 0 ELSE 1 END, "
            'id ASC LIMIT 1',
            [as_int(shop_id), sku])
        if found and as_int(found[0].get('item_id')):
            return as_int(found[0].get('item_id'))
        return None

    def _order_line(self, sales_order_id: Any, item_id: Any) -> Optional[Dict[str, Any]]:
        if not sales_order_id or not item_id:
            return None
        if not table_has_column(self.ds, 'sales_order_lines', 'item_id'):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM sales_order_lines WHERE order_id = ? AND item_id = ? '
            'ORDER BY id ASC LIMIT 1',
            [as_int(sales_order_id), as_int(item_id)])
        return found[0] if found else None

    def _after_sale_row(self, shop_id: Any, external_after_sale_no: Any) -> Optional[Dict[str, Any]]:
        ext_no = str(external_after_sale_no or '').strip()
        if not ext_no or not self._has_table(AFTER_SALE_TABLE):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM %s WHERE shop_id = ? AND external_after_sale_no = ? '
            'LIMIT 1' % AFTER_SALE_TABLE,
            [as_int(shop_id), ext_no])
        return found[0] if found else None

    def _refresh_bill_summary(self, bill_id: Any, moment: str,
                              actor: Any) -> Dict[str, Any]:
        bill = self._bill_row(bill_id)
        lines = self._line_rows(bill_id)
        diff_count = len([x for x in lines
                          if x.get('match_status') == 'difference'])
        updates: Dict[str, Any] = {
            'line_count': len(lines),
            'difference_count': diff_count,
            'updated_at': moment,
            'updated_by': str(actor or 'system'),
        }
        if bill.get('status') != 'confirmed':
            updates['status'] = 'difference' if diff_count > 0 else 'matched'
        self._update(BILL_TABLE, as_int(bill_id), updates)
        return self._bill_row(bill_id)

    # ------------------------------------------------------------------ 读写入口
    def get_bill(self, bill_id: Any) -> Dict[str, Any]:
        bill = self._bill_row(bill_id)
        out = dict(bill)
        out['lines'] = [self._decode_line(x) for x in self._line_rows(bill_id)]
        return out

    def get_line(self, line_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM %s WHERE id = ?' % LINE_TABLE,
                     [as_int(line_id)])
        if not found:
            raise OmniError('CHANNEL_SETTLEMENT_LINE_NOT_FOUND', '账单明细不存在',
                            {'line_id': as_int(line_id)}, http_status=404)
        return self._decode_line(found[0]) or {}

    def list_bills(self, filters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        filters = filters or {}
        clauses = ['1 = 1']
        params: List[Any] = []
        shop_id = as_int(filters.get('shop_id'), 0)
        if shop_id:
            clauses.append('shop_id = ?')
            params.append(shop_id)
        status = str(filters.get('status') or '').strip()
        if status:
            clauses.append('status = ?')
            params.append(status)
        bill_type = str(filters.get('bill_type') or '').strip()
        if bill_type:
            clauses.append('bill_type = ?')
            params.append(bill_type)
        period_start = str(filters.get('period_start') or '').strip()
        if period_start:
            clauses.append('period_end >= ?')
            params.append(period_start[:10])
        period_end = str(filters.get('period_end') or '').strip()
        if period_end:
            clauses.append('period_start <= ?')
            params.append(period_end[:10])
        found = rows(
            self.ds,
            'SELECT * FROM %s WHERE %s ORDER BY id DESC'
            % (BILL_TABLE, ' AND '.join(clauses)), params)
        return found

    # ------------------------------------------------------------------ 导入
    def import_bill(self, payload: Dict[str, Any], actor: Optional[str] = None,
                    moment: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        moment = str(moment or now())
        actor_name = str(actor or 'system')
        shop_id = as_int(data.get('shop_id'))
        bill_no = str(data.get('bill_no') or '').strip()
        if not shop_id or not bill_no:
            raise OmniError(
                'CHANNEL_SETTLEMENT_FIELDS_REQUIRED', '缺少店铺或账单号',
                {'missing': [k for k, v in (
                    ('shop_id', shop_id), ('bill_no', bill_no)) if not v]},
                http_status=400)
        shop = self._shop(shop_id)
        bill_type = str(data.get('bill_type') or 'settlement').strip()
        if bill_type not in BILL_TYPES:
            raise OmniError('CHANNEL_SETTLEMENT_TYPE_INVALID', '账单类型不合法',
                            {'bill_type': bill_type}, http_status=400)
        fee_amount = as_float(data.get('fee_amount'), 0.0)
        refund_amount = as_float(data.get('refund_amount'), 0.0)
        subsidy_amount = as_float(data.get('subsidy_amount'), 0.0)
        if min(fee_amount, refund_amount, subsidy_amount) < 0:
            raise OmniError(
                'CHANNEL_SETTLEMENT_AMOUNT_NEGATIVE', '费用/退款/补贴合计不得为负',
                {'fee_amount': fee_amount, 'refund_amount': refund_amount,
                 'subsidy_amount': subsidy_amount}, http_status=400)
        source_hash = str(data.get('source_file_hash') or '').strip() or None

        # 幂等：按 (shop_id, bill_no) 或 source_file_hash
        if source_hash:
            existing = rows(
                self.ds,
                'SELECT * FROM %s WHERE shop_id = ? AND (bill_no = ? '
                'OR source_file_hash = ?) ORDER BY id ASC LIMIT 1' % BILL_TABLE,
                [shop_id, bill_no, source_hash])
        else:
            existing = rows(
                self.ds,
                'SELECT * FROM %s WHERE shop_id = ? AND bill_no = ? '
                'ORDER BY id ASC LIMIT 1' % BILL_TABLE,
                [shop_id, bill_no])
        if existing:
            bill = self._bill_row(existing[0].get('id'))
            return {
                'success': True, 'idempotent': True, 'bill': bill,
                'lines': [self._decode_line(x)
                          for x in self._line_rows(bill.get('id'))],
                'matched_count': 0, 'difference_count': as_int(
                    bill.get('difference_count')), 'task_ids': [],
                'issues': [],
            }

        raw_lines = data.get('lines') or []
        if not isinstance(raw_lines, list):
            raise OmniError('CHANNEL_SETTLEMENT_LINES_INVALID', 'lines 必须为数组',
                            {}, http_status=400)
        normalized_lines: List[Dict[str, Any]] = []
        seen_line_nos = set()
        for index, raw in enumerate(raw_lines, start=1):
            if not isinstance(raw, dict):
                raise OmniError('CHANNEL_SETTLEMENT_LINE_FIELDS_REQUIRED',
                                '账单明细格式非法', {'index': index},
                                http_status=400)
            line_type = str(raw.get('line_type') or '').strip()
            if line_type not in LINE_TYPES:
                raise OmniError(
                    'CHANNEL_SETTLEMENT_LINE_TYPE_INVALID', '账单明细类型不合法',
                    {'line_type': line_type, 'index': index}, http_status=400)
            if raw.get('amount') in (None, ''):
                raise OmniError(
                    'CHANNEL_SETTLEMENT_LINE_FIELDS_REQUIRED', '账单明细缺少金额',
                    {'index': index, 'field': 'amount'}, http_status=400)
            line_no = as_int(raw.get('line_no'), index)
            if line_no < 1 or line_no in seen_line_nos:
                raise OmniError(
                    'CHANNEL_SETTLEMENT_LINE_NO_INVALID', '账单明细行号非法或重复',
                    {'line_no': line_no, 'index': index}, http_status=400)
            seen_line_nos.add(line_no)
            raw_json = raw.get('raw_json')
            if isinstance(raw_json, (dict, list)):
                raw_json = dumps_json(raw_json)
            normalized_lines.append({
                'line_no': line_no,
                'line_type': line_type,
                'external_order_no': (
                    str(raw.get('external_order_no') or '').strip() or None),
                'external_after_sale_no': (
                    str(raw.get('external_after_sale_no') or '').strip() or None),
                'external_sku_id': (
                    str(raw.get('external_sku_id') or '').strip() or None),
                'qty': as_float(raw.get('qty'), 0.0) if raw.get('qty') not in (None, '') else None,
                'amount': as_float(raw.get('amount'), 0.0),
                'occurred_at': _parse_dt(raw.get('occurred_at')),
                'match_status': 'unmatched',
                'raw_json': raw_json,
                'created_at': moment,
            })

        batch_no = str(data.get('import_batch_no') or '').strip() or (
            'IMP-%s-%s' % (datetime.now().strftime('%Y%m%d'),
                           uuid.uuid4().hex[:8].upper()))
        bill_row = {
            'shop_id': shop_id,
            'bill_no': bill_no,
            'bill_type': bill_type,
            'period_start': _parse_dt(data.get('period_start')),
            'period_end': _parse_dt(data.get('period_end')),
            'currency_code': str(data.get('currency_code') or 'CNY').strip() or 'CNY',
            'total_amount': as_float(data.get('total_amount'), 0.0),
            'fee_amount': fee_amount,
            'refund_amount': refund_amount,
            'subsidy_amount': subsidy_amount,
            'source_file_ref': str(data.get('source_file_ref') or '').strip() or None,
            'source_file_hash': source_hash,
            'import_batch_no': batch_no,
            'status': 'imported',
            'line_count': len(normalized_lines),
            'difference_count': 0,
            'remark': str(data.get('remark') or '').strip() or None,
            'created_at': moment, 'created_by': actor_name,
            'updated_at': moment, 'updated_by': actor_name,
            'tenant_id': tenant_id(),
            'uid': hashlib.sha1(
                ('%s:%s' % (shop_id, bill_no)).encode('utf-8')).hexdigest()[:32],
        }
        try:
            with transaction_scope(self.ds):
                bill_id = self._insert(BILL_TABLE, bill_row)
                line_ids: List[int] = []
                for item in normalized_lines:
                    line_payload = dict(item)
                    line_payload.update({
                        'bill_id': bill_id, 'tenant_id': tenant_id(),
                        'updated_at': moment,
                    })
                    line_ids.append(self._insert(LINE_TABLE, line_payload))
                write_audit(
                    self.ds, BILL_OBJECT, bill_id, 'channel.settlement_imported',
                    new={'bill_no': bill_no, 'line_count': len(normalized_lines),
                         'shop_id': shop_id},
                    actor=actor_name,
                    extra={'bill_no': bill_no, 'shop_id': shop_id,
                           'channel_code': shop.get('channel_code'),
                           'import_batch_no': batch_no,
                           'line_count': len(normalized_lines),
                           'idempotent_key': '%s:%s' % (shop_id, bill_no)})
        except Exception as exc:  # noqa: BLE001 - 唯一键冲突并发时回退幂等
            if 'UNIQUE' in str(exc).upper():
                again = rows(
                    self.ds,
                    'SELECT * FROM %s WHERE shop_id = ? AND bill_no = ? '
                    'ORDER BY id ASC LIMIT 1' % BILL_TABLE,
                    [shop_id, bill_no])
                if again:
                    bill = self._bill_row(again[0].get('id'))
                    return {
                        'success': True, 'idempotent': True, 'bill': bill,
                        'lines': [self._decode_line(x)
                                  for x in self._line_rows(bill.get('id'))],
                        'matched_count': 0,
                        'difference_count': as_int(
                            bill.get('difference_count')),
                        'task_ids': [], 'issues': [],
                    }
            raise

        bill = self._bill_row(bill_id)
        result: Dict[str, Any] = {
            'success': True, 'idempotent': False, 'bill': bill,
            'lines': [self._decode_line(x)
                      for x in self._line_rows(bill_id)],
            'matched_count': 0, 'difference_count': 0,
            'task_ids': [], 'issues': [],
        }
        if as_bool(data.get('auto_match'), True):
            matched = self.match_bill(bill_id, actor=actor_name, moment=moment)
            result.update({
                'bill': matched.get('bill'),
                'lines': matched.get('lines'),
                'matched_count': matched.get('matched_count', 0),
                'difference_count': matched.get('difference_count', 0),
                'task_ids': matched.get('task_ids', []),
                'issues': matched.get('issues', []),
            })
        return result

    # ------------------------------------------------------------------ 匹配
    def _evaluate_line(self, shop: Dict[str, Any], line: Dict[str, Any],
                       duplicate: bool) -> Dict[str, Any]:
        resolved = {
            'sales_order_id': None, 'sales_order_line_id': None,
            'item_id': None,
        }
        line_type = str(line.get('line_type') or '')
        if line_type not in LINE_TYPES:
            return {'outcome': 'difference', 'reason': 'TYPE_UNKNOWN',
                    **resolved}
        if duplicate:
            return {'outcome': 'difference', 'reason': 'DUPLICATE_LINE',
                    **resolved}
        ext_order_no = str(line.get('external_order_no') or '').strip()
        ext_after_sale_no = str(
            line.get('external_after_sale_no') or '').strip()
        ext_sku = str(line.get('external_sku_id') or '').strip()
        amount = as_float(line.get('amount'), 0.0)

        if line_type == 'refund':
            if not ext_after_sale_no:
                return {'outcome': 'difference',
                        'reason': 'AFTER_SALE_NO_MISSING', **resolved}
            after_sale = self._after_sale_row(shop.get('id'), ext_after_sale_no)
            if not after_sale:
                return {'outcome': 'difference',
                        'reason': 'AFTER_SALE_NOT_FOUND', **resolved}
            order_id = as_int(after_sale.get('sales_order_id')) or None
            if not order_id and ext_order_no:
                order_id = self._resolve_order(shop, ext_order_no)
            if not order_id:
                return {'outcome': 'difference',
                        'reason': 'ORDER_NOT_MAPPED', **resolved}
            resolved['sales_order_id'] = order_id
            # SKU 行映射
            item_id = None
            if ext_sku:
                item_id = self._resolve_item_by_sku(shop.get('id'), ext_sku)
                if not item_id:
                    return {'outcome': 'difference', 'reason': 'SKU_UNMAPPED',
                            **resolved}
                order_line = self._order_line(order_id, item_id)
                if not order_line:
                    return {'outcome': 'difference',
                            'reason': 'ORDER_LINE_NOT_FOUND', **resolved}
                resolved['item_id'] = item_id
                resolved['sales_order_line_id'] = as_int(order_line.get('id'))
            else:
                mapping = loads_json(after_sale.get('items_mapping'), None)
                if isinstance(mapping, list):
                    for entry in mapping:
                        if not isinstance(entry, dict):
                            continue
                        mapped_item = as_int(entry.get('item_id')) or None
                        if mapped_item:
                            resolved['item_id'] = mapped_item
                            resolved['sales_order_line_id'] = (
                                as_int(entry.get('sales_order_line_id')) or None)
                            break
            ref = str(after_sale.get('refund_request_ref') or '').strip()
            actual = after_sale.get('actual_refund_amount')
            has_actual = actual not in (None, '')
            if not ref and not has_actual:
                return {'outcome': 'difference',
                        'reason': 'REFUND_MISMATCH', **resolved}
            if has_actual and abs(abs(amount) - as_float(actual)) > EPS:
                return {'outcome': 'difference',
                        'reason': 'REFUND_MISMATCH', **resolved}
            return {'outcome': 'matched', 'reason': None, **resolved}

        # 非退款行：费用/收入
        order_id = self._resolve_order(shop, ext_order_no) if ext_order_no else None
        if not ext_order_no:
            if line_type in FEE_LINE_TYPES:
                # 店铺级费用：不关联订单，进入店铺对账
                return {'outcome': 'matched', 'reason': None, **resolved}
            return {'outcome': 'difference', 'reason': 'NO_ORDER', **resolved}
        if not order_id:
            return {'outcome': 'difference', 'reason': 'NO_ORDER', **resolved}
        resolved['sales_order_id'] = order_id
        if ext_sku:
            item_id = self._resolve_item_by_sku(shop.get('id'), ext_sku)
            if not item_id:
                return {'outcome': 'difference', 'reason': 'SKU_UNMAPPED',
                        **resolved}
            order_line = self._order_line(order_id, item_id)
            if not order_line:
                return {'outcome': 'difference',
                        'reason': 'ORDER_LINE_NOT_FOUND', **resolved}
            resolved['item_id'] = item_id
            resolved['sales_order_line_id'] = as_int(order_line.get('id'))
            if line_type == 'order_income':
                expected = order_line.get('net_amount')
                if expected in (None, ''):
                    expected = order_line.get('gross_amount')
                if expected not in (None, '') and \
                        abs(amount - as_float(expected)) > EPS:
                    return {'outcome': 'difference',
                            'reason': 'AMOUNT_MISMATCH', **resolved}
        else:
            if line_type == 'order_income':
                order_lines = rows(
                    self.ds,
                    'SELECT * FROM sales_order_lines WHERE order_id = ? '
                    'ORDER BY id ASC', [as_int(order_id)])
                if len(order_lines) == 1:
                    single = order_lines[0]
                    resolved['sales_order_line_id'] = as_int(single.get('id'))
                    if as_int(single.get('item_id')):
                        resolved['item_id'] = as_int(single.get('item_id'))
                    expected = single.get('net_amount')
                    if expected in (None, ''):
                        expected = single.get('gross_amount')
                    if expected not in (None, '') and \
                            abs(amount - as_float(expected)) > EPS:
                        return {'outcome': 'difference',
                                'reason': 'AMOUNT_MISMATCH', **resolved}
        return {'outcome': 'matched', 'reason': None, **resolved}

    def match_bill(self, bill_id: Any, actor: Optional[str] = None,
                   moment: Optional[str] = None) -> Dict[str, Any]:
        bid = as_int(bill_id)
        moment = str(moment or now())
        actor_name = str(actor or 'system')
        bill = self._bill_row(bid)
        if bill.get('status') == 'confirmed':
            raise OmniError(
                'CHANNEL_SETTLEMENT_BILL_CONFIRMED', '账单已财务确认，不可重跑匹配',
                {'bill_id': bid}, http_status=409)
        shop = self._shop(bill.get('shop_id'))
        lines = self._line_rows(bid)
        task_ids: List[str] = []
        matched_count = 0
        difference_count = 0
        seen_keys: Dict[tuple, int] = {}

        with transaction_scope(self.ds):
            self._update(BILL_TABLE, bid, {
                'status': 'matching', 'updated_at': moment,
                'updated_by': actor_name,
            })
            for line in lines:
                if line.get('match_status') == 'ignored':
                    continue
                lid = as_int(line.get('id'))
                dup_key = (
                    str(line.get('line_type') or ''),
                    str(line.get('external_order_no') or ''),
                    str(line.get('external_after_sale_no') or ''),
                    str(line.get('external_sku_id') or ''),
                    str(_round(as_float(line.get('amount'), 0.0))),
                )
                duplicate = dup_key in seen_keys
                if not duplicate:
                    seen_keys[dup_key] = lid
                evaluation = self._evaluate_line(shop, line, duplicate)
                old_task_id = line.get('task_id')
                updates: Dict[str, Any] = {
                    'sales_order_id': evaluation.get('sales_order_id'),
                    'sales_order_line_id': evaluation.get('sales_order_line_id'),
                    'item_id': evaluation.get('item_id'),
                    'updated_at': moment,
                }
                if evaluation.get('outcome') == 'matched':
                    matched_count += 1
                    updates.update({
                        'match_status': 'matched', 'diff_reason': None,
                        'task_id': None,
                    })
                    if old_task_id:
                        self._close_task(old_task_id, moment)
                else:
                    difference_count += 1
                    reason_code = evaluation.get('reason') or 'TYPE_UNKNOWN'
                    reason_text = DIFF_TEXT.get(reason_code, reason_code)
                    code = 'CH-STL-%s' % _short_hash(
                        '%s:%s:%s' % (bid, lid, reason_code))
                    task_id = self._ensure_task(
                        code,
                        '账单差异[%s] %s' % (reason_code, bill.get('bill_no')),
                        'channel_settlement_diff',
                        {
                            'bill_id': bid, 'bill_no': bill.get('bill_no'),
                            'shop_id': as_int(bill.get('shop_id')),
                            'line_id': lid, 'line_no': as_int(line.get('line_no')),
                            'line_type': line.get('line_type'),
                            'diff_reason': reason_code,
                            'diff_text': reason_text,
                            'external_order_no': line.get('external_order_no'),
                            'external_after_sale_no':
                                line.get('external_after_sale_no'),
                            'external_sku_id': line.get('external_sku_id'),
                            'amount': _round(as_float(line.get('amount'), 0.0)),
                            'owner_role': 'finance',
                            'issue': 'SETTLEMENT_LINE_DIFF',
                        },
                        moment)
                    if task_id:
                        task_ids.append(task_id)
                    updates.update({
                        'match_status': 'difference',
                        'diff_reason': ('%s: %s' % (reason_code, reason_text))[:200],
                        'task_id': task_id or None,
                    })
                updates = {
                    key: value for key, value in updates.items()
                    if column_exists(self.ds, LINE_TABLE, key)}
                self._update(LINE_TABLE, lid, updates)
            bill = self._refresh_bill_summary(bid, moment, actor_name)
            if column_exists(self.ds, BILL_TABLE, 'matched_at'):
                self._update(BILL_TABLE, bid, {'matched_at': moment})
                bill = self._bill_row(bid)
            write_audit(
                self.ds, BILL_OBJECT, bid, 'channel.settlement_matched',
                new={'bill_no': bill.get('bill_no'), 'status': bill.get('status'),
                     'matched_count': matched_count,
                     'difference_count': difference_count},
                actor=actor_name,
                extra={'bill_id': bid, 'bill_no': bill.get('bill_no'),
                       'matched_count': matched_count,
                       'difference_count': difference_count,
                       'task_ids': task_ids})

        return {
            'success': True, 'idempotent': False, 'bill': bill,
            'lines': [self._decode_line(x) for x in self._line_rows(bid)],
            'matched_count': matched_count,
            'difference_count': difference_count,
            'task_ids': task_ids, 'issues': [],
        }
