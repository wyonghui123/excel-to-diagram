# -*- coding: utf-8 -*-
"""B2C 电商 P2 结算差异标注忽略 / 财务确认 / 利润只读输入（mixin）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, tenant_id, transaction_scope, write_audit,
)
from meta.services.channel_settlement_common import (
    AFTER_SALE_TABLE, BILL_OBJECT, BILL_STATUSES, BILL_TABLE, BILL_TYPES,
    CONFIRM_PERMISSION, DIFF_TEXT, EPS, FEE_LINE_TYPES, LINE_OBJECT,
    LINE_TABLE, LINE_TYPES, MATCH_STATUSES, _parse_dt, _round, _short_hash,
)


class ChannelSettlementReviewMixin:
    def mark_ignored(self, line_id: Any, payload: Optional[Dict[str, Any]] = None,
                     actor: Optional[str] = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        lid = as_int(line_id)
        moment = str(moment or now())
        actor_name = str(actor or 'system')
        data = dict(payload or {})
        reason = str(data.get('reason') or data.get('diff_reason') or '').strip()
        if not reason:
            raise OmniError('DIFF_REASON_REQUIRED', '标注忽略必须填写原因',
                            {'line_id': lid}, http_status=400)
        line = self.get_line(lid)
        bill = self._bill_row(line.get('bill_id'))
        if bill.get('status') == 'confirmed':
            raise OmniError(
                'CHANNEL_SETTLEMENT_BILL_CONFIRMED',
                '账单已财务确认，明细不可修改',
                {'bill_id': as_int(bill.get('id'))}, http_status=409)
        if line.get('match_status') not in ('unmatched', 'difference'):
            raise OmniError(
                'CHANNEL_SETTLEMENT_LINE_STATUS_INVALID',
                '仅未匹配或差异行可标注忽略',
                {'line_id': lid, 'match_status': line.get('match_status')},
                http_status=409)
        with transaction_scope(self.ds):
            if line.get('task_id'):
                self._close_task(line.get('task_id'), moment)
            self._update(LINE_TABLE, lid, {
                'match_status': 'ignored',
                'diff_reason': reason[:200],
                'task_id': None,
                'updated_at': moment,
            })
            bill = self._refresh_bill_summary(bill.get('id'), moment, actor_name)
            write_audit(
                self.ds, LINE_OBJECT, lid, 'channel.settlement_line_ignored',
                old={'match_status': line.get('match_status'),
                     'diff_reason': line.get('diff_reason')},
                new={'match_status': 'ignored', 'diff_reason': reason[:200]},
                actor=actor_name,
                extra={'line_id': lid, 'bill_id': as_int(bill.get('id')),
                       'reason': reason})
        return {
            'success': True, 'line': self.get_line(lid), 'bill': bill,
            'difference_count': as_int(bill.get('difference_count')),
            'task_ids': [], 'issues': [],
        }

    # ------------------------------------------------------------------ 财务确认
    def confirm_bill(self, bill_id: Any, payload: Optional[Dict[str, Any]] = None,
                     actor: Optional[str] = None,
                     permissions: Optional[List[str]] = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        if permissions is not None:
            perms = {str(x) for x in (permissions or [])}
            if '*' not in perms and CONFIRM_PERMISSION not in perms:
                raise OmniError(
                    'PERMISSION_DENIED', '缺少财务确认权限',
                    {'required_permission': CONFIRM_PERMISSION},
                    http_status=403)
        bid = as_int(bill_id)
        moment = str(moment or now())
        actor_name = str(actor or 'system')
        bill = self._bill_row(bid)
        if bill.get('status') == 'confirmed':
            return {'success': True, 'idempotent': True, 'bill': bill,
                    'issues': [], 'task_ids': []}
        if bill.get('status') not in ('matched', 'difference'):
            raise OmniError(
                'CHANNEL_SETTLEMENT_STATUS_INVALID', '仅已匹配/有差异批次可确认',
                {'bill_id': bid, 'status': bill.get('status')},
                http_status=409)
        with transaction_scope(self.ds):
            self._update(BILL_TABLE, bid, {
                'status': 'confirmed', 'confirmed_at': moment,
                'updated_at': moment, 'updated_by': actor_name,
            })
            write_audit(
                self.ds, BILL_OBJECT, bid, 'channel.settlement_confirmed',
                old={'status': bill.get('status')},
                new={'status': 'confirmed', 'confirmed_at': moment},
                actor=actor_name,
                extra={'bill_id': bid, 'bill_no': bill.get('bill_no'),
                       'difference_count': as_int(
                           bill.get('difference_count')),
                       'remark': str((payload or {}).get('remark') or '')[:200]})
        return {'success': True, 'idempotent': False,
                'bill': self._bill_row(bid), 'issues': [], 'task_ids': []}

    # ------------------------------------------------------------------ 财务只读利润输入
    def profit_inputs(self, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        filters = filters or {}
        clauses = ['1 = 1']
        params: List[Any] = []
        shop_id = as_int(filters.get('shop_id'), 0)
        if shop_id:
            clauses.append('b.shop_id = ?')
            params.append(shop_id)
        status = str(filters.get('status') or '').strip()
        if status:
            clauses.append('b.status = ?')
            params.append(status)
        period_start = str(filters.get('period_start') or '').strip()
        if period_start:
            clauses.append('b.period_end >= ?')
            params.append(period_start[:10])
        period_end = str(filters.get('period_end') or '').strip()
        if period_end:
            clauses.append('b.period_start <= ?')
            params.append(period_end[:10])
        where_sql = ' AND '.join(clauses)

        bills = rows(
            self.ds,
            'SELECT * FROM %s b WHERE %s ORDER BY b.id ASC'
            % (BILL_TABLE, where_sql), params)
        bill_ids = [as_int(x.get('id')) for x in bills]
        lines: List[Dict[str, Any]] = []
        if bill_ids:
            lines = rows(
                self.ds,
                'SELECT l.* FROM %s l JOIN %s b ON b.id = l.bill_id '
                'WHERE %s ORDER BY l.id ASC' % (LINE_TABLE, BILL_TABLE, where_sql),
                params)

        by_status: Dict[str, int] = {}
        for line in lines:
            key = str(line.get('match_status') or 'unmatched')
            by_status[key] = by_status.get(key, 0) + 1
        by_line_type: Dict[str, Dict[str, Any]] = {}
        for line in lines:
            key = str(line.get('line_type') or 'other')
            bucket = by_line_type.setdefault(key, {'count': 0, 'amount': 0.0})
            bucket['count'] += 1
            bucket['amount'] = _round(bucket['amount'] +
                                      as_float(line.get('amount'), 0.0))
        linked_order_ids = sorted({
            as_int(x.get('sales_order_id')) for x in lines
            if as_int(x.get('sales_order_id'))})
        linked_line_count = len([x for x in lines
                                 if as_int(x.get('sales_order_id'))])

        after_clause = '1 = 1'
        after_params: List[Any] = []
        if shop_id:
            after_clause = 'shop_id = ?'
            after_params.append(shop_id)
        after_by_type: Dict[str, Dict[str, Any]] = {}
        after_count = 0
        after_refund = 0.0
        if self._has_table(AFTER_SALE_TABLE):
            after_rows = rows(
                self.ds,
                'SELECT * FROM %s WHERE %s ORDER BY id ASC'
                % (AFTER_SALE_TABLE, after_clause), after_params)
            after_count = len(after_rows)
            for item in after_rows:
                refund = as_float(item.get('actual_refund_amount'), 0.0)
                after_refund += refund
                key = str(item.get('after_sale_type') or 'other')
                bucket = after_by_type.setdefault(
                    key, {'count': 0, 'actual_refund_amount': 0.0})
                bucket['count'] += 1
                bucket['actual_refund_amount'] = _round(
                    bucket['actual_refund_amount'] + refund)

        return {
            'readonly': True,
            'no_gl_posting': True,
            'source_tables': [
                BILL_TABLE, LINE_TABLE, AFTER_SALE_TABLE, 'sales_orders',
                'sales_order_lines',
            ],
            'filters': {
                'shop_id': shop_id or None, 'status': status or None,
                'period_start': period_start or None,
                'period_end': period_end or None,
            },
            'settlement': {
                'bill_count': len(bills),
                'confirmed_count': len([x for x in bills
                                        if x.get('status') == 'confirmed']),
                'total_amount': _round(sum(
                    as_float(x.get('total_amount'), 0.0) for x in bills)),
                'fee_amount': _round(sum(
                    as_float(x.get('fee_amount'), 0.0) for x in bills)),
                'refund_amount': _round(sum(
                    as_float(x.get('refund_amount'), 0.0) for x in bills)),
                'subsidy_amount': _round(sum(
                    as_float(x.get('subsidy_amount'), 0.0) for x in bills)),
                'line_count': len(lines),
                'by_match_status': by_status,
                'by_line_type': by_line_type,
            },
            'fees': {
                key: value for key, value in by_line_type.items()
                if key in FEE_LINE_TYPES
            },
            'order_income': by_line_type.get('order_income', {}),
            'refund_lines': by_line_type.get('refund', {}),
            'association': {
                'linked_line_count': linked_line_count,
                'unlinked_line_count': len(lines) - linked_line_count,
                'linked_sales_order_ids': linked_order_ids,
            },
            'after_sale': {
                'case_count': after_count,
                'actual_refund_amount': _round(after_refund),
                'by_type': after_by_type,
            },
            'formula': '订单收入 - 商品成本(财务域) - 平台佣金 - 推广费 - 退款摊销 - 物流成本(如有)',
        }
