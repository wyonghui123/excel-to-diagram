# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 行快照构造（发货行/订单行/手工行/行类型规则）

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict

from meta.services.customer_invoice.constants import (
    TYPE_TABLE,
    SOURCE_SHIPMENT,
    SOURCE_ORDER,
    SOURCE_MANUAL,
    SOURCE_SERVICE,
    BILLING_BASES,
    DEFAULT_LINE_TYPE_CODE,
    LINE_CATEGORY_MATERIAL,
    LINE_CATEGORY_SERVICE,
    LINE_CATEGORY_DISCOUNT,
    EPSILON
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _to_decimal,
    _blank
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceLineBuildMixin:
    """行快照构造（发货行/订单行/手工行/行类型规则）。"""

    def _build_line_from_shipment_line(self, shipment_line: Dict[str, Any],
                                       qty: Any,
                                       extra_billed: Decimal = Decimal('0')) -> Dict[str, Any]:
        schedule = self._load_source_schedule(shipment_line.get('schedule_id'))
        order_line_id = (shipment_line.get('order_line_id')
                         or (schedule or {}).get('line_id'))
        if _blank(order_line_id):
            raise CustomerInvoiceError(
                '发货行未关联销售订单行', field_name='shipment_line_id',
                rule='INVOICE_SOURCE_MISMATCH')
        order_line = self._require_order_line(order_line_id)
        self._assert_relevance(order_line)

        if _blank(qty):
            qty = self._available_shipment_qty(shipment_line) + extra_billed
        qty_decimal = _to_decimal(qty)
        available = self._available_shipment_qty(shipment_line) + extra_billed
        if qty_decimal <= 0:
            raise CustomerInvoiceError('开票数量必须大于 0', field_name='qty',
                                       rule='INVOICE_QTY_EXCEEDED')
        if qty_decimal > available + EPSILON:
            raise CustomerInvoiceError(
                '开票数量 %s 超过发货行可开票量 %s' % (qty_decimal, available),
                field_name='qty', rule='INVOICE_QTY_EXCEEDED')

        unit_price = self._pick(order_line, 'unit_price', default=0)
        # 金额基数取订单行净额快照（含抬头分摊），按本次发货数量比例拆分
        basis = self._order_line_basis(order_line, qty_decimal)
        line = {
            'line_no': None,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE, 'line'),
            'source_doc_type': SOURCE_SHIPMENT,
            'source_doc_id': shipment_line.get('delivery_id'),
            'source_line_id': shipment_line.get('id'),
            'shipment_line_id': shipment_line.get('id'),
            'schedule_id': None,
            'order_line_id': order_line.get('id'),
            'item_id': order_line.get('item_id') or shipment_line.get('item_id'),
            'description': (order_line.get('description')
                            or '物料#%s' % order_line.get('item_id')
                            or '销售发票行'),
            'uom_id': order_line.get('uom_id') or shipment_line.get('uom_id'),
            'qty': qty_decimal,
            'billing_basis': 'quantity',
            'unit_price': _to_decimal(unit_price, 'unit_price'),
            'net_amount': basis['net_amount'],
            'header_discount_amount': basis['header_discount_amount'],
            'header_surcharge_amount': basis['header_surcharge_amount'],
            'tax_code_id': order_line.get('tax_code_id'),
            'tax_rate_percent': _to_decimal(
                order_line.get('tax_rate_percent'), 'tax_rate_percent'),
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': order_line.get('project_id'),
            'project_task_id': order_line.get('project_task_id'),
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': 'order',
            'order_unit_price': _to_decimal(unit_price, 'unit_price'),
            'price_change_reason': None,
            'price_change_approved_by': None,
            'original_invoice_line_id': None,
        }
        return line

    def _build_line_from_order_line(self, order_line: Dict[str, Any],
                                    qty: Any) -> Dict[str, Any]:
        unit_price = self._pick(order_line, 'unit_price', default=0)
        # 金额基数取订单行净额快照（含抬头分摊），部分开票按数量比例拆分
        basis = self._order_line_basis(order_line, qty)
        return {
            'line_no': None,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE, 'line'),
            'source_doc_type': SOURCE_ORDER,
            'source_doc_id': order_line.get('order_id'),
            'source_line_id': order_line.get('id'),
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': order_line.get('id'),
            'item_id': order_line.get('item_id'),
            'description': (order_line.get('description')
                            or '物料#%s' % order_line.get('item_id')
                            or '销售发票行'),
            'uom_id': order_line.get('uom_id'),
            'qty': _to_decimal(qty),
            'billing_basis': 'quantity',
            'unit_price': _to_decimal(unit_price, 'unit_price'),
            'net_amount': basis['net_amount'],
            'header_discount_amount': basis['header_discount_amount'],
            'header_surcharge_amount': basis['header_surcharge_amount'],
            'tax_code_id': order_line.get('tax_code_id'),
            'tax_rate_percent': _to_decimal(
                order_line.get('tax_rate_percent'), 'tax_rate_percent'),
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': order_line.get('project_id'),
            'project_task_id': order_line.get('project_task_id'),
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': 'order',
            'order_unit_price': _to_decimal(unit_price, 'unit_price'),
            'price_change_reason': None,
            'price_change_approved_by': None,
            'original_invoice_line_id': None,
        }

    def _build_manual_line(self, row: Dict[str, Any]) -> Dict[str, Any]:
        description = row.get('description')
        if _blank(description):
            raise CustomerInvoiceError('手工行必须填写描述',
                                       field_name='description',
                                       rule='INVOICE_SOURCE_INVALID')
        if _blank(row.get('uom_id')):
            raise CustomerInvoiceError('手工行必须填写计量单位',
                                       field_name='uom_id',
                                       rule='INVOICE_SOURCE_INVALID')
        if _blank(row.get('tax_code_id')):
            raise CustomerInvoiceError('手工行必须填写税码',
                                       field_name='tax_code_id',
                                       rule='INVOICE_SOURCE_INVALID')
        if _blank(row.get('tax_rate_percent')):
            raise CustomerInvoiceError('手工行必须填写税率',
                                       field_name='tax_rate_percent',
                                       rule='INVOICE_SOURCE_INVALID')

        billing_basis = row.get('billing_basis') or 'amount'
        if billing_basis == 'percent':
            raise CustomerInvoiceError(
                '按比例开票（Wave B）尚未开放', field_name='billing_basis',
                rule='INVOICE_RELEVANCE_NOT_SUPPORTED')
        if billing_basis not in BILLING_BASES:
            raise CustomerInvoiceError('不支持的开票依据 %s' % billing_basis,
                                       field_name='billing_basis',
                                       rule='INVOICE_SOURCE_INVALID')

        qty = row.get('qty')
        unit_price = row.get('unit_price')
        if billing_basis == 'amount':
            qty = _to_decimal(qty) if not _blank(qty) else Decimal('1')
            if _blank(unit_price):
                net = _to_decimal(row.get('net_amount'))
                unit_price = net / qty if qty else Decimal('0')
        else:
            qty = _to_decimal(qty)
            unit_price = _to_decimal(unit_price)
        if qty <= 0:
            raise CustomerInvoiceError('开票数量必须大于 0', field_name='qty',
                                       rule='INVOICE_QTY_EXCEEDED')

        # 服务工单开票（P2-c）沿用本入口，但保留来源身份以便反查 / 防重复开票
        source_doc_type = row.get('source_doc_type') or SOURCE_MANUAL
        keep_source = source_doc_type != SOURCE_MANUAL
        return {
            'line_no': row.get('line_no'),
            'line_type_id': (row.get('line_type_id')
                             or self._default_type_id(DEFAULT_LINE_TYPE_CODE,
                                                      'line')),
            'source_doc_type': source_doc_type,
            'source_doc_id': row.get('source_doc_id') if keep_source else None,
            'source_line_id': (row.get('source_line_id') if keep_source
                               else None),
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': None,
            'item_id': row.get('item_id'),
            'description': description,
            'uom_id': row.get('uom_id'),
            'qty': qty,
            'billing_basis': billing_basis,
            'unit_price': unit_price,
            'net_amount': Decimal('0'),
            'tax_code_id': row.get('tax_code_id'),
            'tax_rate_percent': _to_decimal(row.get('tax_rate_percent'),
                                            'tax_rate_percent'),
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': row.get('project_id'),
            'project_task_id': row.get('project_task_id'),
            'billing_percent': row.get('billing_percent'),
            'billing_base_amount': row.get('billing_base_amount'),
            'price_source': 'manual',
            'order_unit_price': None,
            'price_change_reason': row.get('price_change_reason'),
            'price_change_approved_by': row.get('price_change_approved_by'),
            'original_invoice_line_id': None,
        }

    def _resolve_line_type(self, line_type_id: Any) -> tuple:
        """解析行类型归属；返回 (type_id, line_category)。"""
        if _blank(line_type_id):
            return (self._default_type_id(DEFAULT_LINE_TYPE_CODE, 'line'),
                    LINE_CATEGORY_MATERIAL)
        from meta.core.tenant_sql_guard import apply_tenant_scope
        type_sql, type_params = apply_tenant_scope(
            'SELECT id, line_category FROM %s '
            "WHERE id = ? AND scope_bo = 'customer_invoice' AND level = 'line'"
            % TYPE_TABLE, [line_type_id], TYPE_TABLE, data_source=self.ds)
        rows = self.ds.query(type_sql, type_params)
        if not rows:
            raise CustomerInvoiceError(
                '行类型不属于销售发票行', field_name='line_type_id',
                rule='INVOICE_LINE_TYPE_INVALID')
        return (int(rows[0]['id']),
                rows[0].get('line_category') or LINE_CATEGORY_MATERIAL)

    def _apply_line_type_rules(self, line: Dict[str, Any],
                               net: Decimal) -> Dict[str, Any]:
        """B4 行类型行为：服务行可空 item；物料行必须有物料；仅折扣行可负金额。"""
        type_id, category = self._resolve_line_type(line.get('line_type_id'))
        line['line_type_id'] = type_id

        # 红字行金额为负是预期（原行已校验），仅跳过金额方向校验
        if not _blank(line.get('original_invoice_line_id')):
            return line

        if category == LINE_CATEGORY_DISCOUNT:
            if net >= 0:
                raise CustomerInvoiceError(
                    '折扣行金额必须为负', field_name='net_amount',
                    rule='INVOICE_LINE_AMOUNT_INVALID')
            return line

        if net < 0:
            raise CustomerInvoiceError(
                '非折扣行金额不能为负', field_name='net_amount',
                rule='INVOICE_LINE_AMOUNT_INVALID')
        source = line.get('source_doc_type')
        # 手工行 / 服务工单汇总费用行（人工、备件、运费转收）不带物料
        if category != LINE_CATEGORY_SERVICE \
                and source not in (SOURCE_MANUAL, SOURCE_SERVICE) \
                and _blank(line.get('item_id')):
            raise CustomerInvoiceError(
                '物料行必须关联物料', field_name='item_id',
                rule='INVOICE_LINE_ITEM_REQUIRED')
        return line
