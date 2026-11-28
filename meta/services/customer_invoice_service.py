# -*- coding: utf-8 -*-
"""销售发票服务 —— S8 Wave A：发货开票 + 手工开票 + 过账 + 红冲。

依据:
  docs/specs/s8-customer-invoice-wave-a/spec.md §5
  docs/specs/spec-sales-order-billing-object-model-2026-11-07.md §4-§11 / §30 / §31

口径:
  · 行来源：shipment（发货行）/ sales_order（订单行）/ manual / billing_schedule
    （开票计划期次）/ service_confirmation（已兑现服务期次）；手工新增行仍按
    行来源策略（customer_invoice.yaml `line_source_policy`）校验。
  · 订单行 billing_relevance 必须是 delivery（发货/订单量路径）或 plan
    （期次路径）；不匹配返回 INVOICE_SOURCE_MISMATCH /
    INVOICE_RELEVANCE_NOT_PLAN。
  · 金额由服务层计算并落快照：净额 / 税额 / 价税合计统一按**币种精度**
    （currencies.decimal_places）在落库边界舍入一次；税方向取
    tax_codes.rounding（缺省 half-up），中间金额保留全精度（禁固定 4 位）。
  · 过账是唯一副作用入口：生成期次（尾差归最后一期，Σ=gross）、
    条件回写 billed_qty/billed_amount、写 doc_flow 边、派生 billing_status。
  · 红冲生成红字发票（负数量/负金额、无期次），回滚 billed、取消原期次。
  · 事务边界由调用方控制（与 shipment_service 同构）；服务自带 _atomic 包裹，
    嵌套调用时数据源 transaction() 透传。

覆写 `_load_*` / `_write_*` 即可注入测试数据。
"""


import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.rounding import (
    is_valid_rounding_mode,
    normalize_decimals,
    round_amount,
)
from meta.core.state_action import apply_state
from meta.services.internal_trade_policy import (
    ar_quantity_basis,
    resolve_title_transfer_point_from_param,
)
from meta.services.customer_invoice.constants import (
    HEADER_TABLE,
    LINE_TABLE,
    SCHEDULE_TABLE,
    SHIPMENT_TABLE,
    SHIPMENT_LINE_TABLE,
    ORDER_TABLE,
    ORDER_LINE_TABLE,
    ORDER_SCHEDULE_TABLE,
    PAYMENT_TERM_TABLE,
    PAYMENT_TERM_LINE_TABLE,
    TYPE_TABLE,
    ALLOCATION_TABLE,
    SCOPE_BO,
    STATUS_DRAFT,
    STATUS_SUBMITTED,
    STATUS_POSTED,
    STATUS_CANCELLED,
    STATUS_REVERSED,
    STATUSES,
    DOCUMENT_CATEGORY_INVOICE,
    DOCUMENT_CATEGORY_CREDIT_MEMO,
    DOCUMENT_CATEGORY_DEBIT_MEMO,
    DOCUMENT_CATEGORY_CANCELLATION,
    DOCUMENT_CATEGORIES,
    SOURCE_SHIPMENT,
    SOURCE_ORDER,
    SOURCE_MANUAL,
    SOURCE_PLAN,
    SOURCE_SERVICE,
    SOURCE_RETURN_SHIPMENT,
    SOURCE_CONSIGNMENT_CONSUMPTION,
    SOURCE_TRANSFER_ORDER_LINE,
    SOURCE_TYPES,
    SHIPMENT_BILLABLE_STATUSES,
    CONSIGNMENT_TABLE,
    CONSIGNMENT_LINE_TABLE,
    CONSIGNMENT_BILLABLE_STATUSES,
    BILLING_BASES,
    BILLING_BASIS_PERCENT,
    RED_INVOICE_TYPE_CODE,
    DEFAULT_INVOICE_TYPE_CODE,
    DEFAULT_LINE_TYPE_CODE,
    LINE_CATEGORY_MATERIAL,
    LINE_CATEGORY_SERVICE,
    LINE_CATEGORY_DISCOUNT,
    DOC_FLOW_RULE_ID,
    PLAN_DOC_FLOW_RULE_ID,
    SERVICE_DOC_FLOW_RULE_ID,
    CONSIGNMENT_DOC_FLOW_RULE_ID,
    SCHEDULE_BILLING_KIND,
    SCHEDULE_BILLABLE_STATUSES,
    SCHEDULE_SERVICE_KIND,
    SERVICE_CONFIRMABLE_STATUSES,
    ORDER_BILLABLE_STATUSES,
    PERCENT_TAIL_TOLERANCE,
    PLAN_LINE_LOCKED_FIELDS,
    CREDIT_DOC_FLOW_RULE_ID,
    CREDIT_LINE_LOCKED_FIELDS,
    RETURN_DOC_FLOW_RULE_ID,
    EPSILON,
    DEFAULT_DECIMALS,
    TRANSIT_AMOUNT_PLACES,
    EDITABLE_STATUSES,
    LINE_EDITABLE_STATUSES,
    HEADER_FIELDS,
    LINE_SOURCE_SHIPMENT,
    LINE_SOURCE_INVOICE,
    LINE_SOURCE_RETURN,
    LINE_SOURCE_ORDER,
    LINE_SOURCE_ORDER_READONLY,
    LINE_SOURCE_PLAN,
    LINE_SOURCE_MANUAL,
    LINE_SOURCE_SERVICE,
    LINE_SOURCE_CONSIGNMENT,
    DOC_FLOW_EDGE_TABLE,
    LINEAGE_TARGET_BO
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _now,
    _today,
    _to_decimal,
    _round,
    _round_float,
    _blank,
    _date_text,
    _line_source_kind,
    _check_line_source_policy,
    expected_lineage_edges,
    lineage_violations,
    _atomic
)

# 门面对外契约：历史上的 `from meta.services.customer_invoice_service import X`
# 必须继续可用（常量 / 错误类型 / 模块级 helper 由叶子模块再导出）。
__all__ = [
    'HEADER_TABLE',
    'LINE_TABLE',
    'SCHEDULE_TABLE',
    'SHIPMENT_TABLE',
    'SHIPMENT_LINE_TABLE',
    'ORDER_TABLE',
    'ORDER_LINE_TABLE',
    'ORDER_SCHEDULE_TABLE',
    'PAYMENT_TERM_TABLE',
    'PAYMENT_TERM_LINE_TABLE',
    'TYPE_TABLE',
    'ALLOCATION_TABLE',
    'SCOPE_BO',
    'STATUS_DRAFT',
    'STATUS_SUBMITTED',
    'STATUS_POSTED',
    'STATUS_CANCELLED',
    'STATUS_REVERSED',
    'STATUSES',
    'DOCUMENT_CATEGORY_INVOICE',
    'DOCUMENT_CATEGORY_CREDIT_MEMO',
    'DOCUMENT_CATEGORY_DEBIT_MEMO',
    'DOCUMENT_CATEGORY_CANCELLATION',
    'DOCUMENT_CATEGORIES',
    'SOURCE_SHIPMENT',
    'SOURCE_ORDER',
    'SOURCE_MANUAL',
    'SOURCE_PLAN',
    'SOURCE_SERVICE',
    'SOURCE_RETURN_SHIPMENT',
    'SOURCE_CONSIGNMENT_CONSUMPTION',
    'SOURCE_TRANSFER_ORDER_LINE',
    'SOURCE_TYPES',
    'SHIPMENT_BILLABLE_STATUSES',
    'CONSIGNMENT_TABLE',
    'CONSIGNMENT_LINE_TABLE',
    'CONSIGNMENT_BILLABLE_STATUSES',
    'BILLING_BASES',
    'BILLING_BASIS_PERCENT',
    'RED_INVOICE_TYPE_CODE',
    'DEFAULT_INVOICE_TYPE_CODE',
    'DEFAULT_LINE_TYPE_CODE',
    'LINE_CATEGORY_MATERIAL',
    'LINE_CATEGORY_SERVICE',
    'LINE_CATEGORY_DISCOUNT',
    'DOC_FLOW_RULE_ID',
    'PLAN_DOC_FLOW_RULE_ID',
    'SERVICE_DOC_FLOW_RULE_ID',
    'CONSIGNMENT_DOC_FLOW_RULE_ID',
    'SCHEDULE_BILLING_KIND',
    'SCHEDULE_BILLABLE_STATUSES',
    'SCHEDULE_SERVICE_KIND',
    'SERVICE_CONFIRMABLE_STATUSES',
    'ORDER_BILLABLE_STATUSES',
    'PERCENT_TAIL_TOLERANCE',
    'PLAN_LINE_LOCKED_FIELDS',
    'CREDIT_DOC_FLOW_RULE_ID',
    'CREDIT_LINE_LOCKED_FIELDS',
    'RETURN_DOC_FLOW_RULE_ID',
    'EPSILON',
    'DEFAULT_DECIMALS',
    'TRANSIT_AMOUNT_PLACES',
    'EDITABLE_STATUSES',
    'LINE_EDITABLE_STATUSES',
    'HEADER_FIELDS',
    'LINE_SOURCE_SHIPMENT',
    'LINE_SOURCE_INVOICE',
    'LINE_SOURCE_RETURN',
    'LINE_SOURCE_ORDER',
    'LINE_SOURCE_ORDER_READONLY',
    'LINE_SOURCE_PLAN',
    'LINE_SOURCE_MANUAL',
    'LINE_SOURCE_SERVICE',
    'LINE_SOURCE_CONSIGNMENT',
    'DOC_FLOW_EDGE_TABLE',
    'LINEAGE_TARGET_BO',
    'CustomerInvoiceError',
    '_now',
    '_today',
    '_to_decimal',
    '_round',
    '_round_float',
    '_blank',
    '_date_text',
    '_line_source_kind',
    '_check_line_source_policy',
    'expected_lineage_edges',
    'lineage_violations',
    '_atomic',
    'CustomerInvoiceService',
]

logger = logging.getLogger(__name__)

from meta.services.customer_invoice.consumption_mixin import ConsumptionSourceMixin
from meta.services.customer_invoice.creation_mixin import InvoiceCreationMixin
from meta.services.customer_invoice.schedule_mixin import ScheduleSourceMixin
from meta.services.customer_invoice.input_mixin import InvoiceInputMixin
from meta.services.customer_invoice.guard_mixin import InvoiceGuardMixin
from meta.services.customer_invoice.lifecycle_mixin import InvoiceLifecycleMixin
from meta.services.customer_invoice.billing_mixin import InvoiceBillingMixin

class CustomerInvoiceService(ConsumptionSourceMixin, InvoiceCreationMixin, ScheduleSourceMixin, InvoiceInputMixin, InvoiceGuardMixin, InvoiceLifecycleMixin, InvoiceBillingMixin):
    """销售发票创建、过账、期次生成与红冲。"""

    def __init__(self, data_source, platform_data_source=None):
        self.ds = data_source
        # 平台库（doc_flow_rule）数据源；单库部署时与 self.ds 相同
        self.platform_ds = platform_data_source
        #: 单据类型身份元数据缓存：document_type_id → meta（实例级，避免逐行查询）
        self._document_meta_cache: Dict[str, Dict[str, Any]] = {}

    # ================================================================ 建单


    # ================================================================ 校验


    # ================================================================ 行构造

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

        return {
            'line_no': row.get('line_no'),
            'line_type_id': (row.get('line_type_id')
                             or self._default_type_id(DEFAULT_LINE_TYPE_CODE,
                                                      'line')),
            'source_doc_type': SOURCE_MANUAL,
            'source_doc_id': None,
            'source_line_id': None,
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
        rows = self.ds.query(
            'SELECT id, line_category FROM %s '
            "WHERE id = ? AND scope_bo = 'customer_invoice' AND level = 'line'"
            % TYPE_TABLE, [line_type_id])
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
        if category != LINE_CATEGORY_SERVICE and source != SOURCE_MANUAL \
                and _blank(line.get('item_id')):
            raise CustomerInvoiceError(
                '物料行必须关联物料', field_name='item_id',
                rule='INVOICE_LINE_ITEM_REQUIRED')
        return line

    def _currency_decimals(self, currency_id: Any) -> int:
        """读币种精度（唯一真源 currencies.decimal_places），异常回退 2 位。"""
        if _blank(currency_id):
            return DEFAULT_DECIMALS
        try:
            rows = self.ds.query(
                'SELECT decimal_places FROM currencies WHERE id = ?',
                [currency_id])
        except Exception as exc:  # 表缺失/连接异常不得阻断开票
            logger.warning('[customer_invoice] 读取币种精度失败 currency=%s: %s',
                           currency_id, exc)
            return DEFAULT_DECIMALS
        if not rows:
            return DEFAULT_DECIMALS
        return normalize_decimals(rows[0].get('decimal_places'))

    def _tax_rounding_mode(self, tax_code_id: Any) -> str:
        """税码舍入方向（唯一真源 tax_codes.rounding → 字典 rounding_mode）。

        与订单金额服务同口径（spec D-06）：缺失 / 非法配置回落 'round'
        （half-up），不阻断开票。同一服务实例内按 tax_code 缓存，避免逐行查库。
        """
        if _blank(tax_code_id):
            return 'round'
        cache = self.__dict__.setdefault('_tax_rounding_cache', {})
        key = str(tax_code_id)
        if key in cache:
            return cache[key]
        mode = 'round'
        try:
            rows = self.ds.query(
                'SELECT rounding FROM tax_codes WHERE id = ?', [tax_code_id])
        except Exception as exc:  # 表缺失/连接异常不得阻断开票
            logger.warning('[customer_invoice] 读取税码舍入方向失败 tax_code=%s: %s',
                           tax_code_id, exc)
            rows = []
        if rows:
            raw = rows[0].get('rounding')
            if is_valid_rounding_mode(raw):
                mode = str(raw).strip().lower()
        cache[key] = mode
        return mode

    @staticmethod
    def _source_net(line: Dict[str, Any]) -> Optional[Decimal]:
        """来源净额快照：订单 / 价目表取价行以已落净额为准。

        判定口径 = price_source ∈ {order, pricing} + 净额快照非零 + 非按金额开票。
        改价行（price_source=manual）与手工行必须由 qty × unit_price 重建，
        否则覆盖后的单价会被来源净额快照掩盖。
        """
        if str(line.get('price_source') or '') not in ('order', 'pricing'):
            return None
        if str(line.get('billing_basis') or '') == 'amount':
            return None
        snapshot = _to_decimal(line.get('net_amount'))
        if abs(snapshot) <= EPSILON:
            return None
        return snapshot

    @staticmethod
    def _rebuild_net(line: Dict[str, Any]) -> Decimal:
        """按行算术重建净额（qty × unit_price + 抬头分摊），用于舍入差对账。"""
        qty = _to_decimal(line.get('qty'))
        unit_price = _to_decimal(line.get('unit_price'))
        return (qty * unit_price
                + _to_decimal(line.get('header_discount_amount'))
                + _to_decimal(line.get('header_surcharge_amount')))

    def _finalize_line(self, line: Dict[str, Any], validate: bool = True,
                       decimals: Optional[int] = None) -> Dict[str, Any]:
        """行金额定稿：来源净额优先，统一按币种精度舍入。

        来源净额优先的原因：订单行 net_amount 已含抬头折扣/附加费分摊，
        用 qty × unit_price 重建会把分摊额与部分开票比例抹平（P0 金额错误）。
        """
        decimals = normalize_decimals(
            DEFAULT_DECIMALS if decimals is None else decimals)
        qty = _to_decimal(line.get('qty'))
        unit_price = _to_decimal(line.get('unit_price'))
        rate = _to_decimal(line.get('tax_rate_percent'))
        net = self._source_net(line)
        if net is None:
            net = self._rebuild_net(line)
        net = round_amount(net, decimals)
        if validate:
            line = self._apply_line_type_rules(line, net)
        tax = round_amount(
            net * rate / Decimal('100'), decimals,
            self._tax_rounding_mode(line.get('tax_code_id')))
        line['qty'] = qty
        line['unit_price'] = unit_price
        line['net_amount'] = net
        line['tax_amount'] = tax
        line['gross_amount'] = round_amount(net + tax, decimals)
        base_price = line.get('order_unit_price')
        if base_price is None:
            line['price_diff_amount'] = Decimal('0')
        else:
            line['price_diff_amount'] = round_amount(
                (unit_price - _to_decimal(base_price)) * qty, decimals)
        return line

    def _order_line_basis(self, order_line: Dict[str, Any],
                          qty: Any) -> Dict[str, Decimal]:
        """订单行 → 本次开票行的净额基数（按数量比例拆抬头分摊）。

        全额开票直接取订单行快照；部分开票按 `本次数量 / 订单数量` 比例拆分，
        保证多张发票的分摊额合计不重复也不遗漏。
        """
        qty_decimal = _to_decimal(qty)
        order_qty = _to_decimal(order_line.get('qty'))
        ratio = Decimal('1')
        if order_qty > EPSILON and qty_decimal < order_qty - EPSILON:
            ratio = qty_decimal / order_qty
        # 过渡精度 10 位，落库前由 _finalize_line 按币种精度归一
        return {
            'net_amount': _round(
                _to_decimal(order_line.get('net_amount')) * ratio,
                TRANSIT_AMOUNT_PLACES),
            'header_discount_amount': _round(
                _to_decimal(order_line.get('header_discount_amount')) * ratio,
                TRANSIT_AMOUNT_PLACES),
            'header_surcharge_amount': _round(
                _to_decimal(order_line.get('header_surcharge_amount')) * ratio,
                TRANSIT_AMOUNT_PLACES),
        }

    def _normalize_credit_requests(self,
                                   payload: Dict[str, Any],
                                   lines: List[Dict[str, Any]]
                                   ) -> List[tuple]:
        """归一贷项行请求：`lines` / `line_ids` / 缺省全量 → (行, qty, amount)。"""
        by_id = {int(line['id']): line for line in lines}
        raw = payload.get('lines')
        if raw:
            requests = list(raw)
        elif payload.get('line_ids'):
            requests = [{'invoice_line_id': item}
                        for item in payload['line_ids']]
        else:
            requests = [{'invoice_line_id': line['id']} for line in lines]
        if not requests:
            raise CustomerInvoiceError(
                '贷项至少需要一行', field_name='lines',
                rule='INVOICE_SOURCE_INVALID')

        normalized = []
        for item in requests:
            item = dict(item or {})
            line_id = item.get('invoice_line_id')
            if _blank(line_id):
                line_id = item.get('line_id')
            line = by_id.get(int(line_id or 0))
            if line is None:
                raise CustomerInvoiceError(
                    '贷项行不属于原发票', field_name='invoice_line_id',
                    rule='INVOICE_SOURCE_MISMATCH')
            qty = item.get('qty')
            amount = item.get('amount')
            if not _blank(qty) and not _blank(amount):
                raise CustomerInvoiceError(
                    '贷项行数量与金额只能二选一', field_name='qty',
                    rule='INVOICE_CREDIT_AMOUNT_INVALID')
            normalized.append((
                line,
                None if _blank(qty) else _to_decimal(qty, 'qty'),
                None if _blank(amount) else _to_decimal(amount, 'amount')))
        return normalized

    def _assert_credit_quota(self, line: Dict[str, Any], qty: Any,
                             amount: Any,
                             credited: Dict[str, Dict[str, Decimal]]
                             ) -> tuple:
        """行级累计可贷额度校验（R-INV-20）；返回最终 (qty, amount)。"""
        used = credited.get(str(line['id'])) or {}
        remaining_qty = _round(
            abs(_to_decimal(line.get('qty')))
            - _to_decimal(used.get('qty', Decimal('0'))), 4)
        remaining_amount = _round(
            abs(_to_decimal(line.get('net_amount')))
            - _to_decimal(used.get('net', Decimal('0'))), 4)

        if qty is None and amount is None:
            if remaining_qty > EPSILON:
                return remaining_qty, None
            if remaining_amount > EPSILON:
                return None, remaining_amount
            raise CustomerInvoiceError(
                '原发票行可贷额度已用尽（数量 %s / 金额 %s）'
                % (remaining_qty, remaining_amount),
                field_name='invoice_line_id',
                rule='INVOICE_CREDIT_EXCEEDED')

        if qty is not None:
            if qty <= 0:
                raise CustomerInvoiceError(
                    '贷项数量必须大于 0', field_name='qty',
                    rule='INVOICE_CREDIT_AMOUNT_INVALID')
            if qty > remaining_qty + EPSILON:
                raise CustomerInvoiceError(
                    '贷项数量超过原行可贷额度（剩余 %s / 本次 %s）'
                    % (remaining_qty, qty), field_name='qty',
                    rule='INVOICE_CREDIT_EXCEEDED')
            return qty, None

        if amount <= 0:
            raise CustomerInvoiceError(
                '贷项金额必须大于 0', field_name='amount',
                rule='INVOICE_CREDIT_AMOUNT_INVALID')
        if amount > remaining_amount + EPSILON:
            raise CustomerInvoiceError(
                '贷项金额超过原行可贷额度（剩余 %s / 本次 %s）'
                % (remaining_amount, amount), field_name='amount',
                rule='INVOICE_CREDIT_EXCEEDED')
        return None, amount

    def _negate_line(self, line: Dict[str, Any], line_no: int,
                     *, qty: Any = None, amount: Any = None,
                     direction: int = -1) -> Dict[str, Any]:
        """原发票行 → 逆向行；符号由单据 direction 决定（<0 为负数）。

        支持按数量 / 金额部分冲销（R-INV-24）。
        """
        sign = -1 if int(direction or 1) < 0 else 1
        orig_qty = _to_decimal(line.get('qty'))
        orig_net = _to_decimal(line.get('net_amount'))
        orig_tax = _to_decimal(line.get('tax_amount'))
        orig_diff = _to_decimal(line.get('price_diff_amount'))
        unit_price = _to_decimal(line.get('unit_price'))
        percent = line.get('billing_percent')
        base_amount = line.get('billing_base_amount')
        full = qty is None and amount is None

        if full:
            credit_qty = abs(orig_qty)
            credit_net = abs(orig_net)
            credit_tax = abs(orig_tax)
            credit_diff = abs(orig_diff)
            credit_gross = abs(_to_decimal(line.get('gross_amount')))
        else:
            if qty is not None:
                credit_qty = _round(qty, 4)
                credit_net = _round(
                    credit_qty * abs(unit_price), TRANSIT_AMOUNT_PLACES)
                if abs(orig_net) > EPSILON and abs(orig_qty) > EPSILON:
                    # 原行净额已含抬头折扣/附加费分摊，按数量比例冲销更贴近来源事实
                    credit_net = _round(
                        abs(orig_net) * credit_qty / abs(orig_qty),
                        TRANSIT_AMOUNT_PLACES)
            else:
                credit_net = _round(amount, TRANSIT_AMOUNT_PLACES)
                ratio = (credit_net / abs(orig_net)
                         if abs(orig_net) > EPSILON else Decimal('0'))
                credit_qty = (_round(abs(orig_qty) * ratio, 4)
                              if abs(orig_qty) > EPSILON else Decimal('0'))
            ratio = (credit_net / abs(orig_net)
                     if abs(orig_net) > EPSILON else Decimal('0'))
            # R-INV-24：税额按原行 tax/net 比例换算（过渡精度，落库前按币种精度归一）
            credit_tax = _round(abs(orig_tax) * ratio, TRANSIT_AMOUNT_PLACES)
            credit_diff = _round(abs(orig_diff) * ratio, TRANSIT_AMOUNT_PLACES)
            credit_gross = _round(credit_net + credit_tax, TRANSIT_AMOUNT_PLACES)
            # 单价保持原行基准价（净额快照已按比例拆分），
            # 使 qty × unit_price + 分摊 = 贷项净额 的恒等式继续成立
            if not _blank(percent) and abs(orig_net) > EPSILON:
                percent = _round(abs(_to_decimal(percent)) * ratio, 4)
            if not _blank(base_amount) and abs(orig_net) > EPSILON:
                base_amount = _round(abs(_to_decimal(base_amount)) * ratio, 4)

        # 抬头分摊按冲销比例同步冲回（全额 = 1），保证红字行净额构成可追溯
        alloc_ratio = Decimal('1') if full else ratio
        line_discount = _round(
            _to_decimal(line.get('header_discount_amount')) * alloc_ratio,
            TRANSIT_AMOUNT_PLACES)
        line_surcharge = _round(
            _to_decimal(line.get('header_surcharge_amount')) * alloc_ratio,
            TRANSIT_AMOUNT_PLACES)

        row = {
            'line_no': line_no,
            'line_type_id': line.get('line_type_id'),
            'source_doc_type': line.get('source_doc_type'),
            'source_doc_id': line.get('source_doc_id'),
            'source_line_id': line.get('source_line_id'),
            'shipment_line_id': line.get('shipment_line_id'),
            'schedule_id': line.get('schedule_id'),
            'order_line_id': line.get('order_line_id'),
            'item_id': line.get('item_id'),
            'description': line.get('description'),
            'uom_id': line.get('uom_id'),
            'qty': sign * credit_qty,
            'billing_basis': line.get('billing_basis') or 'quantity',
            'unit_price': unit_price,
            'net_amount': sign * credit_net,
            'tax_code_id': line.get('tax_code_id'),
            'tax_rate_percent': _to_decimal(line.get('tax_rate_percent')),
            'tax_amount': sign * credit_tax,
            'gross_amount': sign * credit_gross,
            'project_id': line.get('project_id'),
            'project_task_id': line.get('project_task_id'),
            'billing_percent': percent,
            'billing_base_amount': base_amount,
            'price_source': line.get('price_source') or 'order',
            'order_unit_price': line.get('order_unit_price'),
            'price_change_reason': line.get('price_change_reason'),
            'price_change_approved_by': line.get('price_change_approved_by'),
            'price_diff_amount': sign * credit_diff,
            'header_discount_amount': sign * line_discount,
            'header_surcharge_amount': sign * line_surcharge,
            'calc_result_id': line.get('calc_result_id'),
            'source_rate_record_id': line.get('source_rate_record_id'),
            'price_trace': line.get('price_trace'),
            'price_override_reason_code': line.get('price_override_reason_code'),
            'original_invoice_line_id': line.get('id'),
        }
        return row

    def _build_on_account_line(self, item: Dict[str, Any],
                               line_no: int) -> Dict[str, Any]:
        """on-account 贷项行：行键全空、负数净额（R-INV-21）。"""
        item = dict(item or {})
        for key in ('original_invoice_line_id', 'shipment_line_id',
                    'schedule_id', 'order_line_id', 'source_line_id',
                    'source_doc_id'):
            if not _blank(item.get(key)):
                raise CustomerInvoiceError(
                    'on-account 贷项行不得引用来源单据（%s）' % key,
                    field_name=key, rule='INVOICE_ON_ACCOUNT_LINE_INVALID')

        qty = _to_decimal(item.get('qty') or 1, 'qty')
        uom_id = item.get('uom_id')
        if _blank(uom_id):
            raise CustomerInvoiceError(
                'on-account 贷项行必须填写计量单位', field_name='uom_id',
                rule='INVOICE_ON_ACCOUNT_LINE_INVALID')
        tax_code_id = item.get('tax_code_id')
        if _blank(tax_code_id):
            raise CustomerInvoiceError(
                'on-account 贷项行必须填写税码', field_name='tax_code_id',
                rule='INVOICE_ON_ACCOUNT_LINE_INVALID')
        unit_price = item.get('unit_price')
        if _blank(unit_price):
            net = _to_decimal(item.get('net_amount'), 'net_amount')
            unit_price = net / qty if qty else Decimal('0')
        unit_price = _to_decimal(unit_price, 'unit_price')
        # 中间金额保留过渡精度，落库边界由 _finalize_line 按币种精度舍入
        net = _round(qty * unit_price, TRANSIT_AMOUNT_PLACES)
        if net >= -EPSILON:
            raise CustomerInvoiceError(
                'on-account 贷项行金额必须为负', field_name='net_amount',
                rule='INVOICE_ON_ACCOUNT_LINE_INVALID')

        rate = _to_decimal(item.get('tax_rate_percent') or 0,
                           'tax_rate_percent')
        tax = _round(net * rate / Decimal('100'), TRANSIT_AMOUNT_PLACES)
        type_id, _ = self._resolve_line_type(item.get('line_type_id'))
        return {
            'line_no': line_no,
            'line_type_id': type_id,
            'source_doc_type': SOURCE_MANUAL,
            'source_doc_id': None,
            'source_line_id': None,
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': None,
            'item_id': item.get('item_id'),
            'description': (item.get('description') or 'On-account 贷项'),
            'uom_id': uom_id,
            'qty': qty,
            'billing_basis': 'amount',
            'unit_price': unit_price,
            'net_amount': net,
            'tax_code_id': item.get('tax_code_id'),
            'tax_rate_percent': rate,
            'tax_amount': tax,
            'gross_amount': _round(net + tax, TRANSIT_AMOUNT_PLACES),
            'project_id': item.get('project_id'),
            'project_task_id': None,
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': 'manual',
            'order_unit_price': None,
            'price_change_reason': item.get('price_change_reason'),
            'price_change_approved_by': None,
            'price_diff_amount': Decimal('0'),
            'original_invoice_line_id': None,
        }

    def _build_debit_line(self, item: Dict[str, Any], line_no: int,
                          header: Dict[str, Any]) -> Dict[str, Any]:
        """借项行：正数金额 + 可选订单行只读引用（不校验/不消耗开票额度）。"""
        item = dict(item or {})
        if _blank(item.get('description')):
            raise CustomerInvoiceError(
                '借项行必须填写描述', field_name='description',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')
        if _blank(item.get('uom_id')):
            raise CustomerInvoiceError(
                '借项行必须填写计量单位', field_name='uom_id',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')
        if _blank(item.get('tax_code_id')):
            raise CustomerInvoiceError(
                '借项行必须填写税码', field_name='tax_code_id',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')

        order_line_id = None
        if not _blank(item.get('order_line_id')):
            order_line = self._load_order_line(item['order_line_id'])
            order = (self._load_order(order_line.get('order_id'))
                     if order_line else None)
            if (order is None
                    or str(order.get('customer_account_id'))
                    != str(header.get('customer_account_id'))
                    or str(order.get('currency_id'))
                    != str(header.get('currency_id'))):
                raise CustomerInvoiceError(
                    '借项引用的订单行不存在或与客户 / 币种不一致',
                    field_name='order_line_id',
                    rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')
            order_line_id = order_line['id']

        qty = _to_decimal(item.get('qty') if not _blank(item.get('qty')) else 1)
        if qty <= 0:
            raise CustomerInvoiceError('借项行数量必须大于 0', field_name='qty',
                                       rule='INVOICE_QTY_EXCEEDED')
        unit_price = item.get('unit_price')
        if _blank(unit_price):
            unit_price = _to_decimal(item.get('net_amount')) / qty
        # 入参兼容 `tax_rate`（0.13 小数口径）与 `tax_rate_percent`（13）
        rate = item.get('tax_rate_percent')
        if _blank(rate):
            rate = _to_decimal(item.get('tax_rate') or 0)
            if rate <= 1:
                rate = rate * Decimal('100')
        else:
            rate = _to_decimal(rate)

        line = {
            'line_no': line_no,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE,
                                                  'line'),
            'source_doc_type': SOURCE_MANUAL,
            'source_doc_id': None,
            'source_line_id': None,
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': order_line_id,
            'item_id': item.get('item_id'),
            'description': item.get('description'),
            'uom_id': item.get('uom_id'),
            'qty': qty,
            'billing_basis': 'amount',
            'unit_price': _to_decimal(unit_price),
            'net_amount': Decimal('0'),
            'tax_code_id': item.get('tax_code_id'),
            'tax_rate_percent': rate,
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': item.get('project_id') or header.get('project_id'),
            'project_task_id': None,
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': 'manual',
            'order_unit_price': None,
            'price_change_reason': item.get('price_change_reason'),
            'price_change_approved_by': None,
            'price_diff_amount': Decimal('0'),
            'original_invoice_line_id': None,
        }
        line = self._finalize_line(
            line, validate=True,
            decimals=self._currency_decimals(header.get('currency_id')))
        if _to_decimal(line['net_amount']) <= 0:
            raise CustomerInvoiceError(
                '借项行金额必须为正', field_name='net_amount',
                rule='INVOICE_LINE_AMOUNT_INVALID')
        return line

    # ================================================================ 持久化

    def _insert_header(self, row: Dict[str, Any]) -> int:
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            HEADER_TABLE, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = self.ds.execute(sql, [self._db_value(row[c]) for c in columns])
        invoice_id = int(getattr(cursor, 'lastrowid', 0) or 0)
        row['id'] = invoice_id
        return invoice_id

    def _line_source_policy(self) -> Dict[str, List[str]]:
        """[FR-8] 读取 YAML `line_source_policy`（元数据单一事实源）。"""
        from meta.core.yaml_loader import (
            get_meta_object,
            get_yaml_schema_dir,
            register_from_directory,
        )

        meta = get_meta_object('customer_invoice')
        if meta is None:
            try:
                register_from_directory(get_yaml_schema_dir())
            except Exception:  # pragma: no cover - 元数据损坏属部署故障
                logger.exception('加载 customer_invoice 元数据失败，行来源策略未启用')
            meta = get_meta_object('customer_invoice')
        return (dict(getattr(meta, 'line_source_policy', None) or {})
                if meta else {})

    def _assert_line_source_policy(self, invoice_id: int,
                                   lines: List[Dict[str, Any]]) -> None:
        """按头表角色快照校验行来源组合（与 YAML 声明一致）。"""
        rows = self.ds.query(
            'SELECT document_category, direction FROM %s WHERE id = ?'
            % HEADER_TABLE, [invoice_id])
        if not rows:
            return
        _check_line_source_policy(
            rows[0].get('document_category'), rows[0].get('direction'),
            lines, self._line_source_policy())

    def _insert_lines(self, invoice_id: int,
                      lines: List[Dict[str, Any]]) -> List[int]:
        self._assert_line_source_policy(invoice_id, lines)
        now = _now()
        line_ids = []
        for index, line in enumerate(lines, start=1):
            row = dict(line)
            row['invoice_id'] = invoice_id
            row['line_no'] = row.get('line_no') or index
            row.setdefault('created_at', now)
            row.setdefault('updated_at', now)
            columns = list(row.keys())
            sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
                LINE_TABLE, ', '.join(columns), ', '.join('?' * len(columns)))
            cursor = self.ds.execute(
                sql, [self._db_value(row[c]) for c in columns])
            line['id'] = int(getattr(cursor, 'lastrowid', 0) or 0)
            line['invoice_id'] = invoice_id
            line_ids.append(line['id'])
        return line_ids

    def _insert_schedule(self, row: Dict[str, Any]) -> int:
        row = dict(row)
        row.pop('id', None)
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            SCHEDULE_TABLE, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = self.ds.execute(sql, [self._db_value(row[c]) for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _recalc_impl(self, invoice_id: Any) -> Dict[str, float]:
        header = self._require_header(invoice_id)
        decimals = self._currency_decimals(header.get('currency_id'))
        lines = self._load_invoice_lines(invoice_id)
        net = tax = gross = Decimal('0')
        rounding_diff = Decimal('0')
        discount = surcharge = Decimal('0')
        for line in lines:
            # 重算仅做算术归一；行类型/负数校验在写入时已执行
            # （on-account 贷项行天然为负且无来源键）
            finalized = self._finalize_line(line, validate=False,
                                            decimals=decimals)
            net += finalized['net_amount']
            tax += finalized['tax_amount']
            gross += finalized['gross_amount']
            # 抬头分摊汇总（spec FR-002 规则 2：头 = Σ 行，唯一聚合入口）
            discount += _to_decimal(finalized.get('header_discount_amount'))
            surcharge += _to_decimal(finalized.get('header_surcharge_amount'))
            # 抬头舍入差 = Σ(算术重建净额 - 净额快照)，为分摊/比例拆分留痕
            rounding_diff += (self._rebuild_net(line)
                              - finalized['net_amount'])
            self.ds.execute(
                'UPDATE %s SET net_amount = ?, tax_amount = ?, gross_amount = ?, '
                'updated_at = ? WHERE id = ?' % LINE_TABLE,
                [float(finalized['net_amount']), float(finalized['tax_amount']),
                 float(finalized['gross_amount']), _now(), line['id']])
        net = round_amount(net, decimals)
        tax = round_amount(tax, decimals)
        gross = round_amount(gross, decimals)
        rounding_diff = round_amount(rounding_diff, decimals)
        discount = round_amount(discount, decimals)
        surcharge = round_amount(surcharge, decimals)
        self.ds.execute(
            'UPDATE %s SET net_amount = ?, tax_amount = ?, gross_amount = ?, '
            'rounding_diff = ?, header_discount_amount = ?, '
            'header_surcharge_amount = ?, updated_at = ? WHERE id = ?'
            % HEADER_TABLE,
            [float(net), float(tax), float(gross), float(rounding_diff),
             float(discount), float(surcharge), _now(), invoice_id])
        return {'net_amount': float(net), 'tax_amount': float(tax),
                'gross_amount': float(gross)}

    def _apply_status(self, header: Dict[str, Any], action: str, *,
                      extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P4-0] 提交 / 过账 / 取消统一走 apply_state（读状态 → guard → CAS）。

        红字发票创建时由 draft 直接置 posted，不在声明状态机内，
        仍由 `_write_status` 写入（见 create_red_invoice）。
        """
        apply_state(
            self.ds, 'customer_invoice', HEADER_TABLE, action, header['id'],
            extra_fields=extra_sets,
            error_factory=lambda error: CustomerInvoiceError(
                '发票状态已被并发修改，请刷新后重试', field_name='status',
                rule='INVOICE_STATE_INVALID'))

    def _write_status(self, invoice_id: Any, status: str) -> None:
        self.ds.execute(
            'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
            % HEADER_TABLE, [status, _now(), invoice_id])

    @staticmethod
    def _db_value(value: Any) -> Any:
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, date) and not isinstance(value, datetime):
            return value.strftime('%Y-%m-%d')
        return value

    # ================================================================ 读取

    def _require_header(self, invoice_id: Any) -> Dict[str, Any]:
        if _blank(invoice_id):
            raise CustomerInvoiceError('发票 ID 不能为空', field_name='id',
                                       rule='INVOICE_STATE_INVALID')
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % HEADER_TABLE, [invoice_id])
        if not rows:
            raise CustomerInvoiceError('销售发票不存在', field_name='id',
                                       rule='INVOICE_STATE_INVALID')
        return rows[0]

    def _load_invoice_lines(self, invoice_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE invoice_id = ? ORDER BY line_no, id'
            % LINE_TABLE, [invoice_id])

    def _load_shipment_lines(self, shipment_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE delivery_id = ? ORDER BY id'
            % SHIPMENT_LINE_TABLE, [shipment_id])

    def _require_shipment(self, shipment_id: Any) -> Dict[str, Any]:
        if _blank(shipment_id):
            raise CustomerInvoiceError('发货单 ID 不能为空', field_name='shipment_id',
                                       rule='INVOICE_SHIPMENT_STATE_INVALID')
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % SHIPMENT_TABLE, [shipment_id])
        if not rows:
            raise CustomerInvoiceError('发货单不存在', field_name='shipment_id',
                                       rule='INVOICE_SHIPMENT_STATE_INVALID')
        return rows[0]

    def _require_shipment_line(self, line_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % SHIPMENT_LINE_TABLE, [line_id])
        if not rows:
            raise CustomerInvoiceError('发货行不存在', field_name='shipment_line_id',
                                       rule='INVOICE_SOURCE_MISMATCH')
        return rows[0]

    # ------------------------------------------------ 退货贷项（Wave C C3）

    def _shipment_document_category(self, shipment: Dict[str, Any]) -> str:
        """发货单业务类别：优先直读列，否则 document_type_id → 类型定义。"""
        category = shipment.get('document_category')
        if _blank(category) and not _blank(shipment.get('document_type_id')):
            rows = self.ds.query(
                'SELECT document_category FROM type_definitions WHERE id = ?',
                [shipment['document_type_id']])
            category = (rows[0].get('document_category') if rows else '') or ''
        return str(category or '').strip().lower()

    def _require_return_shipment(self, shipment_id: Any) -> Dict[str, Any]:
        shipment = self._require_shipment(shipment_id)
        if self._shipment_document_category(shipment) != 'return':
            raise CustomerInvoiceError(
                '发货单不是退货发货单，不能生成退货贷项',
                field_name='return_shipment_id',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        if shipment.get('status') not in SHIPMENT_BILLABLE_STATUSES:
            raise CustomerInvoiceError(
                '退货发货单状态 %s 不可生成贷项' % shipment.get('status'),
                field_name='return_shipment_id',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        return shipment

    def _load_return_lines(self, shipment: Dict[str, Any],
                           line_ids: Any = None) -> List[Dict[str, Any]]:
        rows = self._load_shipment_lines(shipment['id'])
        wanted = {str(item) for item in (line_ids or []) if not _blank(item)}
        if wanted:
            selected = [row for row in rows if str(row.get('id')) in wanted]
            if len(selected) != len(wanted):
                raise CustomerInvoiceError(
                    '退货行不属于该发货单', field_name='return_line_ids',
                    rule='INVOICE_SOURCE_MISMATCH')
            rows = selected
        if not rows:
            raise CustomerInvoiceError(
                '退货发货单没有可贷行', field_name='return_line_ids',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        return rows

    def _assert_return_lines_not_credited(self,
                                          return_lines: List[Dict[str, Any]]) -> None:
        ids = [row['id'] for row in return_lines]
        if not ids:
            return
        placeholders = ','.join('?' for _ in ids)
        rows = self.ds.query(
            'SELECT DISTINCT l.source_line_id FROM %s l '
            'JOIN %s h ON h.id = l.invoice_id '
            'WHERE h.status <> ? AND l.source_doc_type = ? '
            'AND l.source_line_id IN (%s)' % (LINE_TABLE, HEADER_TABLE,
                                              placeholders),
            [STATUS_CANCELLED, SOURCE_RETURN_SHIPMENT] + ids)
        if rows:
            raise CustomerInvoiceError(
                '退货行已生成贷项，不能重复提交', field_name='return_line_ids',
                rule='INVOICE_CREDIT_EXCEEDED')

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

    def _require_order(self, order_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_TABLE, [order_id])
        if not rows:
            raise CustomerInvoiceError('销售订单不存在', field_name='order_id',
                                       rule='INVOICE_SOURCE_MISMATCH')
        return rows[0]

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_TABLE, [order_id])
        return rows[0] if rows else None

    def _require_order_line(self, line_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_LINE_TABLE, [line_id])
        if not rows:
            raise CustomerInvoiceError('订单行不存在', field_name='order_line_id',
                                       rule='INVOICE_SOURCE_MISMATCH')
        return rows[0]

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_LINE_TABLE, [line_id])
        return rows[0] if rows else None

    def _load_source_schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(schedule_id):
            return None
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_SCHEDULE_TABLE, [schedule_id])
        return rows[0] if rows else None

    # ------------------------------------------------------ Wave B 计划期次

    def _require_billing_schedule(self, schedule_id: Any) -> Dict[str, Any]:
        schedule = self._load_source_schedule(schedule_id)
        if not schedule:
            raise CustomerInvoiceError(
                '开票计划期次不存在（id=%s）' % schedule_id,
                field_name='schedule_id', rule='INVOICE_SOURCE_INVALID')
        if schedule.get('schedule_kind') != SCHEDULE_BILLING_KIND:
            raise CustomerInvoiceError(
                '计划行不是开票计划（kind=%s）' % schedule.get('schedule_kind'),
                field_name='schedule_id', rule='INVOICE_PLAN_STATE_INVALID')
        if schedule.get('status') not in SCHEDULE_BILLABLE_STATUSES:
            raise CustomerInvoiceError(
                '开票计划期次状态 %s 不允许开票' % schedule.get('status'),
                field_name='schedule_id', rule='INVOICE_PLAN_STATE_INVALID')
        return schedule

    def _require_billable_order(self, order_id: Any) -> Dict[str, Any]:
        order = self._require_order(order_id)
        if order.get('status') not in ORDER_BILLABLE_STATUSES:
            raise CustomerInvoiceError(
                '销售订单状态 %s 不允许按计划开票' % order.get('status'),
                field_name='schedule_id', rule='INVOICE_ORDER_STATE_INVALID')
        return order


    def _load_payment_term(self, term_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % PAYMENT_TERM_TABLE, [term_id])
        return rows[0] if rows else None

    def _load_payment_term_lines(self, term_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE payment_term_id = ? ORDER BY seq'
            % PAYMENT_TERM_LINE_TABLE, [term_id])

    def _find_red_invoice(self, invoice_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, invoice_no, status FROM %s '
            'WHERE reversal_of_invoice_id = ? AND direction < 0 AND status != ?'
            % HEADER_TABLE, [invoice_id, STATUS_CANCELLED])
        return rows[0] if rows else None

    def _default_type_id(self, code: str, level: str) -> int:
        rows = self.ds.query(
            'SELECT id FROM %s WHERE scope_bo = ? AND level = ? AND code = ?'
            % TYPE_TABLE, ['customer_invoice', level, code])
        if not rows:
            raise CustomerInvoiceError(
                '缺少单据类型 %s（请先执行 v236 迁移）' % code,
                field_name='document_type_id', rule='INVOICE_TYPE_MISSING')
        return int(rows[0]['id'])

    def _default_type_by_role(self, role: str,
                              level: str = 'header') -> int:
        """按平台角色取默认类型（is_default=1），缺失 fail-closed。"""
        rows = self.ds.query(
            'SELECT id FROM %s WHERE scope_bo = ? AND level = ? '
            'AND document_role = ? AND is_default = 1 AND status = ? '
            'ORDER BY id LIMIT 1' % TYPE_TABLE,
            ['customer_invoice', level, role, 'active'])
        if not rows:
            raise CustomerInvoiceError(
                '缺少角色 %s 的默认单据类型' % role,
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')
        return int(rows[0]['id'])

    def _resolve_document_meta(self, document_type_id: Any) -> Dict[str, Any]:
        """由单据类型解析身份元数据：角色 / 方向 / 红冲类型 / 是否默认。

        fail-closed：类型不存在、非 active、document_role 缺失或非法、
        direction 非 ±1 时一律报 INVOICE_TYPE_UNKNOWN，不做任何兜底猜测。
        """
        key = str(document_type_id)
        cached = self._document_meta_cache.get(key)
        if cached is not None:
            return cached
        rows = self.ds.query(
            'SELECT id, code, document_role, direction, reversal_type_id, '
            'is_default, status FROM %s WHERE id = ? AND scope_bo = ?'
            % TYPE_TABLE, [document_type_id, SCOPE_BO])
        if not rows:
            raise CustomerInvoiceError(
                '单据类型 %s 不存在' % document_type_id,
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')
        row = rows[0]
        role = str(row.get('document_role') or '').strip().lower()
        direction = int(row.get('direction') or 0)
        if (str(row.get('status') or '') != 'active'
                or role not in DOCUMENT_CATEGORIES
                or direction not in (1, -1)):
            raise CustomerInvoiceError(
                '单据类型 %s 身份元数据不合法（role=%s direction=%s）'
                % (row.get('code') or document_type_id,
                   row.get('document_role'), row.get('direction')),
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')
        meta = {
            'id': row.get('id'),
            'code': row.get('code'),
            'document_role': role,
            'direction': direction,
            'reversal_type_id': row.get('reversal_type_id'),
            'is_default': bool(row.get('is_default')),
        }
        self._document_meta_cache[key] = meta
        return meta

    def _available_shipment_qty(self, shipment_line: Dict[str, Any]) -> Decimal:
        return (_to_decimal(shipment_line.get('qty'))
                - _to_decimal(shipment_line.get('billed_qty')))

    def _uses_arrival_basis(self, order: Dict[str, Any]) -> bool:
        """内部 SO 且时点为 arrival 时，AR 取收货量（P2-3 T-3-4）。"""
        if _blank(order.get('source_purchase_order_id')):
            return False
        point = resolve_title_transfer_point_from_param(
            self.ds, org_id=order.get('org_id'))
        return ar_quantity_basis(point) == 'received'

    def _received_qty_available(self, so_line_id: Any) -> Decimal:
        """可开票收货量 = 已过账收货量 − 已开票量（含草稿，防重复开票）。"""
        if _blank(so_line_id):
            return Decimal('0')
        rows = self.ds.query(
            'SELECT COALESCE(SUM(rl.qty_received), 0) AS qty '
            'FROM receipt_lines rl '
            'JOIN receipts r ON r.id = rl.receipt_id '
            'JOIN purchase_order_schedules ps ON ps.id = rl.schedule_id '
            'JOIN sales_order_lines sl ON sl.source_purchase_order_line_id = ps.line_id '
            "WHERE sl.id = ? AND r.status = 'posted'", [so_line_id])
        received = _to_decimal(rows[0].get('qty')) if rows else Decimal('0')
        invoiced = self._invoiced_qty_for_order_line(so_line_id)
        return max(received - invoiced, Decimal('0'))

    def _invoiced_qty_for_order_line(self, so_line_id: Any) -> Decimal:
        rows = self.ds.query(
            'SELECT COALESCE(SUM(l.qty), 0) AS qty '
            'FROM customer_invoice_lines l '
            'JOIN customer_invoices h ON h.id = l.invoice_id '
            'WHERE l.order_line_id = ? '
            "AND h.status IN ('draft', 'submitted', 'posted')", [so_line_id])
        return _to_decimal(rows[0].get('qty')) if rows else Decimal('0')

    def _available_order_qty(self, order_line: Dict[str, Any]) -> Decimal:
        return (_to_decimal(order_line.get('qty'))
                - _to_decimal(order_line.get('billed_qty')))

    def _header_snapshot_from_order(self, order: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'customer_account_id': order.get('customer_account_id'),
            'bill_to_account_id': order.get('bill_to_account_id'),
            'payer_account_id': order.get('payer_account_id'),
            'bill_to_address_text': order.get('bill_to_address_text'),
            'tax_registration_no': order.get('tax_registration_no'),
            'currency_id': order.get('currency_id'),
            'exchange_rate': order.get('exchange_rate'),
            'exchange_rate_type': order.get('exchange_rate_type'),
            'exchange_rate_date': order.get('exchange_rate_date'),
            'payment_term_id': order.get('payment_term_id'),
            'incoterm_code': order.get('incoterm_code'),
            'org_id': order.get('org_id'),
            'sales_org_id': order.get('sales_org_id'),
            'project_id': order.get('project_id'),
        }

    @staticmethod
    def _pick(row: Dict[str, Any], field: str, default: Any = None) -> Any:
        value = row.get(field)
        return default if _blank(value) else value

    @staticmethod
    def _is_red(header: Dict[str, Any]) -> bool:
        """红字口径：仅由头 direction 决定（direction < 0 即逆向单据）。"""
        try:
            return int(header.get('direction')) < 0
        except (TypeError, ValueError):
            return False

    def _table_exists(self, table: str) -> bool:
        try:
            self.ds.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                [table])
        except Exception:  # pragma: no cover - 非 sqlite 数据源
            return False
        rows = self.ds.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            [table])
        return bool(rows)
