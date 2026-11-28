# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 红字配额/可开票数量与退货红字行

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List

from meta.services.customer_invoice.constants import (
    HEADER_TABLE,
    LINE_TABLE,
    SHIPMENT_LINE_TABLE,
    STATUS_POSTED,
    STATUS_CANCELLED,
    SOURCE_RETURN_SHIPMENT,
    DEFAULT_LINE_TYPE_CODE,
    EPSILON
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _to_decimal,
    _round,
    _blank
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceCreditMixin:
    """红字配额/可开票数量与退货红字行。"""

    def _invoiced_qty_for_order_line(self, order_line_id: Any) -> Decimal:
        rows = self.ds.query(
            'SELECT COALESCE(SUM(l.qty), 0) AS qty FROM %s l '
            'JOIN %s h ON h.id = l.invoice_id '
            'WHERE h.status = ? AND l.original_invoice_line_id IS NULL '
            'AND l.qty > 0 AND COALESCE(l.order_line_id, '
            '(SELECT sl.order_line_id FROM %s sl '
            ' WHERE sl.id = l.shipment_line_id)) = ?'
            % (LINE_TABLE, HEADER_TABLE, SHIPMENT_LINE_TABLE),
            [STATUS_POSTED, order_line_id])
        return _to_decimal(rows[0]['qty'] if rows else 0)

    def _returned_qty_for_order_line(self, order_line_id: Any) -> Decimal:
        rows = self.ds.query(
            'SELECT COALESCE(SUM(ABS(l.qty)), 0) AS qty FROM %s l '
            'JOIN %s h ON h.id = l.invoice_id '
            'WHERE h.status <> ? AND l.source_doc_type = ? '
            'AND l.order_line_id = ?' % (LINE_TABLE, HEADER_TABLE),
            [STATUS_CANCELLED, SOURCE_RETURN_SHIPMENT, order_line_id])
        return _to_decimal(rows[0]['qty'] if rows else 0)

    def _load_creditable_invoice_lines(self, order_line_id: Any
                                       ) -> List[Dict[str, Any]]:
        """原订单行对应的已过账、非红字、正数发票行（FIFO 顺序）。"""
        return self.ds.query(
            'SELECT l.*, h.invoice_date AS invoice_date, '
            'h.invoice_no AS invoice_no, h.posting_date AS posting_date '
            'FROM %s l JOIN %s h ON h.id = l.invoice_id '
            'WHERE h.status = ? AND l.original_invoice_line_id IS NULL '
            'AND l.qty > 0 AND COALESCE(l.order_line_id, '
            '(SELECT sl.order_line_id FROM %s sl '
            ' WHERE sl.id = l.shipment_line_id)) = ? '
            'ORDER BY h.invoice_date, l.id'
            % (LINE_TABLE, HEADER_TABLE, SHIPMENT_LINE_TABLE),
            [STATUS_POSTED, order_line_id])

    def _creditable_candidates(self, original_ids: List[str],
                               payload: Dict[str, Any]) -> Dict[str, Any]:
        explicit_invoice = (payload.get('source_invoice_id')
                            or payload.get('invoice_id'))
        explicit_lines = (payload.get('invoice_line_ids')
                          or payload.get('line_ids'))
        auto_fifo = str(payload.get('auto_allocate') or '').lower() == 'fifo'
        wanted = {str(item) for item in (explicit_lines or [])
                  if not _blank(item)}
        grouped = {}
        for original_id in original_ids:
            rows = self._load_creditable_invoice_lines(original_id)
            if not _blank(explicit_invoice):
                rows = [row for row in rows
                        if str(row['invoice_id']) == str(explicit_invoice)]
            if wanted:
                rows = [row for row in rows if str(row['id']) in wanted]
            grouped[str(original_id)] = rows
        candidates = [row for rows in grouped.values() for row in rows]
        if not candidates:
            raise CustomerInvoiceError(
                '找不到可贷的已过账发票行', field_name='return_line_ids',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        invoices = {str(row['invoice_id']) for row in candidates}
        if (len(invoices) > 1 and _blank(explicit_invoice) and not wanted
                and not auto_fifo):
            raise CustomerInvoiceError(
                '存在多张可贷原票，请指定 source_invoice_id / invoice_line_ids '
                '或 auto_allocate="fifo"',
                field_name='return_line_ids',
                rule='INVOICE_RETURN_ORIGIN_AMBIGUOUS')
        candidates.sort(key=lambda row: (str(row.get('invoice_date') or ''),
                                         int(row['id'])))
        return {'lines': grouped,
                'source_invoice_id': candidates[0]['invoice_id']}

    def _credited_qty_by_line(self, line_ids: List[Any]) -> Dict[str, Decimal]:
        return {key: item['qty']
                for key, item in self._credited_totals_by_line(line_ids).items()}

    def _credited_totals_by_line(self, line_ids: List[Any]
                                 ) -> Dict[str, Dict[str, Decimal]]:
        """已过账贷项按原票行累计的数量 / 净额（只统计 posted）。"""
        ids = [item for item in line_ids if not _blank(item)]
        if not ids:
            return {}
        placeholders = ','.join('?' for _ in ids)
        rows = self.ds.query(
            'SELECT l.original_invoice_line_id AS original_line_id, '
            'COALESCE(SUM(ABS(l.qty)), 0) AS qty, '
            'COALESCE(SUM(ABS(l.net_amount)), 0) AS net FROM %s l '
            'JOIN %s h ON h.id = l.invoice_id '
            'WHERE h.status = ? AND l.original_invoice_line_id IN (%s) '
            'GROUP BY l.original_invoice_line_id'
            % (LINE_TABLE, HEADER_TABLE, placeholders),
            [STATUS_POSTED] + ids)
        return {str(row['original_line_id']):
                {'qty': _to_decimal(row['qty']),
                 'net': _to_decimal(row['net'])}
                for row in rows}

    def _build_return_credit_line(self, return_line: Dict[str, Any],
                                  candidate: Dict[str, Any],
                                  shipment: Dict[str, Any],
                                  original_line_id: Any,
                                  qty: Decimal,
                                  line_no: int) -> Dict[str, Any]:
        unit_price = _to_decimal(candidate.get('unit_price'))
        net_amount = _round(qty * unit_price, 4)
        candidate_net = _to_decimal(candidate.get('net_amount'))
        percent = None
        base_amount = None
        if abs(candidate_net) > EPSILON:
            if not _blank(candidate.get('billing_percent')):
                percent = _round(
                    _to_decimal(candidate['billing_percent'])
                    * abs(net_amount) / abs(candidate_net), 4)
            if not _blank(candidate.get('billing_base_amount')):
                base_amount = _round(
                    _to_decimal(candidate['billing_base_amount'])
                    * abs(net_amount) / abs(candidate_net), 4)
        return {
            'line_no': line_no,
            'line_type_id': (candidate.get('line_type_id')
                             or self._default_type_id(DEFAULT_LINE_TYPE_CODE,
                                                      'line')),
            'source_doc_type': SOURCE_RETURN_SHIPMENT,
            'source_doc_id': shipment['id'],
            'source_line_id': return_line['id'],
            'shipment_line_id': candidate.get('shipment_line_id'),
            'schedule_id': candidate.get('schedule_id'),
            'order_line_id': original_line_id,
            'item_id': candidate.get('item_id'),
            'description': candidate.get('description'),
            'uom_id': candidate.get('uom_id'),
            'qty': -qty,
            'billing_basis': candidate.get('billing_basis') or 'quantity',
            'unit_price': unit_price,
            'net_amount': -net_amount,
            'tax_code_id': candidate.get('tax_code_id'),
            'tax_rate_percent': candidate.get('tax_rate_percent'),
            'project_id': candidate.get('project_id'),
            'project_task_id': candidate.get('project_task_id'),
            'billing_percent': percent,
            'billing_base_amount': base_amount,
            'price_source': candidate.get('price_source'),
            'order_unit_price': candidate.get('order_unit_price'),
            'original_invoice_line_id': candidate['id'],
        }

    def _invoiced_qty_for_order_line(self, so_line_id: Any) -> Decimal:
        rows = self.ds.query(
            'SELECT COALESCE(SUM(l.qty), 0) AS qty '
            'FROM customer_invoice_lines l '
            'JOIN customer_invoices h ON h.id = l.invoice_id '
            'WHERE l.order_line_id = ? '
            "AND h.status IN ('draft', 'submitted', 'posted')", [so_line_id])
        return _to_decimal(rows[0].get('qty')) if rows else Decimal('0')
