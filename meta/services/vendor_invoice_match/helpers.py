"""采购发票三单匹配服务（W5）。

依据: docs/specs/spec-vendor-invoice-object-model-2026-11-11.md
      §5 匹配规则 / §6 状态机与不变量 / §7 过账副作用 / §8 doc_flow 边

设计边界（单一事实源）:
  1. 匹配结果（match_status / 差异指标）是业务事实，落在 vendor_invoice{,_line} 表；
     doc_flow 边只是「已消耗量」的可追溯投影，不作为匹配判定输入的唯一来源之外的副本。
  2. 已消耗量统一从 v_doc_flow_consumed_qty 读取（pool + source_bo + source_id 聚合，
     已含红字冲减）。该视图的 source_item 在 attach 模式下为空串，因此 W5 一律按
     (source_bo, source_id, pool) 聚合，不按 source_item 切片。
  3. 重复发票放行留痕走 audit_logs（action='override_duplicate'）；
     头表无 duplicate_override_reason 列，保持 W5「无表变更」。
  4. 红冲（posted → reversed）接入平台统一逆向引擎：`reverse()` 事务外预取红字
     单号，`ReversalOrchestrator` 按 YAML `doc_effect` 声明自持事务执行
     7 步（creator 生成红字贷项凭证 + 写红字消耗边 + 原票置 reversed）。

不变量覆盖（R-VI-x 见 Spec §6.3）:
  R-VI-2  匹配锚点互斥        -> _validate_anchors
  R-VI-3  锚点字段快照覆写     -> _normalize_line_anchors
  R-VI-4  头币种 = PO 币种     -> _validate_currency
  R-VI-5  匹配模式快照         -> 头部 match_mode（创建时由 _resolve_match_mode 写入）
  R-VI-6  容差四维解析         -> resolve_param
  R-VI-7  头金额 = Σ 行金额    -> _validate_amounts
  R-VI-8  行币种为空或等于头   -> _validate_currency
  R-VI-9  红冲单回指原发票     -> create_cancellation / 由类型种子约束
  R-VI-12 匹配只按明细行       -> match（逐行）
  R-VI-13 供应商一致性         -> _validate_supplier
  R-VI-14 重复发票硬拦         -> find_duplicate / _has_duplicate_override
  R-VI-16 例外必须 override     -> post 前置校验
  R-VI-17 一次匹配同 direction  -> _validate_direction
  R-VI-18 BEGIN IMMEDIATE + 同事务重算 -> post
"""

from __future__ import annotations

import json

import logging

from datetime import date, datetime

from decimal import Decimal

from typing import Any, Dict, List, NamedTuple, Optional

from meta.core.billing_readiness import evaluate, first, quantity_check

from meta.core.line_matcher import available as line_available

from meta.core.line_matcher import distribute

from meta.core.coercion import (  # noqa: F401  (_now/_today 供同包模块再导出)
    is_blank, now_str, today_str, as_int,
    now_str as _now, today_str as _today,
)

from meta.core.doc_flow_attach import attach_edge

from meta.core.doc_flow_reversal import red_ink_edge, reverse_edge

from meta.core.doc_flow_schema import POOL_AP_MATCH, POOL_BILLING

from meta.core.document_confirmation import Confirmation

from meta.core.parameter_reader import read_parameter

from meta.core.rounding import normalize_decimals, round_amount

from meta.core.schedule_generator import plan_periods

from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition

from meta.core.tolerance import epsilon

from meta.core.transition_service import TransitionConflict, TransitionService

from meta.services.control_parameter_service import ControlParameterResolver

from meta.services.document_text_normalize import normalize_supplier_invoice_no

from meta.core.amount_errors import SalesOrderAmountError
from meta.core.amount_writer import _round_tax, _truthy
from meta.core.metadata_resolver import MetadataResolver

logger = logging.getLogger(__name__)

def _header_table() -> str:
    return MetadataResolver.table_name('vendor_invoice', 'vendor_invoices')

def _line_table() -> str:
    return MetadataResolver.table_name('vendor_invoice_line', 'vendor_invoice_lines')

SCOPE_BO = 'vendor_invoice'

def _schedule_table() -> str:
    return MetadataResolver.table_name('purchase_order_schedule', 'purchase_order_schedules')

def _order_line_table() -> str:
    return MetadataResolver.table_name('purchase_order_line', 'purchase_order_lines')

def _order_table() -> str:
    return MetadataResolver.table_name('purchase_order', 'purchase_orders')

def _receipt_line_table() -> str:
    return MetadataResolver.table_name('receipt_line', 'receipt_lines')

def _receipt_table() -> str:
    return MetadataResolver.table_name('receipt', 'receipts')

def _shipment_line_table() -> str:
    return MetadataResolver.table_name('shipment_line', 'shipment_lines')

def _delivery_table() -> str:
    return MetadataResolver.table_name('delivery', 'deliveries')

def _delivery_line_table() -> str:
    return MetadataResolver.table_name('delivery_line', 'delivery_lines')

def _invoice_schedule_table() -> str:
    return MetadataResolver.table_name('vendor_invoice_schedule', 'vendor_invoice_schedules')

def _payment_term_table() -> str:
    return MetadataResolver.table_name('payment_term', 'payment_terms')

def _payment_term_line_table() -> str:
    return MetadataResolver.table_name('payment_term_line', 'payment_term_lines')

SCHEDULE_AMOUNT_EPSILON = epsilon('amount', 4, half=False)  # 4 位金额整档 = 0.0001

RULE_SCHEDULE_BILLING = 'po_schedule_to_vendor_invoice_line'

RULE_RECEIPT_AP = 'receipt_line_to_vendor_invoice_line'

RULE_SHIPMENT_AP = 'shipment_line_to_vendor_invoice_line'

RULE_CONSIGNMENT_AP = 'consignment_settlement_line_to_vendor_invoice_line'

STATUS_DRAFT = 'draft'

STATUS_SUBMITTED = 'submitted'

STATUS_POSTED = 'posted'

STATUS_CANCELLED = 'cancelled'

STATUS_REVERSED = 'reversed'

MATCH_UNMATCHED = 'unmatched'

MATCH_MATCHED = 'matched'

MATCH_EXCEPTION = 'exception'

MATCH_OVERRIDDEN = 'overridden'

MATCH_NO_RECEIPT = 'no_receipt'

MODE_PO_BASED = 'po_based'

MODE_GR_BASED = 'gr_based'

MODE_SHIPMENT_BASED = 'shipment_based'

MODE_CONSIGNMENT_BASED = 'consignment_based'

CONSIGN_ANCHOR_INVALID = 'CONSIGN_ANCHOR_INVALID'

CONSIGN_OWNER_MISMATCH = 'CONSIGN_OWNER_MISMATCH'

CONSIGN_SETTLEMENT_INVALID = 'CONSIGN_SETTLEMENT_INVALID'

SCHEDULE_KIND_SERVICE = 'service'

PO_STATUS_BILLABLE = frozenset({'confirmed'})

RECEIPT_STATUS_MATCHABLE = frozenset({'posted'})

SHIPMENT_STATUS_MATCHABLE = frozenset({'shipped', 'delivered', 'closed'})

PRICING_PO_PRICE = 'po_price'

PRICING_RECEIPT_PRICE = 'receipt_price'

PRICING_MANUAL = 'manual'

CATEGORY_INVOICE = 'invoice'

CATEGORY_CREDIT_MEMO = 'credit_memo'

CATEGORY_DEBIT_MEMO = 'debit_memo'

CATEGORY_CANCELLATION = 'cancellation'

CATEGORY_ADJUSTMENT = 'adjustment'

ADJUSTMENT_INCREASE = 'increase'

ADJUSTMENT_DECREASE = 'decrease'

ADJUSTMENT_DIRECTIONS = (ADJUSTMENT_INCREASE, ADJUSTMENT_DECREASE)

REASON_QTY_ORDER = 'qty_over_order_tolerance'

REASON_QTY_RECEIPT = 'qty_over_receipt_tolerance'

REASON_PRICE = 'price_over_tolerance'

REASON_PRICE_UNDER = 'price_under_tolerance'

REASON_MANUAL_PRICING = 'manual_pricing_required'

REASON_PRICE_SOURCE_INCONSISTENT = 'price_source_inconsistent'

REASON_TAX = 'VI_TAX_MISMATCH'

REASON_PO_TAX = 'VI_PO_TAX_MISMATCH'

REASON_FREIGHT = 'VI_FREIGHT_OVER_TOLERANCE'

REASON_CHARGE_EXHAUSTED = 'VI_CHARGE_EXHAUSTED'

REASON_CHARGE_UNANCHORED = 'VI_CHARGE_UNANCHORED'

REASON_NO_RECEIPT = 'VI_NO_RECEIPT'

ERR_SOURCE_STATUS = 'VI_SOURCE_STATUS_INVALID'

ERR_CHARGE_MULTI_PO = 'VI_CHARGE_MULTI_PO_UNSUPPORTED'

ERR_UOM = 'VI_UOM_MISMATCH'

ERR_RETURN_EXCEEDED = 'VI_RETURN_EXCEEDED'

ERR_RETURN_LINE_INVALID = 'VI_RETURN_LINE_INVALID'

ERR_EXCHANGE_RATE_REQUIRED = 'VI_EXCHANGE_RATE_REQUIRED'

BASE_CURRENCY_CODE = 'CNY'

REVERSIBLE_ROLES = frozenset({'invoice', 'credit_memo', 'debit_memo'})

REASON_ORDER = (
    REASON_QTY_ORDER, REASON_QTY_RECEIPT, REASON_PRICE, REASON_PRICE_UNDER,
    REASON_MANUAL_PRICING, REASON_PRICE_SOURCE_INCONSISTENT, REASON_TAX,
    REASON_PO_TAX, REASON_FREIGHT, REASON_CHARGE_EXHAUSTED,
    REASON_CHARGE_UNANCHORED, REASON_NO_RECEIPT,
)

AnchorSpec = NamedTuple('AnchorSpec', [
    ('field', str),
    ('source_bo', str),
    ('mode', str),
    ('rule_id', str),
    ('tolerance_code', str),
    ('over_reason', str),
    ('open_kwarg', str),
])

ANCHOR_SPECS = (
    AnchorSpec('schedule_id', 'purchase_order_schedule', MODE_PO_BASED,
               RULE_SCHEDULE_BILLING, 'vi_qty_tolerance_order',
               REASON_QTY_ORDER, 'schedule_id'),
    AnchorSpec('receipt_line_id', 'receipt_line', MODE_GR_BASED,
               RULE_RECEIPT_AP, 'vi_qty_tolerance_receipt',
               REASON_QTY_RECEIPT, 'receipt_line_id'),
    AnchorSpec('shipment_line_id', 'shipment_line', MODE_SHIPMENT_BASED,
               RULE_SHIPMENT_AP, 'vi_qty_tolerance_receipt',
               REASON_QTY_RECEIPT, 'shipment_line_id'),
    AnchorSpec('consignment_settlement_line_id', 'consignment_settlement_line',
               MODE_CONSIGNMENT_BASED, RULE_CONSIGNMENT_AP,
               'vi_qty_tolerance_receipt', REASON_QTY_RECEIPT,
               'settlement_line_id'),
)

MODE_ANCHOR_SPECS = {spec.mode: spec for spec in ANCHOR_SPECS}

LEDGER_VIEW = 'v_supplier_uninvoiced_line'

ERR_LEDGER_VIEW_MISSING = 'VI_LEDGER_VIEW_MISSING'

ANCHOR_SOURCE_OBJECT = {
    MODE_PO_BASED: 'purchase_order_schedule',
    MODE_GR_BASED: 'receipt_line',
    MODE_SHIPMENT_BASED: 'shipment_line',
    MODE_CONSIGNMENT_BASED: 'consignment_settlement_line',
}

ANCHOR_FIELDS = tuple(spec.field for spec in ANCHOR_SPECS) + (
    'invoice_line_id', 'return_line_id')

QUANTITY_ANCHOR_FIELDS = tuple(
    spec.field for spec in ANCHOR_SPECS if spec.field != 'schedule_id')

EDGE_RULE_IDS = tuple(spec.rule_id for spec in ANCHOR_SPECS)

LINE_TYPE_GOODS = 'VI_LINE_GOODS'

LINE_TYPE_FREIGHT = 'VI_LINE_FREIGHT'

LINE_TYPE_SURCHARGE = 'VI_LINE_SURCHARGE'

LINE_TYPE_DISCOUNT = 'VI_LINE_DISCOUNT'

CHARGE_LINE_TYPE_CODES = frozenset({
    LINE_TYPE_FREIGHT, LINE_TYPE_SURCHARGE, LINE_TYPE_DISCOUNT,
})

TAX_MODE_LINE_DIRECT = 'line_direct'

TAX_MODE_RATE_CALC = 'rate_calc'

PRICE_SOURCE_PO = 'po'

PRICE_SOURCE_MANUAL = 'manual'

PRICE_SOURCE_ADJUSTMENT = 'adjustment'

PRICE_SOURCE_VALUES = (PRICE_SOURCE_PO, PRICE_SOURCE_MANUAL, PRICE_SOURCE_ADJUSTMENT)

NON_INVOICEABLE_DISPOSITIONS = {'return_to_supplier', 'scrap'}

_RED_HEADER_DROP = frozenset({
    'id', 'invoice_no', 'document_type_id', 'document_category', 'direction',
    'posting_date', 'status', 'match_status', 'match_matched_at',
    'match_matched_by', 'match_exception_reason', 'supplier_invoice_no',
    'reversal_of_invoice_id', 'reversal_reason',
    'created_at', 'created_by', 'updated_at', 'updated_by',
})

_ADJUSTMENT_HEADER_DROP = _RED_HEADER_DROP | {
    'adjustment_of_invoice_id', 'adjustment_direction', 'adjustment_reason',
    'rounding_diff', 'supplier_gross_amount',
}

_ADJUSTMENT_LINE_DROP = frozenset({
    'id', 'invoice_id', 'invoice_line_id', 'line_no',
    'schedule_id', 'receipt_line_id', 'order_line_id', 'return_line_id',
    'match_status', 'match_matched_at', 'match_matched_by',
    'match_exception_reason', 'override_reason', 'overridden_by', 'overridden_at',
    'created_at', 'created_by', 'updated_at', 'updated_by',
    'qty_over_receipt', 'price_diff_amount', 'price_diff_percent',
})

_RED_LINE_NEGATE_FIELDS = (
    'qty', 'net_amount', 'tax_amount', 'gross_amount',
    'price_diff_amount', 'qty_over_receipt',
)

EPS = 1e-6

class VendorInvoiceError(Exception):
    """采购发票业务异常（handler 层据此转 _fail）。"""

    def __init__(self, message: str, rule: str = '', field: str = ''):
        super().__init__(message)
        self.message = message
        self.rule = rule or 'VI_ERROR'
        self.field = field

def _f(value: Any) -> float:
    try:
        if value is None or value == '':
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0

def _opt_float(value: Any) -> Optional[float]:
    """`None` 透传（容差单侧不生效），其余转 float。"""
    return None if value is None else float(value)

def _s(value: Any) -> str:
    return '' if value is None else str(value).strip()

def _blank(value: Any) -> bool:
    return is_blank(value)

def _date_text(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.strftime('%Y-%m-%d')
    return str(value or '')[:10]

def _dec(value: Any) -> Decimal:
    if value is None or value == '':
        return Decimal('0')
    return Decimal(str(value))

def _db_value(value: Any) -> Any:
    """落库值归一：Decimal→float，date/datetime→ISO 字符串。"""
    from decimal import Decimal as _Decimal
    if isinstance(value, _Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.strftime('%Y-%m-%d %H:%M:%S') if isinstance(value, datetime) \
            else value.strftime('%Y-%m-%d')
    return value

_ZERO_WIDTH = {'\u3000': ' '}

def format_reasons(reasons: List[str]) -> Optional[str]:
    """R-VI-44：单值写纯文本（前端/旧数据兼容），多值写 JSON 数组字符串。

    去重后按 REASON_ORDER 声明序稳定排序；未知文案（如 override 自由文本）保持出现序。
    """
    unique: List[str] = []
    for reason in reasons or []:
        reason = _s(reason)
        if reason and reason not in unique:
            unique.append(reason)
    if not unique:
        return None
    rank = {code: idx for idx, code in enumerate(REASON_ORDER)}
    unique.sort(key=lambda code: rank.get(code, len(REASON_ORDER)))
    if len(unique) == 1:
        return unique[0]
    return json.dumps(unique, ensure_ascii=False)

def parse_reasons(value: Any) -> List[str]:
    """R-VI-44：读取方先尝试 json.loads，失败按纯文本处理（前端同口径）。"""
    if value is None:
        return []
    text = str(value).strip()
    if not text:
        return []
    if text.startswith('['):
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, list):
            return [_s(item) for item in parsed if _s(item)]
    return [text]

def qty_invoiceable(receipt_row: Dict[str, Any]) -> float:
    """可开票数量 = qty_received − qty_rejected（仅退供/报废处置）。

    让步接收（concession）与返工（rework）的拒收量仍可开票（Spec §5.2）。
    """
    if not receipt_row:
        return 0.0
    qty = _f(receipt_row.get('qty_received'))
    disposition = _s(receipt_row.get('rejection_disposition')).lower()
    if disposition in NON_INVOICEABLE_DISPOSITIONS:
        qty -= _f(receipt_row.get('qty_rejected'))
    return max(qty, 0.0)

def _int(value: Any) -> int:
    return as_int(value, default=0)


__all__ = [
    'json',
    'logging',
    'date',
    'datetime',
    'Decimal',
    'Any',
    'Dict',
    'List',
    'NamedTuple',
    'Optional',
    'evaluate',
    'first',
    'quantity_check',
    'line_available',
    'distribute',
    'is_blank',
    'now_str',
    'today_str',
    'attach_edge',
    'red_ink_edge',
    'reverse_edge',
    'POOL_AP_MATCH',
    'POOL_BILLING',
    'Confirmation',
    'read_parameter',
    'normalize_decimals',
    'round_amount',
    'plan_periods',
    'apply_tenant_scope',
    'tenant_condition',
    'TransitionConflict',
    'TransitionService',
    'ControlParameterResolver',
    'normalize_supplier_invoice_no',
    'SalesOrderAmountError',
    '_round_tax',
    '_truthy',
    'logger',
    '_header_table',
    '_line_table',
    'SCOPE_BO',
    '_schedule_table',
    '_order_line_table',
    '_order_table',
    '_receipt_line_table',
    '_receipt_table',
    '_shipment_line_table',
    '_delivery_table',
    '_delivery_line_table',
    '_invoice_schedule_table',
    '_payment_term_table',
    '_payment_term_line_table',
    'SCHEDULE_AMOUNT_EPSILON',
    'RULE_SCHEDULE_BILLING',
    'RULE_RECEIPT_AP',
    'RULE_SHIPMENT_AP',
    'RULE_CONSIGNMENT_AP',
    'STATUS_DRAFT',
    'STATUS_SUBMITTED',
    'STATUS_POSTED',
    'STATUS_CANCELLED',
    'STATUS_REVERSED',
    'MATCH_UNMATCHED',
    'MATCH_MATCHED',
    'MATCH_EXCEPTION',
    'MATCH_OVERRIDDEN',
    'MATCH_NO_RECEIPT',
    'MODE_PO_BASED',
    'MODE_GR_BASED',
    'MODE_SHIPMENT_BASED',
    'MODE_CONSIGNMENT_BASED',
    'CONSIGN_ANCHOR_INVALID',
    'CONSIGN_OWNER_MISMATCH',
    'CONSIGN_SETTLEMENT_INVALID',
    'SCHEDULE_KIND_SERVICE',
    'PO_STATUS_BILLABLE',
    'RECEIPT_STATUS_MATCHABLE',
    'SHIPMENT_STATUS_MATCHABLE',
    'PRICING_PO_PRICE',
    'PRICING_RECEIPT_PRICE',
    'PRICING_MANUAL',
    'CATEGORY_INVOICE',
    'CATEGORY_CREDIT_MEMO',
    'CATEGORY_DEBIT_MEMO',
    'CATEGORY_CANCELLATION',
    'CATEGORY_ADJUSTMENT',
    'ADJUSTMENT_INCREASE',
    'ADJUSTMENT_DECREASE',
    'ADJUSTMENT_DIRECTIONS',
    'REASON_QTY_ORDER',
    'REASON_QTY_RECEIPT',
    'REASON_PRICE',
    'REASON_PRICE_UNDER',
    'REASON_MANUAL_PRICING',
    'REASON_PRICE_SOURCE_INCONSISTENT',
    'REASON_TAX',
    'REASON_PO_TAX',
    'REASON_FREIGHT',
    'REASON_CHARGE_EXHAUSTED',
    'REASON_CHARGE_UNANCHORED',
    'REASON_NO_RECEIPT',
    'ERR_SOURCE_STATUS',
    'ERR_CHARGE_MULTI_PO',
    'ERR_UOM',
    'ERR_RETURN_EXCEEDED',
    'ERR_RETURN_LINE_INVALID',
    'ERR_EXCHANGE_RATE_REQUIRED',
    'BASE_CURRENCY_CODE',
    'REVERSIBLE_ROLES',
    'REASON_ORDER',
    'AnchorSpec',
    'ANCHOR_SPECS',
    'MODE_ANCHOR_SPECS',
    'LEDGER_VIEW',
    'ERR_LEDGER_VIEW_MISSING',
    'ANCHOR_SOURCE_OBJECT',
    'ANCHOR_FIELDS',
    'QUANTITY_ANCHOR_FIELDS',
    'EDGE_RULE_IDS',
    'LINE_TYPE_GOODS',
    'LINE_TYPE_FREIGHT',
    'LINE_TYPE_SURCHARGE',
    'LINE_TYPE_DISCOUNT',
    'CHARGE_LINE_TYPE_CODES',
    'TAX_MODE_LINE_DIRECT',
    'TAX_MODE_RATE_CALC',
    'PRICE_SOURCE_PO',
    'PRICE_SOURCE_MANUAL',
    'PRICE_SOURCE_ADJUSTMENT',
    'PRICE_SOURCE_VALUES',
    'NON_INVOICEABLE_DISPOSITIONS',
    '_RED_HEADER_DROP',
    '_ADJUSTMENT_HEADER_DROP',
    '_ADJUSTMENT_LINE_DROP',
    '_RED_LINE_NEGATE_FIELDS',
    'EPS',
    'VendorInvoiceError',
    '_now',
    '_today',
    '_f',
    '_opt_float',
    '_s',
    '_blank',
    '_date_text',
    '_dec',
    '_db_value',
    '_ZERO_WIDTH',
    'format_reasons',
    'parse_reasons',
    'qty_invoiceable',
    '_int',
]
