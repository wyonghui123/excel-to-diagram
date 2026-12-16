# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 发货消耗/客户寄售消耗来源建单

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List

from meta.core.data_access import atomic as _atomic
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_invoice.constants import (
    SOURCE_CONSIGNMENT_CONSUMPTION,
    SOURCE_TRANSFER_ORDER_LINE,
    CONSIGNMENT_TABLE,
    CONSIGNMENT_LINE_TABLE,
    CONSIGNMENT_BILLABLE_STATUSES,
    DEFAULT_INVOICE_TYPE_CODE,
    DEFAULT_LINE_TYPE_CODE,
    CONSIGNMENT_DOC_FLOW_RULE_ID,
    EPSILON,
    DOC_FLOW_EDGE_TABLE,
    LINEAGE_TARGET_BO
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _to_decimal,
    _round,
    _blank,
    _date_text,
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class ConsumptionSourceMixin:
    """发货消耗/客户寄售消耗来源建单。"""

    def create_from_consumption(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """客户寄售消耗（已确认）→ 销售发票草稿（按行部分开票，批次 B）。

        消耗单只存数量 / 单价快照，不含币种；币种 / 汇率 / 付款条件由请求提供。
        消耗行与发票行的血缘边在过账时由 `_write_doc_flow_edges` 写入。
        """
        payload = dict(payload or {})
        consumption_id = (payload.get('consumption_id')
                          or payload.get('source_doc_id'))
        consumption = self._require_consumption(consumption_id)
        if consumption.get('status') not in CONSIGNMENT_BILLABLE_STATUSES:
            raise CustomerInvoiceError(
                '仅已确认的客户寄售消耗单可开票（当前状态：%s）'
                % consumption.get('status'), field_name='consumption_id',
                rule='INVOICE_SOURCE_NOT_BILLABLE')

        lines = self._load_consumption_lines(consumption['id'])
        by_id = {int(line['id']): line for line in lines}
        requested = payload.get('lines')
        if requested is None:
            requested = []
            for line in lines:
                available = self._available_consumption_qty(line)
                if available > 0:
                    requested.append({'consumption_line_id': line['id'],
                                      'qty': available})

        normalized = []
        for item in requested:
            item = dict(item or {})
            if str(item.get('source_doc_type') or '') == SOURCE_TRANSFER_ORDER_LINE:
                raise CustomerInvoiceError(
                    '调拨行不能作为销售发票行来源，请先确认客户寄售消耗',
                    field_name='source_doc_type',
                    rule='INVOICE_SOURCE_NOT_BILLABLE')
            line_id = (item.get('consumption_line_id')
                       or item.get('source_line_id'))
            line = by_id.get(int(line_id or 0))
            if line is None:
                raise CustomerInvoiceError(
                    '消耗行不存在或不属于该消耗单',
                    field_name='consumption_line_id',
                    rule='INVOICE_SOURCE_MISMATCH')
            qty = item.get('qty')
            if _blank(qty):
                qty = self._available_consumption_qty(line)
            tax_code_id = item.get('tax_code_id')
            if _blank(tax_code_id):
                tax_code_id = payload.get('tax_code_id')
            normalized.append(
                self._build_line_from_consumption_line(
                    line, qty, tax_code_id=tax_code_id))

        if not normalized:
            raise CustomerInvoiceError(
                '没有可开票的客户寄售消耗行', field_name='lines',
                rule='INVOICE_SOURCE_INVALID')

        header_payload = dict(payload)
        for key in ('lines', 'consumption_id', 'source_doc_id'):
            header_payload.pop(key, None)
        customer_id = consumption.get('customer_account_id')
        header_payload.update({
            'customer_account_id': customer_id,
            'bill_to_account_id': customer_id,
            'payer_account_id': customer_id,
            'org_id': consumption.get('org_id'),
        })
        if _blank(header_payload.get('invoice_date')):
            header_payload['invoice_date'] = _date_text(
                consumption.get('consumption_date'))
        header_payload['document_type_id'] = (
            payload.get('document_type_id')
            or self._default_type_id(DEFAULT_INVOICE_TYPE_CODE, 'header'))
        header = self.prepare_header(header_payload)

        with _atomic(self.ds):
            invoice_id = self._insert_header(header)
            line_ids = self._insert_lines(invoice_id, normalized)
            totals = self._recalc_impl(invoice_id)
        logger.info('[customer_invoice] create_from_consumption id=%s no=%s '
                    'consumption=%s lines=%s', invoice_id, header['invoice_no'],
                    consumption['id'], len(line_ids))
        return {'id': invoice_id, 'invoice_no': header['invoice_no'],
                'status': header['status'],
                'consumption_id': consumption['id'],
                'line_ids': line_ids, 'amounts': totals}

    def _require_consumption(self, consumption_id: Any) -> Dict[str, Any]:
        if _blank(consumption_id):
            raise CustomerInvoiceError('客户寄售消耗单 ID 不能为空',
                                       field_name='consumption_id',
                                       rule='INVOICE_SOURCE_INVALID')
        try:
            clause, extra = tenant_condition(CONSIGNMENT_TABLE, self.ds)
            sql = 'SELECT * FROM %s WHERE id = ?' % CONSIGNMENT_TABLE
            params = [int(consumption_id)]
            if clause:
                sql += ' AND ' + clause
                params += extra
            rows = self.ds.query(sql, params)
        except Exception as exc:  # noqa: BLE001 - 表未建（批次 C 迁移前）
            raise CustomerInvoiceError(
                '客户寄售消耗表不可用：%s' % exc,
                field_name='consumption_id',
                rule='INVOICE_SOURCE_INVALID') from exc
        if not rows:
            raise CustomerInvoiceError(
                '客户寄售消耗单 %s 不存在' % consumption_id,
                field_name='consumption_id', rule='INVOICE_SOURCE_INVALID')
        return rows[0]

    def _load_consumption_lines(self,
                                consumption_id: Any) -> List[Dict[str, Any]]:
        try:
            clause, extra = tenant_condition(CONSIGNMENT_LINE_TABLE, self.ds)
            sql = ('SELECT * FROM %s WHERE consumption_id = ?'
                   % CONSIGNMENT_LINE_TABLE)
            params = [int(consumption_id)]
            if clause:
                sql += ' AND ' + clause
                params += extra
            sql += ' ORDER BY line_no'
            return self.ds.query(sql, params)
        except Exception as exc:  # noqa: BLE001 - 表未建
            raise CustomerInvoiceError(
                '客户寄售消耗行表不可用：%s' % exc, field_name='consumption_id',
                rule='INVOICE_SOURCE_INVALID') from exc

    def _available_consumption_qty(self, line: Dict[str, Any]) -> float:
        """消耗行剩余可开票量 = 行数量 - 已存在的发票边数量。"""
        total = float(_to_decimal(line.get('qty')))
        consumed = self._consumed_consumption_qty(line.get('id'))
        return max(0.0, total - consumed)

    def _consumed_consumption_qty(self, line_id: Any) -> float:
        if _blank(line_id) or not self._table_exists(DOC_FLOW_EDGE_TABLE):
            return 0.0
        try:
            clause, extra = tenant_condition(DOC_FLOW_EDGE_TABLE, self.ds)
            sql = (
                'SELECT COALESCE(SUM(quantity), 0) AS qty FROM %s '
                'WHERE rule_id = ? AND source_bo = ? AND source_id = ? '
                "AND target_bo = ? AND status = 'active'"
                % DOC_FLOW_EDGE_TABLE)
            params = [CONSIGNMENT_DOC_FLOW_RULE_ID,
                      'customer_consignment_consumption_line', str(line_id),
                      LINEAGE_TARGET_BO]
            if clause:
                sql += ' AND ' + clause
                params += extra
            rows = self.ds.query(sql, params)
        except Exception as exc:  # noqa: BLE001 - 边表结构不完整
            logger.debug('[customer_invoice] 消耗行已开票量查询跳过: %s', exc)
            return 0.0
        return float((rows[0] or {}).get('qty') or 0) if rows else 0.0

    def _build_line_from_consumption_line(
            self, line: Dict[str, Any], qty: Any,
            tax_code_id: Any = None) -> Dict[str, Any]:
        """消耗行 → 发票行：价格取 confirm 时的行快照，不重新取价。"""
        qty_decimal = _to_decimal(qty)
        available = self._available_consumption_qty(line)
        if qty_decimal <= 0:
            raise CustomerInvoiceError('开票数量必须大于 0', field_name='qty',
                                       rule='INVOICE_QTY_EXCEEDED')
        if qty_decimal > _to_decimal(available) + EPSILON:
            raise CustomerInvoiceError(
                '开票数量 %s 超过消耗行可开票量 %s' % (qty_decimal, available),
                field_name='qty', rule='INVOICE_QTY_EXCEEDED')
        unit_price = _to_decimal(line.get('unit_price'))
        if unit_price <= 0:
            raise CustomerInvoiceError(
                '消耗行未确认价格，请先确认消耗', field_name='unit_price',
                rule='INVOICE_PRICE_MISSING')
        amount = _round(qty_decimal * unit_price)
        return {
            'line_no': None,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE, 'line'),
            'source_doc_type': SOURCE_CONSIGNMENT_CONSUMPTION,
            'source_doc_id': line.get('consumption_id'),
            'source_line_id': line.get('id'),
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': None,
            'item_id': line.get('item_id'),
            'description': (line.get('remark')
                            or '客户寄售消耗行#%s' % line.get('line_no')),
            'uom_id': line.get('uom_id'),
            'qty': qty_decimal,
            'billing_basis': 'quantity',
            'unit_price': unit_price,
            'net_amount': amount,
            'header_discount_amount': Decimal('0'),
            'header_surcharge_amount': Decimal('0'),
            'tax_code_id': _to_decimal(
                tax_code_id if tax_code_id is not None
                else line.get('tax_code_id')),
            'tax_rate_percent': Decimal('0'),
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': None,
            'project_task_id': None,
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': line.get('price_source') or 'consignment',
            'order_unit_price': None,
            'price_change_reason': None,
            'price_change_approved_by': None,
            'original_invoice_line_id': None,
        }
