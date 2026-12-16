# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 开票前置守卫断言

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List

from meta.core.billing_readiness import (
    check,
    evaluate,
    first,
    positive_check,
    quantity_check,
    state_check,
)
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_invoice.constants import (
    ALLOCATION_TABLE,
    SHIPMENT_BILLABLE_STATUSES,
    SCHEDULE_SERVICE_KIND,
    PERCENT_TAIL_TOLERANCE,
    EPSILON
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _to_decimal,
    _round,
    _blank
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceGuardMixin:
    """开票前置守卫断言。"""

    def _assert_header_totals(self, header: Dict[str, Any],
                              lines: List[Dict[str, Any]]) -> Dict[str, Decimal]:
        net = sum((_to_decimal(line.get('net_amount')) for line in lines),
                  Decimal('0'))
        tax = sum((_to_decimal(line.get('tax_amount')) for line in lines),
                  Decimal('0'))
        gross = sum((_to_decimal(line.get('gross_amount')) for line in lines),
                    Decimal('0'))
        for field, total in (('net_amount', net), ('tax_amount', tax),
                             ('gross_amount', gross)):
            stored = _to_decimal(header.get(field))
            if abs(stored - total) > EPSILON:
                raise CustomerInvoiceError(
                    '发票头 %s=%s 与行合计 %s 不一致' % (field, stored, total),
                    field_name=field, rule='INVOICE_AMOUNT_MISMATCH')
        return {'net_amount': _round(net), 'tax_amount': _round(tax),
                'gross_amount': _round(gross)}

    def _assert_lines_available(self, lines: List[Dict[str, Any]]) -> None:
        needs = {}
        plan_needs: Dict[str, Decimal] = {}
        for line in lines:
            qty = _to_decimal(line.get('qty'))
            reason = first(evaluate([positive_check(
                'INVOICE_QTY_EXCEEDED', '开票数量必须大于 0', qty)]))
            if reason:
                raise CustomerInvoiceError(reason['message'],
                                           field_name=reason['field'],
                                           rule=reason['code'])
            if not _blank(line.get('schedule_id')):
                key = str(line['schedule_id'])
                plan_needs[key] = (plan_needs.get(key, Decimal('0'))
                                   + abs(_to_decimal(line.get('net_amount'))))
                continue
            if not _blank(line.get('shipment_line_id')):
                key = ('shipment', str(line['shipment_line_id']))
                needs[key] = needs.get(key, Decimal('0')) + qty
            elif not _blank(line.get('order_line_id')):
                key = ('order', str(line['order_line_id']))
                needs[key] = needs.get(key, Decimal('0')) + qty

        for schedule_id, net in plan_needs.items():
            loaded = self._load_source_schedule(schedule_id)
            is_service = ((loaded or {}).get('schedule_kind')
                          == SCHEDULE_SERVICE_KIND)
            if is_service:
                schedule = self._require_service_schedule(schedule_id)
            else:
                schedule = self._require_billing_schedule(schedule_id)
            order_line = self._require_order_line(schedule.get('line_id'))
            self._assert_relevance(order_line, expected='plan')
            self._require_billable_order(schedule.get('order_id'))
            if is_service:
                period_amount = self._service_schedule_amount(schedule, order_line)
                tolerance = EPSILON
                exceeded_rule = 'INVOICE_SERVICE_EXCEEDED'
            else:
                period_amount = self._schedule_period_amount(schedule, order_line)
                tolerance = PERCENT_TAIL_TOLERANCE
                exceeded_rule = 'INVOICE_PLAN_EXCEEDED'
            remaining = _round(
                period_amount - _to_decimal(schedule.get('billed_amount')), 4)
            reason = first(evaluate([quantity_check(
                exceeded_rule,
                '开票计划期次 %s 可开票金额不足（申请 %s，可用 %s）'
                % (schedule_id, net, remaining),
                net, remaining, tolerance=tolerance, field='schedule_id')]))
            if reason:
                raise CustomerInvoiceError(reason['message'],
                                           field_name=reason['field'],
                                           rule=reason['code'])

        for (source, source_id), qty in needs.items():
            if source == 'shipment':
                shipment_line = self._require_shipment_line(source_id)
                self._assert_shipment_billable(shipment_line.get('delivery_id'))
                available = self._available_shipment_qty(shipment_line)
            else:
                order_line = self._require_order_line(source_id)
                self._assert_relevance(order_line)
                available = self._available_order_qty(order_line)
            reason = first(evaluate([quantity_check(
                'INVOICE_QTY_EXCEEDED',
                '%s %s 可开票量不足（申请 %s，可用 %s）'
                % ('发货行' if source == 'shipment' else '订单行',
                   source_id, qty, available),
                qty, available, tolerance=EPSILON, field='qty')]))
            if reason:
                raise CustomerInvoiceError(reason['message'],
                                           field_name=reason['field'],
                                           rule=reason['code'])

    def _assert_shipment_billable(self, shipment_id: Any) -> None:
        shipment = self._require_shipment(shipment_id)
        reason = first(evaluate([state_check(
            'INVOICE_SHIPMENT_STATE_INVALID',
            '发货单状态 %s 不允许开票' % shipment.get('status'),
            shipment.get('status'), SHIPMENT_BILLABLE_STATUSES,
            field='shipment_line_id')]))
        if reason:
            raise CustomerInvoiceError(reason['message'],
                                       field_name=reason['field'],
                                       rule=reason['code'])

    def _assert_relevance(self, order_line: Dict[str, Any],
                          expected: str = 'delivery') -> None:
        """R-INV-18：行级开票路径必须与本次开票路径一致。"""
        relevance = order_line.get('billing_relevance') or 'delivery'
        reason = first(evaluate([
            check('INVOICE_SOURCE_MISMATCH',
                  not (relevance == 'plan' and expected != 'plan'),
                  '订单行按开票计划开票，不能按发货/订单量开票',
                  'order_line_id'),
            check('INVOICE_RELEVANCE_NOT_PLAN',
                  not (expected == 'plan' and relevance != 'plan'),
                  '订单行不是开票计划行（relevance=%s），不能按期次开票'
                  % relevance,
                  'schedule_id'),
            check('INVOICE_SOURCE_MISMATCH',
                  relevance in ('delivery', 'plan'),
                  '订单行开票来源为 none，不能开票',
                  'order_line_id'),
        ]))
        if reason:
            raise CustomerInvoiceError(reason['message'],
                                       field_name=reason['field'],
                                       rule=reason['code'])

    def _assert_no_active_allocation(self, invoice_id: Any) -> None:
        if not self._table_exists(ALLOCATION_TABLE):
            return
        clause, extra = tenant_condition(ALLOCATION_TABLE, self.ds)
        sql = (
            'SELECT COALESCE(SUM(amount), 0) AS total FROM %s '
            "WHERE invoice_id = ? AND status = 'active'" % ALLOCATION_TABLE)
        params = [invoice_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        rows = self.ds.query(sql, params)
        total = _to_decimal(rows[0].get('total')) if rows else Decimal('0')
        if total > 0:
            raise CustomerInvoiceError(
                '发票存在有效核销，须先取消核销再红冲',
                field_name='reversal_of_invoice_id',
                rule='INVOICE_ALLOCATION_EXISTS')
