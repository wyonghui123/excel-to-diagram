# -*- coding: utf-8 -*-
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
from meta.core.coercion import is_blank, now_str, today_str
from meta.core.doc_flow_attach import attach_edge
from meta.core.doc_flow_reversal import red_ink_edge, reverse_edge
from meta.core.doc_flow_schema import POOL_AP_MATCH, POOL_BILLING
from meta.core.document_confirmation import Confirmation
from meta.core.parameter_reader import read_parameter
from meta.core.rounding import normalize_decimals, round_amount
from meta.core.schedule_generator import plan_periods
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.sales_order_amount_service import (
    SalesOrderAmountError,
    _round_tax,
    _truthy,
)

logger = logging.getLogger(__name__)


def _table_name(entity: str, fallback: str) -> str:
    """表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.table_name(entity, fallback)


def _header_table() -> str:
    return _table_name('vendor_invoice', 'vendor_invoices')


def _line_table() -> str:
    return _table_name('vendor_invoice_line', 'vendor_invoice_lines')


SCOPE_BO = 'vendor_invoice'
def _schedule_table() -> str:
    return _table_name('purchase_order_schedule', 'purchase_order_schedules')


def _order_line_table() -> str:
    return _table_name('purchase_order_line', 'purchase_order_lines')


def _order_table() -> str:
    return _table_name('purchase_order', 'purchase_orders')


def _receipt_line_table() -> str:
    return _table_name('receipt_line', 'receipt_lines')


def _receipt_table() -> str:
    return _table_name('receipt', 'receipts')


def _shipment_line_table() -> str:
    return _table_name('shipment_line', 'shipment_lines')


def _delivery_table() -> str:
    return _table_name('delivery', 'deliveries')


def _delivery_line_table() -> str:
    return _table_name('delivery_line', 'delivery_lines')


# AP Payment Plan（Spec §23）：过账时按付款条件生成的应付期次
def _invoice_schedule_table() -> str:
    return _table_name('vendor_invoice_schedule', 'vendor_invoice_schedules')


def _payment_term_table() -> str:
    return _table_name('payment_term', 'payment_terms')


def _payment_term_line_table() -> str:
    return _table_name('payment_term_line', 'payment_term_lines')


#: 期次金额合计校验容差（单位：元，4 位小数）
SCHEDULE_AMOUNT_EPSILON = Decimal('0.0001')

RULE_SCHEDULE_BILLING = 'po_schedule_to_vendor_invoice_line'
RULE_RECEIPT_AP = 'receipt_line_to_vendor_invoice_line'
#: 跨法人直发：卖方发运行 → 买方采购发票行（pool=ap_match，见 v320）
RULE_SHIPMENT_AP = 'shipment_line_to_vendor_invoice_line'
#: 供应商寄售：结算行 → 采购发票行（pool=ap_match，见 v323）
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
# R-VI-45：gr_based 行无收货锚点（兼容「先开票后收货」）
MATCH_NO_RECEIPT = 'no_receipt'

MODE_PO_BASED = 'po_based'
MODE_GR_BASED = 'gr_based'
#: 直发：无买方收货事实，以卖方发运行为锚（跨法人内部购销）
MODE_SHIPMENT_BASED = 'shipment_based'
#: 供应商寄售：所有权在消耗时转移，应付只锚定结算行
MODE_CONSIGNMENT_BASED = 'consignment_based'

CONSIGN_ANCHOR_INVALID = 'CONSIGN_ANCHOR_INVALID'
CONSIGN_OWNER_MISMATCH = 'CONSIGN_OWNER_MISMATCH'
CONSIGN_SETTLEMENT_INVALID = 'CONSIGN_SETTLEMENT_INVALID'

#: 计划行类型（值域真源：meta/schemas/purchase_order_schedule.yaml enum_values）
SCHEDULE_KIND_SERVICE = 'service'

# R-VI-38：源单状态白名单（不可 override）
PO_STATUS_BILLABLE = frozenset({'confirmed'})
RECEIPT_STATUS_MATCHABLE = frozenset({'posted'})
#: 直发锚点：发运行 / 发运单需已发货或已签收（closed 表示交货完结）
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

#: 硬错错误码（不可 override，R-VI-38 / R-VI-39 / R-VI-43）
ERR_SOURCE_STATUS = 'VI_SOURCE_STATUS_INVALID'
ERR_CHARGE_MULTI_PO = 'VI_CHARGE_MULTI_PO_UNSUPPORTED'
ERR_UOM = 'VI_UOM_MISMATCH'
#: R-VI-51 / R-VI-53（W11-2）
ERR_RETURN_EXCEEDED = 'VI_RETURN_EXCEEDED'
ERR_RETURN_LINE_INVALID = 'VI_RETURN_LINE_INVALID'
ERR_EXCHANGE_RATE_REQUIRED = 'VI_EXCHANGE_RATE_REQUIRED'

#: 平台本位币（R-VI-53）：平台未建功能/账簿/报告货币三元（currency.yaml TBD-8），
#: CNY 为默认本位币（init_currency_seed / v123 RATE_TABLE_CURRENCY 同口径）；
#: 币种行缺失时按本位币兜底（与 vendor_invoice_charge_allocation_service 一致）。
BASE_CURRENCY_CODE = 'CNY'

#: R-VI-52：可红冲的单据角色（红字类型由 type_definitions.reversal_type_id 派生）
REVERSIBLE_ROLES = frozenset({'invoice', 'credit_memo', 'debit_memo'})

#: 多异常原因 JSON 数组顺序（R-VI-44）：按 REASON_* 常量声明序稳定排序
REASON_ORDER = (
    REASON_QTY_ORDER, REASON_QTY_RECEIPT, REASON_PRICE, REASON_PRICE_UNDER,
    REASON_MANUAL_PRICING, REASON_PRICE_SOURCE_INCONSISTENT, REASON_TAX,
    REASON_PO_TAX, REASON_FREIGHT, REASON_CHARGE_EXHAUSTED,
    REASON_CHARGE_UNANCHORED, REASON_NO_RECEIPT,
)

#: 锚点描述符（R-VI-2 / §22.8 G-5）：把「锚点字段 → 源单据 / 匹配模式 /
#: 消耗规则 / 容差参数 / 超量原因」收敛到一处，避免同一四元组散落多处。
#: 说明：可开票余量的**基数表达式**是各模式真实业务差异，仍由 `_open_qty`
#: 唯一实现；描述符只承载标识与元数据，不复制取数口径。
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

#: 待开票台账视图（v405）：可开票余量的唯一算术真源
LEDGER_VIEW = 'v_supplier_uninvoiced_line'
ERR_LEDGER_VIEW_MISSING = 'VI_LEDGER_VIEW_MISSING'
#: 匹配模式 → 台账视图锚点对象（`_open_qty` 只做路由，不再计算基数）
ANCHOR_SOURCE_OBJECT = {
    MODE_PO_BASED: 'purchase_order_schedule',
    MODE_GR_BASED: 'receipt_line',
    MODE_SHIPMENT_BASED: 'shipment_line',
    MODE_CONSIGNMENT_BASED: 'consignment_settlement_line',
}

#: 行上的全部匹配锚点（R-VI-2 互斥校验用）；订单计划行可与一个数量锚点并存
ANCHOR_FIELDS = tuple(spec.field for spec in ANCHOR_SPECS) + (
    'invoice_line_id', 'return_line_id')
#: 数量锚点（Spec §22.6：费用行禁止挂载）
QUANTITY_ANCHOR_FIELDS = tuple(
    spec.field for spec in ANCHOR_SPECS if spec.field != 'schedule_id')
#: 消耗边规则（红字 / 冲减按此顺序分摊）
EDGE_RULE_IDS = tuple(spec.rule_id for spec in ANCHOR_SPECS)

# 行类型（Spec §22.6 种子 / §22.10）：费用行判定按 line_type.code，不新增物理列
LINE_TYPE_GOODS = 'VI_LINE_GOODS'
LINE_TYPE_FREIGHT = 'VI_LINE_FREIGHT'
LINE_TYPE_SURCHARGE = 'VI_LINE_SURCHARGE'
LINE_TYPE_DISCOUNT = 'VI_LINE_DISCOUNT'
CHARGE_LINE_TYPE_CODES = frozenset({
    LINE_TYPE_FREIGHT, LINE_TYPE_SURCHARGE, LINE_TYPE_DISCOUNT,
})

TAX_MODE_LINE_DIRECT = 'line_direct'
TAX_MODE_RATE_CALC = 'rate_calc'

# 行价格来源（Spec §22.4 / R-VI-27）：只服务端写入，行入参不接受的快照列
PRICE_SOURCE_PO = 'po'
PRICE_SOURCE_MANUAL = 'manual'
PRICE_SOURCE_ADJUSTMENT = 'adjustment'
PRICE_SOURCE_VALUES = (PRICE_SOURCE_PO, PRICE_SOURCE_MANUAL, PRICE_SOURCE_ADJUSTMENT)

# line_source_policy（Spec §4.3）：唯一事实源 = vendor_invoice.yaml 的
# `line_source_policy` 段（含调整行只允许回指原发票行），代码内不再保存副本。

# 拒收处置中「不可开票」的两种处置；concession / rework 仍可开票（Spec §5.2）
NON_INVOICEABLE_DISPOSITIONS = {'return_to_supplier', 'scrap'}

# 红冲复制头字段时剔除的列：身份 / 状态 / 匹配结论 / 审计字段由创建器重写
_RED_HEADER_DROP = frozenset({
    'id', 'invoice_no', 'document_type_id', 'document_category', 'direction',
    'posting_date', 'status', 'match_status', 'match_matched_at',
    'match_matched_by', 'match_exception_reason', 'supplier_invoice_no',
    'reversal_of_invoice_id', 'reversal_reason',
    'created_at', 'created_by', 'updated_at', 'updated_by',
})

# 调整单复制头字段时额外剔除的列（增减上下文由创建器重写）
# supplier_gross_amount 必须剔除：票面总额只属于原票，调整单以 Σ 行金额为准
# （否则 recompute_order 会用原票总额覆盖调整单 gross，算出巨大 rounding_diff）。
_ADJUSTMENT_HEADER_DROP = _RED_HEADER_DROP | {
    'adjustment_of_invoice_id', 'adjustment_direction', 'adjustment_reason',
    'rounding_diff', 'supplier_gross_amount',
}

# 调整行复制原行时剔除的锚点列（锚点在过账时从原行解析，不重复落库）
_ADJUSTMENT_LINE_DROP = frozenset({
    'id', 'invoice_id', 'invoice_line_id', 'line_no',
    'schedule_id', 'receipt_line_id', 'order_line_id', 'return_line_id',
    'match_status', 'match_matched_at', 'match_matched_by',
    'match_exception_reason', 'override_reason', 'overridden_by', 'overridden_at',
    'created_at', 'created_by', 'updated_at', 'updated_by',
    'qty_over_receipt', 'price_diff_amount', 'price_diff_percent',
})

# 红字行取负的金额 / 数量字段（单价与比例保持原值）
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


def _now() -> str:
    return now_str()


def _today() -> str:
    return today_str()


def _f(value: Any) -> float:
    try:
        if value is None or value == '':
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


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


def normalize_supplier_invoice_no(value: Any) -> str:
    """供应商发票号归一化（R-VI-14）。

    全角→半角、去除首尾与内部空白、去除连字符、统一大写；不含金额。
    """
    if value is None:
        return ''
    text = str(value)
    chars = []
    for ch in text:
        code = ord(ch)
        if code == 0x3000:
            chars.append(' ')
        elif 0xFF01 <= code <= 0xFF5E:
            chars.append(chr(code - 0xFEE0))
        else:
            chars.append(ch)
    text = ''.join(chars)
    text = text.replace('-', '').replace('－', '')
    text = ''.join(text.split())
    return text.upper()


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


class VendorInvoiceMatchService:
    """采购发票匹配 / 提交 / 过账服务。"""

    def __init__(self, data_source=None, platform_data_source=None):
        self._ds = data_source
        self._platform_ds = platform_data_source
        self._line_type_cache: Dict[Any, str] = {}

    # ------------------------------------------------------------------ 数据源
    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def platform_ds(self):
        if self._platform_ds is not None:
            return self._platform_ds
        try:
            from meta.core.datasource import get_platform_data_source
            return get_platform_data_source()
        except Exception:
            return self.ds

    # ------------------------------------------------------------------ 基础查询
    def _rows(self, sql: str, params: Optional[list] = None,
              table: str = '') -> List[Dict[str, Any]]:
        try:
            if table:
                sql, params = apply_tenant_scope(
                    sql, list(params or []), table, data_source=self.ds)
            return self.ds.query(sql, params or []) or []
        except Exception as exc:  # 表缺失等场景按空处理，由调用方给业务错误
            logger.warning('[vendor_invoice] query failed: %s | %s', sql, exc)
            return []

    def _one(self, sql: str, params: Optional[list] = None,
             table: str = '') -> Optional[Dict[str, Any]]:
        rows = self._rows(sql, params, table)
        return rows[0] if rows else None

    def _columns(self, table: str) -> set:
        try:
            return set(self.ds.get_table_columns(table) or [])
        except Exception:
            return set()

    def _require_header(self, invoice_id: Any) -> Dict[str, Any]:
        if not invoice_id:
            raise VendorInvoiceError('缺少采购发票 ID', 'VI_NOT_FOUND', 'id')
        row = self._one('SELECT * FROM {0} WHERE id = ?'.format(_header_table()), [_int(invoice_id)],
                        _header_table())
        if not row:
            raise VendorInvoiceError('采购发票不存在: {0}'.format(invoice_id), 'VI_NOT_FOUND', 'id')
        return row

    def _load_lines(self, invoice_id: Any) -> List[Dict[str, Any]]:
        return self._rows(
            'SELECT * FROM {0} WHERE invoice_id = ? ORDER BY line_no, id'.format(_line_table()),
            [_int(invoice_id)], _line_table(),
        )

    def _load_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_line_table()), [_int(line_id)],
                         _line_table())

    def _schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_schedule_table()), [_int(schedule_id)],
                         _schedule_table())

    def _order_line(self, order_line_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_order_line_table()), [_int(order_line_id)],
                         _order_line_table())

    def _order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_order_table()), [_int(order_id)],
                         _order_table())

    def _receipt_line(self, receipt_line_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_receipt_line_table()), [_int(receipt_line_id)],
                         _receipt_line_table())

    def _shipment_line(self, shipment_line_id: Any) -> Optional[Dict[str, Any]]:
        """直发锚点：shipment_lines 为 delivery_lines 只读视图（qty = planned_qty）。"""
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_shipment_line_table()),
                         [_int(shipment_line_id)], _shipment_line_table())

    def _delivery(self, delivery_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM {0} WHERE id = ?'.format(_delivery_table()),
                         [_int(delivery_id)], _delivery_table())

    # ------------------------------------------------------------------ 工序委外（GAP-02）
    def _subcontract_delivery_line(self, delivery_line_id: Any
                                   ) -> Optional[Dict[str, Any]]:
        """委外收货行（`delivery_lines` + `doc_type='subcontract_receipt'`）。

        委外收货不走 `receipt_lines`，发票行以 `receipt_line_id` 存
        `delivery_lines.id`（与 R-OS-17 `_assert_not_invoiced` 同口径）。
        """
        if not delivery_line_id:
            return None
        # join 查询的 tenant 谓词需限定别名，否则与 deliveries.tenant_id 歧义
        where, tenant_params = tenant_condition(
            _delivery_line_table(), data_source=self.ds, column_prefix='dl.')
        clause = (' AND ' + where) if where else ''
        sql = (
            'SELECT dl.* FROM {delivery_line} dl '
            'JOIN {delivery} d ON d.id = dl.delivery_id '
            "WHERE dl.id = ? AND d.doc_type = 'subcontract_receipt'{clause}"
        ).format(delivery_line=_delivery_line_table(),
                 delivery=_delivery_table(), clause=clause)
        return self._one(sql, [_int(delivery_line_id)] + tenant_params)

    def _subcontract_po_line(self, order_line_id: Any
                             ) -> Optional[Dict[str, Any]]:
        """委外工序 PO 行（`subcontract_scope='operation'`）。"""
        if not order_line_id:
            return None
        row = self._order_line(order_line_id)
        if row and str(row.get('subcontract_scope') or '') == 'operation':
            return row
        return None

    def _consignment_settlement_line(self,
                                     settlement_line_id: Any) -> Optional[Dict[str, Any]]:
        """寄售结算行（发票行的唯一应付锚点，1:1 指向消耗行）。"""
        return self._one('SELECT * FROM consignment_settlement_lines WHERE id = ?',
                         [_int(settlement_line_id)],
                         'consignment_settlement_lines')

    def _consignment_consumption_line(self,
                                      settlement_line_id: Any) -> Optional[Dict[str, Any]]:
        """结算行 → 消耗行（数量 / 单价快照的唯一事实）。"""
        row = self._consignment_settlement_line(settlement_line_id)
        if not row:
            return None
        return self._one(
            'SELECT * FROM consignment_consumption_lines WHERE id = ?',
            [_int(row.get('consumption_line_id'))],
            'consignment_consumption_lines')

    def _consignment_settlement(self,
                                settlement_id: Any) -> Optional[Dict[str, Any]]:
        return self._one('SELECT * FROM consignment_settlements WHERE id = ?',
                         [_int(settlement_id)], 'consignment_settlements')

    def _consumed_qty(self, source_bo: str, source_id: Any, pool: str) -> float:
        """已消耗量（含红字冲减），口径与 v_doc_flow_consumed_qty 一致。"""
        rows = self._rows(
            'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
            'WHERE source_bo = ? AND source_id = ? AND pool = ?',
            [source_bo, str(source_id), pool],
        )
        return sum(_f(r.get('consumed_qty')) for r in rows)

    def _assert_source_status(self, schedule_id: Any = None,
                              receipt: Optional[Dict[str, Any]] = None) -> None:
        """R-VI-38：PO 仅 confirmed、收货单仅 posted 可参与匹配（事实约束，不可 override）。"""
        if receipt:
            receipt_id = receipt.get('receipt_id')
            if receipt_id:
                row = self._one(
                    'SELECT status, receipt_no FROM {0} WHERE id = ?'.format(_receipt_table()),
                    [_int(receipt_id)], _receipt_table()) or {}
                status = _s(row.get('status')).lower()
                if status and status not in RECEIPT_STATUS_MATCHABLE:
                    raise VendorInvoiceError(
                        '收货单 {0} 当前状态为 {1}，仅 posted 可匹配'.format(
                            row.get('receipt_no') or receipt_id, status),
                        ERR_SOURCE_STATUS, 'status')
        if not schedule_id:
            return
        schedule = self._schedule(schedule_id) or {}
        order_id = schedule.get('order_id')
        if not order_id:
            return
        order = self._order(order_id) or {}
        status = _s(order.get('status')).lower()
        if status and status not in PO_STATUS_BILLABLE:
            raise VendorInvoiceError(
                '采购订单 {0} 当前状态为 {1}，仅 confirmed 可匹配'.format(
                    order.get('order_no') or order_id, status),
                ERR_SOURCE_STATUS, 'status')

    def _open_qty(self, schedule_id: Any = None, mode: str = MODE_PO_BASED,
                  receipt_line_id: Any = None,
                  shipment_line_id: Any = None,
                  settlement_line_id: Any = None) -> float:
        """可开票余量读取入口（Spec §22.8 G-5）。

        算术唯一实现在视图 `v_supplier_uninvoiced_line`（v405）；本方法只做：
          ① R-VI-38 源单状态守卫（不可 override，保持原顺序）；
          ② 锚点 → (source_object, source_line_id) 路由；
          ③ 读视图 `open_qty`，并沿用既有 `max(..., 0)` 语义（匹配只消费非负余量）。
        视图保留原始负值，供 `v_vendor_invoice_negative_open` 与台账告警使用。
        """
        if mode == MODE_CONSIGNMENT_BASED:
            if not settlement_line_id:
                return 0.0
            return self._open_qty_from_view(MODE_CONSIGNMENT_BASED, settlement_line_id)
        if mode == MODE_GR_BASED:
            if not receipt_line_id:
                return 0.0
            receipt = self._receipt_line(receipt_line_id) or {}
            self._assert_source_status(receipt.get('schedule_id'), receipt)
            return self._open_qty_from_view(MODE_GR_BASED, receipt_line_id)
        if mode == MODE_SHIPMENT_BASED:
            if not shipment_line_id:
                return 0.0
            shipment = self._shipment_line(shipment_line_id) or {}
            self._assert_shipment_status(shipment)
            return self._open_qty_from_view(MODE_SHIPMENT_BASED, shipment_line_id)
        if not schedule_id:
            return 0.0
        self._assert_source_status(schedule_id)
        return self._open_qty_from_view(MODE_PO_BASED, schedule_id)

    def _open_qty_from_view(self, mode: str, anchor_id: Any) -> float:
        """按模式路由到台账视图读取 open_qty；视图缺失即硬错，不静默回退旧公式。"""
        source_object = ANCHOR_SOURCE_OBJECT.get(mode)
        if not source_object:
            return 0.0
        sql = ('SELECT open_qty FROM {0} WHERE source_object = ? '
               'AND source_line_id = ?').format(LEDGER_VIEW)
        try:
            rows = self.ds.query(sql, [source_object, _int(anchor_id)])
        except Exception as exc:
            logger.error('[vendor_invoice] ledger view unavailable: %s', exc)
            raise VendorInvoiceError(
                '待开票台账视图 {0} 不可用，请先执行迁移 v405'.format(LEDGER_VIEW),
                ERR_LEDGER_VIEW_MISSING, 'open_qty')
        if not rows:
            return 0.0
        return float(line_available(rows[0].get('open_qty')))

    def _open_qty_for(self, spec: AnchorSpec, anchor_id: Any) -> float:
        """按锚点描述符取可开票余量（复用 `_open_qty` 唯一实现）。"""
        if spec.open_kwarg == 'schedule_id':
            return self._open_qty(anchor_id, spec.mode)
        return self._open_qty(None, spec.mode, **{spec.open_kwarg: anchor_id})

    def _anchor_targets(self, line: Dict[str, Any]) -> List[tuple]:
        """按 ANCHOR_SPECS 解析行上的锚点 → [(spec, anchor_id, open_qty)]。"""
        targets: List[tuple] = []
        for spec in ANCHOR_SPECS:
            anchor_id = line.get(spec.field)
            if not anchor_id:
                continue
            targets.append((spec, anchor_id, self._open_qty_for(spec, anchor_id)))
        return targets

    def _assert_shipment_status(self, shipment: Dict[str, Any]) -> None:
        """直发锚点状态守卫：发运行及其发运单必须已发货 / 签收。"""
        if not shipment:
            raise VendorInvoiceError(
                '发运行不存在', 'AP_SHIPMENT_ANCHOR_NOT_FOUND', 'shipment_line_id')
        line_status = _s(shipment.get('status'))
        if line_status not in SHIPMENT_STATUS_MATCHABLE:
            raise VendorInvoiceError(
                '发运行未发货（status=%s）' % (line_status or '-'),
                'AP_SHIPMENT_NOT_SHIPPED', 'shipment_line_id')
        delivery = self._delivery(shipment.get('delivery_id')) or {}
        if _s(delivery.get('status')) not in SHIPMENT_STATUS_MATCHABLE:
            raise VendorInvoiceError(
                '发运单未发货（status=%s）' % (_s(delivery.get('status')) or '-'),
                'AP_SHIPMENT_NOT_SHIPPED', 'shipment_line_id')

    # ------------------------------------------------------------------ 参数解析
    def _param_def(self, code: str) -> Optional[Dict[str, Any]]:
        rows = self._rows(
            'SELECT id, default_value, value_type, tolerance_basis, tolerance_direction '
            "FROM control_parameter_defs WHERE code = ? AND status = 'active'",
            [code], 'control_parameter_defs',
        )
        return rows[0] if rows else None

    #: 供应商级容差覆盖（§13.4 M3）：控制参数码 → vendor_accounts 覆盖列。
    #: 仅价格 / 数量两类容差支持供应商覆盖；其余容差码沿用四维解析链。
    SUPPLIER_TOLERANCE_OVERRIDE_COLUMNS = {
        'vi_price_tolerance': 'invoice_price_tolerance_override',
        'vi_qty_tolerance_receipt': 'invoice_qty_tolerance_override',
        'vi_qty_tolerance_order': 'invoice_qty_tolerance_override',
    }

    def resolve_param(self, code: str, *, org_id=None, document_type_id=None,
                      line_type_id=None, item_group_id=None,
                      supplier_account_id=None, default: float = 0.0) -> float:
        """容差解析：供应商覆盖层 → 四维参数链（唯一入口）。

        供应商覆盖优先于四维链（§13.4 M3）：vendor_accounts 上有非空覆盖值
        时直接返回；否则沿用平台 `ControlParameterResolver` 的四维解析。
        覆盖列未建（旧库）时自动跳过，行为与改造前一致。
        """
        column = self.SUPPLIER_TOLERANCE_OVERRIDE_COLUMNS.get(code)
        if supplier_account_id and column:
            override = self._supplier_tolerance_override(
                supplier_account_id, column)
            if override is not None:
                return override
        dims = {
            'org_id': org_id or 0,
            'document_type_id': document_type_id or 0,
            'line_type_id': line_type_id or 0,
            'item_group_id': item_group_id or 0,
        }
        value = read_parameter(self.ds, code, None, dims=dims,
                               empty_as_default=False)
        return default if value is None else _f(value)

    def _resolve_match_mode(self, header: Dict[str, Any]) -> str:
        """匹配模式兜底（Spec §22.8.6 / 待开票台账 §4.2，唯一解析入口）。

        解析链：发票头快照 → 供应商档案 → 四维参数命中 → def.default → po_based。
        """
        modes = (MODE_PO_BASED, MODE_GR_BASED, MODE_SHIPMENT_BASED,
                 MODE_CONSIGNMENT_BASED)
        mode = _s(header.get('match_mode'))
        if mode in modes:
            return mode
        supplier_mode = self._supplier_match_mode(header.get('supplier_account_id'))
        if supplier_mode in modes:
            return supplier_mode
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
        }
        try:
            resolved = _s(ControlParameterResolver(self.ds)
                          .resolve('vi_match_mode', dims))
        except Exception:
            resolved = ''
        return resolved if resolved in modes else MODE_PO_BASED

    def _supplier_match_mode(self, supplier_account_id: Any) -> str:
        """供应商档案的默认匹配模式；未配置 / 未建列时返回空串（继续向下继承）。"""
        if not supplier_account_id:
            return ''
        rows = self._rows(
            'SELECT invoice_match_mode FROM vendor_accounts WHERE id = ?',
            [_int(supplier_account_id)])
        return _s(rows[0].get('invoice_match_mode')) if rows else ''

    def _supplier_tolerance_override(self, supplier_account_id: Any,
                                     column: str) -> Optional[float]:
        """供应商级容差覆盖值；未配置（NULL / 空串）或列未建时返回 None。"""
        if column not in self._columns('vendor_accounts'):
            return None
        rows = self._rows(
            'SELECT {0} FROM vendor_accounts WHERE id = ?'.format(column),
            [_int(supplier_account_id)])
        if not rows:
            return None
        value = rows[0].get(column)
        return None if value in (None, '') else _f(value)

    def _resolve_match_modes(self, supplier_ids: List[Any], *, org_id: Any = None,
                             document_type_id: Any = None) -> Dict[int, str]:
        """批量解析（台账用）：一次 IN 查询 + 一次参数解析，避免 N+1。

        返回 {supplier_account_id: mode}；未配置供应商统一回落到组织参数 / po_based。
        """
        modes = (MODE_PO_BASED, MODE_GR_BASED, MODE_SHIPMENT_BASED,
                 MODE_CONSIGNMENT_BASED)
        ids = []
        for value in supplier_ids or []:
            if value in (None, ''):
                continue
            try:
                ids.append(_int(value))
            except (TypeError, ValueError):
                continue
        result: Dict[int, str] = {sid: '' for sid in ids}
        if ids:
            placeholders = ','.join('?' * len(ids))
            rows = self._rows(
                'SELECT id, invoice_match_mode FROM vendor_accounts '
                'WHERE id IN ({0})'.format(placeholders), ids)
            for row in rows:
                result[_int(row.get('id'))] = _s(row.get('invoice_match_mode'))
        fallback = ''
        try:
            resolved = _s(ControlParameterResolver(self.ds).resolve(
                'vi_match_mode',
                {'org_id': org_id or 0, 'document_type_id': document_type_id or 0}))
            if resolved in modes:
                fallback = resolved
        except Exception:
            fallback = ''
        fallback = fallback or MODE_PO_BASED
        return {sid: (mode if mode in modes else fallback)
                for sid, mode in result.items()}

    def _service_two_way(self, line: Dict[str, Any]) -> bool:
        """服务行是否走 2-way（发票 ↔ 订单，不要求验收单）。

        Spec §10.1（方案 C）：收货单统一承担「货物收货 / 服务验收」双语义，
        服务是否必须验收由 `purchase_order_lines.service_acceptance_required`
        （默认 1 = 3-way）决定；派生判定，不新增物理列。
        """
        schedule_id = line.get('schedule_id')
        if schedule_id in (None, ''):
            return False
        try:
            rows = self.ds.query(
                'SELECT ps.schedule_kind, '
                'COALESCE(pl.service_acceptance_required, 0) AS acceptance_required '
                'FROM purchase_order_schedules ps '
                'JOIN purchase_order_lines pl ON pl.id = ps.line_id '
                'WHERE ps.id = ?', [_int(schedule_id)])
        except Exception as exc:
            logger.debug('[vendor_invoice] 判定服务 2-way 失败: %s', exc)
            return False
        if not rows:
            return False
        row = rows[0]
        return (_s(row.get('schedule_kind')) == SCHEDULE_KIND_SERVICE
                and not _int(row.get('acceptance_required')))

    def _resolve_match_pricing_mode(self, header: Dict[str, Any]) -> str:
        """定价模式解析（Spec §22.10）：头部快照 → 四维命中 → 硬编码兜底 po_price。

        receipt_price 保留头部快照直取，交由 _match_line 抛 VI_PRICING_MODE_UNSUPPORTED，
        避免历史数据静默降级为 po_price。
        """
        mode = _s(header.get('match_pricing_mode'))
        if mode in (PRICING_PO_PRICE, PRICING_MANUAL, PRICING_RECEIPT_PRICE):
            return mode
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
        }
        try:
            resolved = _s(ControlParameterResolver(self.ds)
                          .resolve('vi_match_pricing_mode', dims))
        except Exception as exc:
            logger.warning('[vendor_invoice] resolve vi_match_pricing_mode failed: %s', exc)
            resolved = ''
        return resolved if resolved in (PRICING_PO_PRICE, PRICING_MANUAL) else PRICING_PO_PRICE

    def _net_unit_price(self, header: Dict[str, Any], line: Dict[str, Any]) -> float:
        """不含税单价（价格比较唯一口径，Spec §22.2 规则 7）：复用金额内核。"""
        from meta.services.vendor_invoice_amount_service import VendorInvoiceAmountService
        unit_price = _f(line.get('unit_price'))
        if not _truthy(line.get('price_includes_tax')):
            return unit_price
        kernel = VendorInvoiceAmountService(self.ds)
        rate = line.get('tax_rate_percent')
        if rate in (None, ''):
            rate = kernel._lookup_rate_percent(
                line.get('tax_code_id'), header.get('invoice_date'))
        try:
            return float(kernel.net_unit_price(
                unit_price=unit_price, price_includes_tax=True,
                tax_rate_percent=rate,
                decimals=kernel._currency_decimals(header.get('currency_id'))))
        except SalesOrderAmountError as exc:
            # 含税行缺税率（A3）：转成 VI 契约错误，避免 500
            raise VendorInvoiceError(
                str(exc), getattr(exc, 'rule', '') or 'VI_TAX_RATE_REQUIRED',
                'tax_rate_percent')

    def _amount_decimals(self, header: Dict[str, Any]) -> int:
        """金额精度：币种 decimal_places（舍入唯一入口 round_amount 的位数来源）。"""
        from meta.services.vendor_invoice_amount_service import VendorInvoiceAmountService
        kernel = VendorInvoiceAmountService(self.ds)
        return kernel._currency_decimals(header.get('currency_id'))

    def _param_basis(self, code: str) -> str:
        definition = self._param_def(code) or {}
        return _s(definition.get('tolerance_basis')).lower() or 'percent'

    def _param_direction(self, code: str) -> str:
        """R-VI-47：tolerance_direction 消费点；null/未知按 upper（默认行为不变）。"""
        definition = self._param_def(code) or {}
        direction = _s(definition.get('tolerance_direction')).lower()
        return direction if direction in ('upper', 'lower', 'both') else 'upper'

    def _allowed_bounds(self, base: float, code: str, **dims):
        """容差上下界（R-VI-47）：percent → base×(1±tol%)；absolute → base±tol。

        返回 (lower, upper)，不生效的一侧为 None。
        """
        tolerance = self.resolve_param(code, default=0.0, **dims)
        direction = self._param_direction(code)
        delta = tolerance if self._param_basis(code) == 'absolute' \
            else base * tolerance / 100.0
        lower = base - delta if direction in ('lower', 'both') else None
        upper = base + delta if direction in ('upper', 'both') else None
        return lower, upper

    # ------------------------------------------------------------------ 公共入口
    def match(self, invoice_id: Any, *, user_name: str = 'system',
              persist: bool = True) -> Dict[str, Any]:
        """计算匹配结果（只算不写边，Spec §6.1 draft→submitted 语义）。"""
        header = self._require_header(invoice_id)
        if header.get('status') not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise VendorInvoiceError(
                '当前状态不允许匹配: {0}'.format(header.get('status')), 'VI_STATE_INVALID', 'status')

        lines = self._load_lines(invoice_id)
        if not lines:
            raise VendorInvoiceError('采购发票至少需要一行明细', 'VI_EMPTY', 'lines')

        self._validate_anchors(lines)
        self._validate_source_policy(header, lines)
        self._validate_direction(header, lines)
        self._validate_currency(header, lines)
        self._validate_supplier(header, lines)

        normalized = [self._normalize_line_anchors(header, line) for line in lines]
        results = [self._match_line(header, line) for line in normalized]
        self._validate_price_source_consistency(header, normalized, results)
        self._validate_line_tax(header, normalized, results)
        # R-VI-41/42 会改写行级 match_status，须在聚合前执行
        charge_reason = self._validate_charge_reconciliation(header, normalized, results)

        match_status, match_reason = self._aggregate(results)
        if charge_reason:
            match_status, match_reason = MATCH_EXCEPTION, charge_reason
        if persist:
            for result in results:
                self._persist_line_result(result)
            header_status = MATCH_OVERRIDDEN if match_status == MATCH_OVERRIDDEN else match_status
            self.ds.execute(
                'UPDATE {0} SET match_status = ?, match_exception_reason = ?, '
                'match_matched_at = ?, match_matched_by = ?, updated_at = ? WHERE id = ?'.format(_header_table()),
                [header_status, match_reason, _now(), user_name, _now(), _int(invoice_id)],
            )
        return {
            'invoice_id': _int(invoice_id),
            'match_status': match_status,
            'match_exception_reason': match_reason,
            'lines': results,
        }

    def submit(self, invoice_id: Any, *, user_name: str = 'system') -> Dict[str, Any]:
        """draft → submitted：校验 + 只计算匹配结果，不写 doc_flow 边。"""
        header = self._require_header(invoice_id)
        if header.get('status') != STATUS_DRAFT:
            raise VendorInvoiceError(
                '只有草稿可提交，当前: {0}'.format(header.get('status')), 'VI_STATE_INVALID', 'status')
        lines = self._load_lines(invoice_id)
        if not lines:
            raise VendorInvoiceError('采购发票至少需要一行明细', 'VI_EMPTY', 'lines')
        self._validate_amounts(header, lines)
        self._validate_exchange_rate(header)
        self._validate_return_credit_limit(header, lines)

        result = self.match(invoice_id, user_name=user_name)
        if result.get('match_status') == MATCH_EXCEPTION:
            raise VendorInvoiceError(
                '匹配异常，需先处理或放行: {0}'.format(result.get('match_exception_reason') or ''),
                'VI_MATCH_EXCEPTION', 'match_status')

        # W8-P1：匹配通过后、置 submitted 前，把本票费用行摊到本票物料行
        self._allocate_charges(invoice_id, header)

        self._apply_header_transition(header, 'submit', STATUS_SUBMITTED)
        self._audit(invoice_id, 'submit', user_name=user_name,
                    extra={'match_status': result.get('match_status')})
        return dict(result, status=STATUS_SUBMITTED)

    def _allocate_charges(self, invoice_id: Any, header: Dict[str, Any]) -> None:
        """W8-P1：提交时把本票费用行摊到本票物料行（开关关闭则静默跳过）。"""
        from meta.services.vendor_invoice_charge_allocation_service import (
            ChargeAllocationError,
            VendorInvoiceChargeAllocationService,
        )
        try:
            VendorInvoiceChargeAllocationService(self.ds).apply(
                invoice_id, header=header)
        except ChargeAllocationError as exc:
            raise VendorInvoiceError(exc.message, exc.rule, exc.field)

    def post(self, invoice_id: Any, *, user_name: str = 'system') -> Dict[str, Any]:
        """submitted → posted：写 billing + ap_match 边（贷项/取消单写红字冲减）。"""

        def precheck(header: Dict[str, Any]) -> Dict[str, Any]:
            lines = self._load_lines(invoice_id)
            if not lines:
                raise VendorInvoiceError('采购发票至少需要一行明细', 'VI_EMPTY', 'lines')
            self._validate_exchange_rate(header)
            return {'lines': lines}

        def work(header: Dict[str, Any], context: Dict[str, Any]):
            result = self.match(invoice_id, user_name=user_name)
            match_status = result.get('match_status')
            if match_status not in (MATCH_MATCHED, MATCH_OVERRIDDEN):
                raise VendorInvoiceError(
                    '匹配未通过，禁止过账: {0}'.format(result.get('match_exception_reason') or match_status),
                    'VI_MATCH_EXCEPTION', 'match_status')

            duplicate = self.find_duplicate(
                header.get('supplier_account_id'), header.get('supplier_invoice_no'),
                exclude_id=_int(invoice_id))
            if duplicate and not self._has_duplicate_override(invoice_id):
                raise VendorInvoiceError(
                    '重复发票: 供应商发票号 {0} 已存在于 {1}'.format(
                        header.get('supplier_invoice_no'), duplicate.get('invoice_no')),
                    'VI_DUPLICATE', 'supplier_invoice_no')

            normalized = [self._normalize_line_anchors(header, line)
                          for line in context['lines']]
            self._validate_return_credit_limit(header, normalized)
            self._write_edges(header, normalized)
            return {'match_status': match_status, 'lines': context['lines']}

        def apply_status(header: Dict[str, Any], context) -> None:
            # [P3-2b] 表头状态写入统一走 TransitionService（guard → CAS）；
            # posting_date 沿用原 COALESCE 语义：已存在则保持。
            posting_date = (header.get('posting_date')
                            or header.get('invoice_date') or _now())
            self._apply_header_transition(header, 'post', STATUS_POSTED,
                                          {'posting_date': posting_date})

        def after_commit(header: Dict[str, Any], result) -> None:
            self._audit(invoice_id, 'post', user_name=user_name,
                        extra={'match_status': result['match_status'],
                               'document_category': header.get('document_category')})

        outcome = Confirmation(
            self.ds, invoice_id, STATUS_POSTED,
            lambda: self._require_header(invoice_id),
            from_status=(STATUS_SUBMITTED,),
            replay=lambda header: {
                'invoice_id': _int(invoice_id), 'status': STATUS_POSTED,
                'match_status': header.get('match_status'),
                'already_posted': True},
            precheck=precheck,
            work=work,
            apply_status=apply_status,
            # AP Payment Plan（R-VI-34~37）：过账即按期次生成；红字/取消单跳过
            after_write=lambda header, result: self._generate_schedules(
                header, result.get('lines')),
            after_commit=after_commit,
            error=lambda message, current: VendorInvoiceError(
                '只有已提交的发票可过账，当前: {0}'.format(current),
                'VI_STATE_INVALID', 'status'),
        ).run()

        if outcome.replayed:
            return outcome.payload
        return {
            'invoice_id': _int(invoice_id),
            'status': STATUS_POSTED,
            'match_status': outcome.work['match_status'],
        }

    def cancel(self, invoice_id: Any, *, user_name: str = 'system') -> Dict[str, Any]:
        """draft / submitted → cancelled（posted 不可取消，Spec §6.1）。"""
        header = self._require_header(invoice_id)
        if header.get('status') == STATUS_CANCELLED:
            return {'invoice_id': _int(invoice_id), 'status': STATUS_CANCELLED, 'already_cancelled': True}
        if header.get('status') not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise VendorInvoiceError(
                '已过账发票不可取消，请走红冲: {0}'.format(header.get('status')),
                'VI_STATE_INVALID', 'status')
        self._apply_header_transition(header, 'cancel', STATUS_CANCELLED)
        self._audit(invoice_id, 'cancel', user_name=user_name)
        return {'invoice_id': _int(invoice_id), 'status': STATUS_CANCELLED}

    def _apply_header_transition(self, header: Dict[str, Any], action: str,
                                 to_state: str,
                                 extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P3-2b] 发票头状态写入统一走 TransitionService（guard → CAS）。"""
        try:
            TransitionService(self.ds, 'vendor_invoice',
                              _header_table()).apply(
                action, header['id'],
                from_state=str(header.get('status') or ''),
                to_state=to_state, extra_sets=extra_sets or {})
        except TransitionConflict as error:
            raise VendorInvoiceError(
                '发票状态已被并发修改，请刷新后重试', 'VI_STATE_INVALID',
                'status') from error

    # -------------------------------------------------------------- 应付期次（§23）
    def _generate_schedules(self, header: Dict[str, Any],
                            lines: Optional[List[Dict[str, Any]]] = None
                            ) -> List[Dict[str, Any]]:
        """过账时按付款条件生成应付期次（R-VI-34~35、R-VI-49，修订 R-VI-36）。

        · 蓝票按付款条件摊分（R-VI-34）；`cancellation` 仍不生成（从未生成过期次）
        · 红字 / 贷项 / 借项 / 调整单按期次镜像生成带符号期次（R-VI-49）：
          原期次只读，负额 / 正额期次追加，净额由求和表达，不就地扣减
        · Σ 期次金额 = 发票 gross_amount，尾差归最后一期（R-VI-34）
        · 头表付款条件为空时按带出链补（PO → 供应商默认 → 即期），并回写快照
        · 全额即期：空条件或条件无行 ⇒ 1 期 100%，due_date = invoice_date
        · 期次到期日早于发票日期 ⇒ VENDOR_INVOICE_TERM_INVALID
        """
        category = _s(header.get('document_category'))
        if category == CATEGORY_CANCELLATION:
            return []
        if (category in (CATEGORY_CREDIT_MEMO, CATEGORY_DEBIT_MEMO,
                         CATEGORY_ADJUSTMENT)
                or _int(header.get('direction')) < 0):
            return self._generate_mirror_schedules(header)

        invoice_date_text = _date_text(header.get('invoice_date'))
        payment_term_id = header.get('payment_term_id')
        if _blank(payment_term_id):
            payment_term_id = self._resolve_payment_term(header, lines)
            if not _blank(payment_term_id):
                header['payment_term_id'] = payment_term_id
                self.ds.execute(
                    'UPDATE {0} SET payment_term_id = ?, updated_at = ? '
                    'WHERE id = ?'.format(_header_table()),
                    [payment_term_id, _now(), _int(header.get('id'))],
                )
        term = None
        term_lines: List[Dict[str, Any]] = []
        if not _blank(payment_term_id):
            term = self._load_payment_term(payment_term_id)
            if term is not None:
                term_lines = self._load_payment_term_lines(payment_term_id)
        if not term or not term_lines:
            periods = [{
                'ratio': Decimal('100'),
                'due_date': invoice_date_text,
                'payment_term_line_id': None,
            }]
        else:
            periods = self._build_periods(term, term_lines, header.get('invoice_date'))

        for period in periods:
            if period['due_date'] < invoice_date_text:
                raise VendorInvoiceError(
                    '期次到期日 {0} 早于发票日期 {1}'.format(
                        period['due_date'], invoice_date_text),
                    'VENDOR_INVOICE_TERM_INVALID', 'payment_term_id')

        gross = _dec(header.get('gross_amount'))
        decimals = self._amount_decimals(header)
        amounts = self._allocate_schedule_amounts(gross, periods, decimals)
        total = sum((item['amount'] for item in amounts), Decimal('0'))
        if abs(total - gross) > SCHEDULE_AMOUNT_EPSILON:
            raise VendorInvoiceError(
                '期次金额合计 {0} 不等于发票价税合计 {1}'.format(total, gross),
                'VENDOR_INVOICE_AMOUNT_MISMATCH', 'gross_amount')

        now = _now()
        rows = []
        for index, item in enumerate(amounts):
            row = {
                'invoice_id': _int(header.get('id')),
                'schedule_no': index + 1,
                'payment_term_line_id': item['payment_term_line_id'],
                'ratio_percent': float(round_amount(item['ratio'], 4)),
                'due_date': item['due_date'],
                # 期次金额按币种精度落库，非固定 4 位
                'amount': float(round_amount(item['amount'], decimals)),
                'amount_applied': 0,
                'status': 'open',
                'created_at': now,
                'updated_at': now,
            }
            row['id'] = self._insert_schedule(row)
            rows.append(row)
        return rows

    def _resolve_payment_term(self, header: Dict[str, Any],
                              lines: Optional[List[Dict[str, Any]]]
                              ) -> Optional[int]:
        """带出链（§23.5）：行锚点回溯 PO → 供应商档案默认 → None（即期）。"""
        from meta.services.vendor_payment_term_service import (
            VendorPaymentTermService,
        )
        return VendorPaymentTermService(self.ds).resolve(
            header.get('supplier_account_id'), lines or [])

    def _build_periods(self, term: Dict[str, Any],
                       term_lines: List[Dict[str, Any]],
                       invoice_date: Any) -> List[Dict[str, Any]]:
        from meta.services.payment_term_guard_service import PaymentTermGuardError
        from meta.services.payment_term_schedule_service import (
            compute_due_date, resolve_base_date)
        try:
            base = resolve_base_date(term, invoice_date)
            periods = []
            for line in sorted(term_lines, key=lambda r: int(r.get('seq') or 0)):
                periods.append({
                    'ratio': _dec(line.get('percentage')),
                    'due_date': compute_due_date(base, line).strftime('%Y-%m-%d'),
                    'payment_term_line_id': line.get('id'),
                })
        except PaymentTermGuardError as error:
            raise VendorInvoiceError(
                str(error), 'VENDOR_INVOICE_TERM_INVALID', 'payment_term_id') from error
        return periods

    @staticmethod
    def _allocate_schedule_amounts(gross: Decimal,
                                   periods: List[Dict[str, Any]],
                                   decimals: int) -> List[Dict[str, Any]]:
        """前 N-1 期按比例舍入到币种精度，最后一期吸收尾差；非正期次顺延合并。

        算法唯一实现 = `core.schedule_generator.plan_periods`（CAP-02），
        本方法只负责把期次元数据按 `index` 回挂。
        """
        plan = plan_periods(
            gross, [period['ratio'] for period in periods],
            decimals=decimals, skip_non_positive=True)
        return [dict(periods[item['index']], amount=item['amount'],
                     ratio=item['ratio']) for item in plan]

    def _generate_mirror_schedules(self, header: Dict[str, Any]
                                   ) -> List[Dict[str, Any]]:
        """R-VI-49：红字 / 调整单按期次镜像生成带符号期次（原期次只读）。

        · 源单 = `reversal_of_invoice_id` 或 `adjustment_of_invoice_id`
        · 按源期次 `ratio_percent` 把本单带符号 gross 摊到各期，尾差归最后一期
        · `due_date` / `payment_term_line_id` 沿用源期次；负额期次 `ratio_percent` 取负
        · 源单无期次（缺付款条件 / 无回指）⇒ 不生成，audit 记
          `schedule_skip_reason='source_has_no_schedule'`
        """
        invoice_id = _int(header.get('id'))
        source_id = _int(header.get('reversal_of_invoice_id')
                         or header.get('adjustment_of_invoice_id'))
        source_rows = []
        if source_id:
            source_rows = self._rows(
                'SELECT payment_term_line_id, ratio_percent, due_date FROM {0} '
                'WHERE invoice_id = ? ORDER BY schedule_no'.format(
                    _invoice_schedule_table()),
                [source_id], _invoice_schedule_table())
        if not source_rows:
            self._audit(invoice_id, 'schedule_skip', extra={
                'schedule_skip_reason': 'source_has_no_schedule',
                'source_invoice_id': source_id or None,
            })
            return []

        gross = _dec(header.get('gross_amount'))
        decimals = self._amount_decimals(header)
        now = _now()
        allocated = Decimal('0')
        rows = []
        for index, source in enumerate(source_rows):
            ratio = _dec(source.get('ratio_percent'))
            if index < len(source_rows) - 1:
                amount = round_amount(
                    gross * ratio / Decimal('100'), decimals)
                allocated += amount
            else:
                amount = round_amount(gross - allocated, decimals)
            row = {
                'invoice_id': invoice_id,
                'schedule_no': index + 1,
                'payment_term_line_id': source.get('payment_term_line_id'),
                'ratio_percent': float(round_amount(
                    -abs(ratio) if amount < 0 else ratio, 4)),
                'due_date': source.get('due_date'),
                'amount': float(round_amount(amount, decimals)),
                'amount_applied': 0,
                'status': 'open',
                'created_at': now,
                'updated_at': now,
            }
            row['id'] = self._insert_schedule(row)
            rows.append(row)
        return rows

    def _load_payment_term(self, term_id: Any) -> Optional[Dict[str, Any]]:
        table = _payment_term_table()
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE id = ?'.format(table), [term_id], table,
            data_source=self.ds)
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _load_payment_term_lines(self, term_id: Any) -> List[Dict[str, Any]]:
        table = _payment_term_line_table()
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE payment_term_id = ? ORDER BY seq'.format(table),
            [term_id], table, data_source=self.ds)
        return self.ds.query(sql, params)

    def _insert_schedule(self, row: Dict[str, Any]) -> int:
        row = dict(row)
        row.pop('id', None)
        columns = [key for key in row if key in self._columns(_invoice_schedule_table())]
        if not columns:
            return 0
        sql = 'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            _invoice_schedule_table(), ', '.join(columns),
            ', '.join('?' * len(columns)))
        cursor = self.ds.execute(sql, [_db_value(row[c]) for c in columns])
        return _int(getattr(cursor, 'lastrowid', 0))

    # ------------------------------------------------------------------ 例外放行
    #: 例外处置允许值（与 vendor_invoice.yaml enum_values / v408 CHECK 一致，OQ-6 / OQ-10）
    EXCEPTION_DISPOSITIONS = ('return_to_supplier', 'price_adjust',
                              'partial_accept', 'hold')
    #: 超差原因前缀：命中即要求「例外责任人 + 处置码」，否则拒绝放行。
    EXCEPTION_TOLERANCE_PREFIXES = ('price_', 'qty_')

    def _is_tolerance_exception(self, line: Dict[str, Any]) -> bool:
        """该行是否为超差例外（match_exception_reason 以 price_ / qty_ 开头）。"""
        return _s(line.get('match_exception_reason')).startswith(
            self.EXCEPTION_TOLERANCE_PREFIXES)

    def override_match(self, invoice_id: Any, *, reason: str, user_name: str = 'system',
                       line_ids: Optional[List[Any]] = None,
                       exception_owner_id: Any = None,
                       exception_disposition: Any = None) -> Dict[str, Any]:
        """行级例外放行（R-VI-16）：写 override_reason 并聚合头状态为 overridden。

        §13.4 M3 / OQ-6 / OQ-10：被放行行含超差原因（price_* / qty_*）时，
        必须同时指派 exception_owner_id 与 exception_disposition，否则拒绝；
        两列的唯一写入点即本动作。
        """
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError('例外放行必须填写原因', 'VI_OVERRIDE_REASON_REQUIRED', 'reason')
        disposition = _s(exception_disposition)
        if disposition and disposition not in self.EXCEPTION_DISPOSITIONS:
            raise VendorInvoiceError(
                '例外处置码无效: {0}'.format(disposition),
                'VI_EXCEPTION_DISPOSITION_INVALID', 'exception_disposition')
        header = self._require_header(invoice_id)
        if header.get('status') not in (STATUS_DRAFT, STATUS_SUBMITTED):
            raise VendorInvoiceError(
                '当前状态不允许例外放行: {0}'.format(header.get('status')),
                'VI_STATE_INVALID', 'status')

        lines = self._load_lines(invoice_id)
        target_ids = {_int(i) for i in line_ids} if line_ids else None
        pending = []
        for line in lines:
            if target_ids is not None:
                if _int(line.get('id')) not in target_ids:
                    continue
            elif line.get('match_status') not in (
                    MATCH_EXCEPTION, MATCH_UNMATCHED, MATCH_NO_RECEIPT):
                continue
            pending.append(line)

        owner_id = _int(exception_owner_id)
        if any(self._is_tolerance_exception(line) for line in pending) \
                and not (owner_id and disposition):
            raise VendorInvoiceError(
                '超差行例外放行必须指派例外责任人并选择处置码',
                'VI_EXCEPTION_DISPOSITION_REQUIRED', 'exception_disposition')

        touched = 0
        now = _now()
        for line in pending:
            self.ds.execute(
                'UPDATE {0} SET match_status = ?, override_reason = ?, overridden_by = ?, '
                'overridden_at = ?, updated_at = ? WHERE id = ?'.format(_line_table()),
                [MATCH_OVERRIDDEN, reason, user_name, now, now, _int(line.get('id'))],
            )
            touched += 1

        sets = ['match_status = ?', 'match_matched_at = ?',
                'match_matched_by = ?', 'updated_at = ?']
        params = [MATCH_OVERRIDDEN, now, user_name, now]
        header_columns = self._columns(_header_table())
        if owner_id and 'exception_owner_id' in header_columns:
            sets.append('exception_owner_id = ?')
            params.append(owner_id)
        if disposition and 'exception_disposition' in header_columns:
            sets.append('exception_disposition = ?')
            params.append(disposition)
        params.append(_int(invoice_id))
        self.ds.execute(
            'UPDATE {0} SET {1} WHERE id = ?'.format(
                _header_table(), ', '.join(sets)),
            params,
        )
        extra = {'reason': reason,
                 'line_ids': sorted(target_ids) if target_ids else 'all'}
        if owner_id:
            extra['exception_owner_id'] = owner_id
        if disposition:
            extra['exception_disposition'] = disposition
        self._audit(invoice_id, 'override_match', user_name=user_name,
                    extra=extra)
        return {'invoice_id': _int(invoice_id), 'match_status': MATCH_OVERRIDDEN,
                'overridden_lines': touched}

    # ------------------------------------------------------------------ 重复发票
    def find_duplicate(self, supplier_account_id: Any, supplier_invoice_no: Any,
                       exclude_id: Any = None) -> Optional[Dict[str, Any]]:
        """按 supplier_account_id + 归一化供应商发票号查重（R-VI-14）。"""
        key = normalize_supplier_invoice_no(supplier_invoice_no)
        if not key or supplier_account_id is None:
            return None
        rows = self._rows(
            "SELECT id, invoice_no, supplier_invoice_no, status FROM {0} "
            "WHERE supplier_account_id = ? AND status IN ('submitted', 'posted')".format(_header_table()),
            [_int(supplier_account_id)], _header_table(),
        )
        for row in rows:
            if exclude_id is not None and _int(row.get('id')) == _int(exclude_id):
                continue
            if normalize_supplier_invoice_no(row.get('supplier_invoice_no')) == key:
                return row
        return None

    def override_duplicate(self, invoice_id: Any, *, reason: str,
                           user_name: str = 'system') -> Dict[str, Any]:
        """重复发票放行留痕（头表无列，写 audit_logs）。"""
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError('重复发票放行必须填写原因', 'VI_OVERRIDE_REASON_REQUIRED', 'reason')
        header = self._require_header(invoice_id)
        duplicate = self.find_duplicate(
            header.get('supplier_account_id'), header.get('supplier_invoice_no'),
            exclude_id=_int(invoice_id))
        logged = self._audit(
            invoice_id, 'override_duplicate', user_name=user_name,
            extra={'reason': reason, 'duplicate_of': (duplicate or {}).get('id'),
                   'supplier_invoice_no': header.get('supplier_invoice_no')})
        if not logged:
            raise VendorInvoiceError('重复发票放行留痕失败（audit_logs 不可写）', 'VI_AUDIT_FAILED')
        return {'invoice_id': _int(invoice_id), 'override_duplicate': True,
                'duplicate_of': (duplicate or {}).get('id')}

    def _has_duplicate_override(self, invoice_id: Any) -> bool:
        if not self.ds.table_exists('audit_logs'):
            return False
        rows = self._rows(
            "SELECT id FROM audit_logs WHERE object_type = 'vendor_invoice' AND object_id = ? "
            "AND action = 'override_duplicate' AND outcome = 'success' LIMIT 1",
            [str(_int(invoice_id))], 'audit_logs',
        )
        return bool(rows)

    # ------------------------------------------------------------------ 费用行 / 直录税额（W6）
    def _line_type_code(self, line_type_id: Any) -> str:
        """行类型编码（type_definitions.code）；实例级缓存，查不到返回空串。"""
        if not line_type_id:
            return ''
        key = _int(line_type_id)
        if key not in self._line_type_cache:
            row = self._one(
                'SELECT code FROM type_definitions WHERE id = ?', [key],
                'type_definitions') or {}
            self._line_type_cache[key] = _s(row.get('code'))
        return self._line_type_cache[key]

    def _is_charge_line(self, line: Dict[str, Any]) -> bool:
        """费用行判定（Spec §22.6）：freight / surcharge / discount 三类行类型。"""
        return self._line_type_code(line.get('line_type_id')) in CHARGE_LINE_TYPE_CODES

    def _resolve_tax_settings(self, header: Dict[str, Any]):
        """税模式与税额绝对容差（Spec §22.10）：四维命中 → 定义默认。"""
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
        }
        mode, tolerance = '', None
        try:
            resolver = ControlParameterResolver(self.ds)
            mode = _s(resolver.resolve('vi_tax_mode', dims))
            tolerance = resolver.resolve('vi_tax_tolerance_abs', dims)
        except Exception as exc:
            logger.warning('[vendor_invoice] resolve tax settings failed: %s', exc)
        if mode not in (TAX_MODE_LINE_DIRECT, TAX_MODE_RATE_CALC):
            mode = TAX_MODE_LINE_DIRECT
        # 默认值唯一来源 = control_parameter_defs.default_value（v264 播种）；
        # 定义缺失时按 0 严格校验，不在代码里复制政策默认值。
        return mode, (_f(tolerance) if tolerance not in (None, '') else 0.0)

    def _tax_rounding(self, line: Dict[str, Any]) -> Optional[str]:
        tax_code_id = line.get('tax_code_id')
        if not tax_code_id:
            return None
        rows = self._rows('SELECT rounding FROM tax_codes WHERE id = ?',
                          [_int(tax_code_id)], 'tax_codes')
        return _s(rows[0].get('rounding')) if rows else None

    def _line_tax_mismatch(self, header: Dict[str, Any], line: Dict[str, Any],
                           decimals: int) -> bool:
        """直录税额校验（Spec §22.2 规则 2）：|tax − R(net×r/100)| ≤ viable 容差。"""
        mode, tolerance = self._resolve_tax_settings(header)
        if mode != TAX_MODE_LINE_DIRECT or _truthy(line.get('price_includes_tax')):
            return False
        declared = line.get('tax_amount')
        rate = line.get('tax_rate_percent')
        if declared in (None, '') or rate in (None, ''):
            return False
        net = line.get('net_amount')
        if net in (None, ''):
            net = _f(line.get('qty')) * _f(line.get('unit_price'))
        expected = _round_tax(
            Decimal(str(_f(net))) * Decimal(str(_f(rate))) / Decimal('100'),
            decimals, self._tax_rounding(line))
        return abs(Decimal(str(_f(declared))) - expected) > Decimal(str(tolerance))

    def _validate_line_tax(self, header: Dict[str, Any], lines: List[Dict[str, Any]],
                           results: List[Dict[str, Any]]) -> None:
        """行级税额异常：invoice / debit_memo / adjustment 直录超容差置 exception（可 override）。

        调整行同样按「新净额 × 原税率」校验（Spec §22.5 T1 容差校验 / §22.7）。
        R-VI-46：开启 vi_po_tax_compare 时追加「发票税额 vs PO 行税率重算」比对。
        """
        if _s(header.get('document_category')) not in (
                CATEGORY_INVOICE, CATEGORY_DEBIT_MEMO, CATEGORY_ADJUSTMENT):
            return
        decimals = self._amount_decimals(header)
        for line, result in zip(lines, results):
            if result.get('match_status') == MATCH_OVERRIDDEN:
                continue
            reasons: List[str] = []
            if self._line_tax_mismatch(header, line, decimals):
                reasons.append(REASON_TAX)
            if self._po_tax_mismatch(header, line, decimals):
                reasons.append(REASON_PO_TAX)
            if not reasons:
                continue
            merged = parse_reasons(result.get('match_exception_reason')) + reasons
            result['match_status'] = MATCH_EXCEPTION
            result['match_exception_reason'] = format_reasons(merged)
            result['tax_mismatch'] = True

    def _po_tax_mismatch(self, header: Dict[str, Any], line: Dict[str, Any],
                         decimals: int) -> bool:
        """R-VI-46：expected_tax = R(行不含税金额 × PO 行税率)，偏差 > vi_tax_tolerance_abs。"""
        if not self._po_tax_compare(header):
            return False
        order_line_id = line.get('order_line_id')
        if not order_line_id:
            return False
        po_line = self._order_line(order_line_id) or {}
        rate = po_line.get('tax_rate_percent')
        if rate in (None, ''):
            return False
        declared = line.get('tax_amount')
        if declared in (None, ''):
            return False
        net = line.get('net_amount')
        if net in (None, ''):
            net = _f(line.get('qty')) * _f(line.get('unit_price'))
        expected = round_amount(
            Decimal(str(_f(net))) * Decimal(str(_f(rate))) / Decimal('100'), decimals)
        _, tolerance = self._resolve_tax_settings(header)
        return abs(Decimal(str(_f(declared))) - expected) > Decimal(str(tolerance))

    def _po_tax_compare(self, header: Dict[str, Any]) -> bool:
        """R-VI-46 开关解析（布尔参数不能用 _f 归一，否则 'true' → 0）。"""
        dims = {
            'org_id': header.get('org_id') or 0,
            'document_type_id': header.get('document_type_id') or 0,
            'line_type_id': 0,
            'item_group_id': 0,
        }
        try:
            value = ControlParameterResolver(self.ds).resolve('vi_po_tax_compare', dims)
        except Exception as exc:
            logger.warning('[vendor_invoice] resolve vi_po_tax_compare failed: %s', exc)
            return False
        return _truthy(value)

    def _charge_line_type_ids(self) -> List[int]:
        codes = sorted(CHARGE_LINE_TYPE_CODES)
        rows = self._rows(
            'SELECT id FROM type_definitions WHERE code IN ({0})'.format(
                ','.join('?' * len(codes))), codes, 'type_definitions')
        return [_int(row.get('id')) for row in rows
                if row.get('id') not in (None, '')]

    def _line_order_id(self, line: Dict[str, Any]) -> Optional[int]:
        """非费用行 → 采购订单 id（order_line → schedule → receipt 三级兜底）。"""
        order_line_id = line.get('order_line_id')
        if not order_line_id:
            schedule_id = line.get('schedule_id')
            if schedule_id:
                order_line_id = (self._schedule(schedule_id) or {}).get('line_id')
            if not order_line_id and line.get('receipt_line_id'):
                receipt = self._receipt_line(line.get('receipt_line_id')) or {}
                order_line_id = receipt.get('order_line_id')
                if not order_line_id and receipt.get('schedule_id'):
                    order_line_id = (self._schedule(receipt.get('schedule_id'))
                                     or {}).get('line_id')
        if not order_line_id:
            return None
        order_id = (self._order_line(order_line_id) or {}).get('order_id')
        return _int(order_id) if order_id not in (None, '') else None

    def _posted_charge_total(self, order_id: int) -> float:
        """R-VI-41：同一 PO 已过账发票（含反向红字贷项）的费用行净额合计。"""
        type_ids = self._charge_line_type_ids()
        if not type_ids or not order_id:
            return 0.0
        placeholders = ','.join('?' * len(type_ids))
        sql = (
            'SELECT COALESCE(SUM(l.net_amount), 0) AS total '
            'FROM {0} l JOIN {1} h ON h.id = l.invoice_id '
            "WHERE h.status IN ('posted', 'reversed') "
            "AND h.document_category IN ('invoice', 'credit_memo') "
            'AND l.line_type_id IN ({2}) '
            'AND EXISTS (SELECT 1 FROM {0} g WHERE g.invoice_id = h.id '
            'AND g.order_line_id IN (SELECT id FROM {3} WHERE order_id = ?))'.format(
                _line_table(), _header_table(), placeholders, _order_line_table()))
        params = list(type_ids) + [_int(order_id)]
        line_clause, line_params = tenant_condition(
            _line_table(), self.ds, column_prefix='l.')
        header_clause, header_params = tenant_condition(
            _header_table(), self.ds, column_prefix='h.')
        for clause in (line_clause, header_clause):
            if clause:
                sql += ' AND ' + clause
        params.extend(line_params + header_params)
        rows = self._rows(sql, params) or []
        return _f(rows[0].get('total')) if rows else 0.0

    def _mark_charge_exception(self, lines: List[Dict[str, Any]],
                               results: List[Dict[str, Any]], reason: str) -> None:
        """费用行例外（R-VI-41/42）：行级标记，已 override 的行不覆盖。"""
        for line, result in zip(lines, results):
            if not self._is_charge_line(line):
                continue
            if result.get('match_status') == MATCH_OVERRIDDEN:
                continue
            merged = parse_reasons(result.get('match_exception_reason')) + [reason]
            result['match_status'] = MATCH_EXCEPTION
            result['match_exception_reason'] = format_reasons(merged)

    def _validate_charge_reconciliation(self, header: Dict[str, Any],
                                        lines: List[Dict[str, Any]],
                                        results: List[Dict[str, Any]]) -> str:
        """费用行合计 vs PO 头附加费 / 折扣（Spec §22.6 / §24 R-VI-39~42）。

        · R-VI-39：费用发票的非费用行锚定 PO 必须唯一；多 PO 且费用非 0 → 硬错；
        · R-VI-40：target = header_surcharge_amount + header_discount_amount（折扣负值存储），
          禁止「附加费非 0 就不看折扣」的回退；超 vi_freight_tolerance_abs 返回异常码；
        · R-VI-41：同一 PO 已过账费用合计超上限 → 行例外 VI_CHARGE_EXHAUSTED（可 override）；
        · R-VI-42：无 PO 锚点的费用发票合计非 0 → 行例外 VI_CHARGE_UNANCHORED（可 override）。
        """
        if _s(header.get('document_category')) != CATEGORY_INVOICE:
            return ''
        charge_lines = [line for line in lines if self._is_charge_line(line)]
        if not charge_lines:
            return ''
        tolerance = self.resolve_param(
            'vi_freight_tolerance_abs', default=0.0,
            org_id=header.get('org_id'), document_type_id=header.get('document_type_id'),
            supplier_account_id=header.get('supplier_account_id'))
        total = sum(_f(line.get('net_amount')) for line in charge_lines)
        order_ids: List[int] = []
        for line in lines:
            if self._is_charge_line(line):
                continue
            order_id = self._line_order_id(line)
            if order_id and order_id not in order_ids:
                order_ids.append(order_id)
        if not order_ids:
            if abs(total) > tolerance + EPS:
                self._mark_charge_exception(
                    lines, results, REASON_CHARGE_UNANCHORED)
            return ''
        targets: Dict[int, float] = {}
        for order_id in order_ids:
            order = self._one(
                'SELECT header_surcharge_amount, header_discount_amount '
                'FROM {0} WHERE id = ?'.format(_order_table()), [_int(order_id)],
                _order_table()) or {}
            targets[order_id] = (_f(order.get('header_surcharge_amount'))
                                 + _f(order.get('header_discount_amount')))
        if len(order_ids) > 1:
            if abs(total) > tolerance + EPS or \
                    any(abs(value) > tolerance + EPS for value in targets.values()):
                raise VendorInvoiceError(
                    '费用行无法归属到多张采购订单（{0} 张），请按 PO 拆票'.format(
                        len(order_ids)), ERR_CHARGE_MULTI_PO, 'line_type_id')
            return ''
        order_id = order_ids[0]
        target = targets[order_id]
        if abs(total - target) > tolerance + EPS:
            logger.info('[vendor_invoice] charge lines %s vs PO header %s over tolerance %s',
                        total, target, tolerance)
            return REASON_FREIGHT
        used = self._posted_charge_total(order_id)
        if abs(used + total) > abs(target) + tolerance + EPS:
            logger.info('[vendor_invoice] charge lines exhausted: used %s + current %s > %s',
                        used, total, abs(target))
            self._mark_charge_exception(lines, results, REASON_CHARGE_EXHAUSTED)
        return ''

    # ------------------------------------------------------------------ 校验
    def _validate_anchors(self, lines: List[Dict[str, Any]]) -> None:
        """R-VI-2：schedule / receipt_line / shipment_line / settlement_line /
        invoice_line / return_line 锚点至多一个。"""
        for line in lines:
            anchors = [line.get(k) for k in ANCHOR_FIELDS]
            if len([a for a in anchors if a]) > 1:
                # 允许「订单计划行 + 一个数量锚点」并存（gr_based / shipment_based 追踪），
                # 但两个数量锚点、或冲销锚点混用禁止。
                schedule_id = bool(line.get('schedule_id'))
                quantity_anchors = [bool(line.get(k))
                                    for k in QUANTITY_ANCHOR_FIELDS]
                others = bool(line.get('invoice_line_id')) or bool(line.get('return_line_id'))
                allowed_pair = (schedule_id and sum(quantity_anchors) == 1 and not others)
                if not allowed_pair:
                    raise VendorInvoiceError(
                        '行 {0} 匹配锚点互斥'.format(line.get('line_no')), 'VI_ANCHOR_CONFLICT', 'anchor')
            # Spec §22.6：费用行不挂数量锚点（订单排程 / 收货行 / 发运行 / 结算行）
            if self._is_charge_line(line) and any(
                    line.get(spec.field) for spec in ANCHOR_SPECS):
                raise VendorInvoiceError(
                    '费用行 {0} 不得挂采购订单 / 收货 / 发运 / 结算锚点'.format(line.get('line_no')),
                    'VI_ANCHOR_CONFLICT', 'anchor')

    def _source_kind(self, line: Dict[str, Any]) -> str:
        for spec in ANCHOR_SPECS:
            if line.get(spec.field):
                return spec.source_bo
        if line.get('invoice_line_id'):
            return 'invoice_line'
        if line.get('return_line_id'):
            return 'return_line'
        return 'manual'

    def _line_source_policy(self) -> Dict[str, Any]:
        """读取 YAML `line_source_policy`（元数据单一事实源，Spec §4.3）。"""
        from meta.core.yaml_loader import (
            get_meta_object,
            get_yaml_schema_dir,
            register_from_directory,
        )

        meta = get_meta_object(SCOPE_BO)
        if meta is None:
            try:
                register_from_directory(get_yaml_schema_dir())
            except Exception:  # pragma: no cover - 元数据损坏属部署故障
                logger.exception('加载 %s 元数据失败，行来源策略未启用', SCOPE_BO)
            meta = get_meta_object(SCOPE_BO)
        raw = dict(getattr(meta, 'line_source_policy', None) or {}) if meta else {}
        return {
            str(category): {str(kind) for kind in (kinds or [])}
            for category, kinds in raw.items()
        }

    def _validate_source_policy(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        allowed = self._line_source_policy().get(category)
        if allowed is None:
            raise VendorInvoiceError('未知单据类别: {0}'.format(category), 'VI_SOURCE_POLICY', 'document_category')
        for line in lines:
            kind = self._source_kind(line)
            if line.get('schedule_id') and line.get('receipt_line_id'):
                kinds = {'purchase_order_schedule', 'receipt_line'}
            else:
                kinds = {kind}
            if not kinds.issubset(allowed):
                raise VendorInvoiceError(
                    '行 {0} 来源 {1} 不被 {2} 允许（允许: {3}）'.format(
                        line.get('line_no'), ','.join(sorted(kinds)), category, ','.join(sorted(allowed))),
                    'VI_SOURCE_POLICY', 'line_source_policy')

    def _validate_price_source_consistency(self, header: Dict[str, Any],
                                           normalized: List[Dict[str, Any]],
                                           results: List[Dict[str, Any]]) -> None:
        """R-VI-27：同一单据内 po / manual 价格来源混用 → 未放通行置异常。

        调整单整单 price_source=adjustment，不参与混用判定。
        已 override 的行保留人工放行结论，不降级（与 post 内重算口径一致）。
        """
        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        if category == CATEGORY_ADJUSTMENT:
            return
        # 费用行不参与价格来源混用判定（Spec §22.6：无 PO 锚点 → manual）
        priced = [line for line in normalized if not self._is_charge_line(line)]
        sources = {_s(line.get('price_source')) for line in priced} - {''}
        if not ({PRICE_SOURCE_PO, PRICE_SOURCE_MANUAL} <= sources):
            return
        for line, result in zip(normalized, results):
            if self._is_charge_line(line):
                continue
            if result.get('match_status') == MATCH_OVERRIDDEN:
                continue
            result['match_status'] = MATCH_EXCEPTION
            result['match_exception_reason'] = REASON_PRICE_SOURCE_INCONSISTENT

    def _validate_direction(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-17：一次匹配只能同 direction（贷项行方向必须与头相反）。

        借项单（debit_memo）按原发票行补收，方向与原票一致，不适用本规则。
        """
        if _s(header.get('document_category')) in (CATEGORY_DEBIT_MEMO, CATEGORY_ADJUSTMENT):
            return
        header_direction = _int(header.get('direction')) or 1
        for line in lines:
            if line.get('invoice_line_id'):
                original = self._load_line(line.get('invoice_line_id'))
                if original:
                    original_header = self._one(
                        'SELECT direction, document_category FROM {0} WHERE id = ?'.format(_header_table()),
                        [_int(original.get('invoice_id'))], _header_table())
                    if original_header and _int(original_header.get('direction')) == header_direction:
                        raise VendorInvoiceError(
                            '核销行方向必须与头方向相反（R-VI-17）', 'VI_DIRECTION_INVALID', 'direction')

    def _validate_currency(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-4 / R-VI-8：头币种 = 来源 PO 币种；行币种为空或等于头币种。"""
        header_currency = header.get('currency_id')
        if not header_currency:
            raise VendorInvoiceError('发票币种必填', 'VI_CURRENCY_REQUIRED', 'currency_id')
        for line in lines:
            if line.get('currency_id') and _int(line.get('currency_id')) != _int(header_currency):
                raise VendorInvoiceError(
                    '行 {0} 币种与头不一致'.format(line.get('line_no')), 'VI_CURRENCY_MISMATCH', 'currency_id')
            schedule_id = line.get('schedule_id')
            if not schedule_id:
                continue
            schedule = self._schedule(schedule_id) or {}
            order = self._order(schedule.get('order_id')) if schedule.get('order_id') else None
            if order and order.get('currency_id') and _int(order.get('currency_id')) != _int(header_currency):
                raise VendorInvoiceError(
                    '发票币种必须等于采购订单币种', 'VI_CURRENCY_MISMATCH', 'currency_id')

    def _validate_exchange_rate(self, header: Dict[str, Any]) -> float:
        """R-VI-53：外币必须填写 > 0 汇率；本位币归一为 1。

        币种真源 = currencies.code（跨 BO 查询，规则引擎无跨 BO metric，
        故按 §25.11 判据落 L3 代码）。币种行缺失按平台默认本位币兜底。
        """
        rows = self._rows(
            'SELECT code FROM currencies WHERE id = ?', [_int(header.get('currency_id'))],
            'currencies')
        code = (_s(rows[0].get('code')).upper() if rows else '') or BASE_CURRENCY_CODE
        rate = header.get('exchange_rate')
        if code == BASE_CURRENCY_CODE:
            if _blank(rate) or abs(_f(rate) - 1.0) > EPS:
                self.ds.execute(
                    'UPDATE {0} SET exchange_rate = 1, updated_at = ? WHERE id = ?'.format(
                        _header_table()),
                    [_now(), _int(header.get('id'))],
                )
                header['exchange_rate'] = 1.0
            return 1.0
        if _blank(rate) or _f(rate) <= 0:
            raise VendorInvoiceError(
                '外币发票（{0}）必须填写大于 0 的汇率'.format(code),
                ERR_EXCHANGE_RATE_REQUIRED, 'exchange_rate')
        return _f(rate)

    def _validate_return_credit_limit(self, header: Dict[str, Any],
                                      lines: List[Dict[str, Any]]) -> None:
        """R-VI-51：退货贷项按 return_line 锚点累计，不得超过退货行未贷金额。

        amount_open 唯一来源 = v_vendor_return_open_amount（W11-2 / v273），
        只累计已过账贷项，故本单在提交 / 过账前置校验时不会被自身计入。
        """
        if _s(header.get('document_category')) != CATEGORY_CREDIT_MEMO:
            return
        credited: Dict[int, float] = {}
        for line in lines:
            return_line_id = _int(line.get('return_line_id'))
            if return_line_id <= 0:
                continue
            credited[return_line_id] = (
                credited.get(return_line_id, 0.0) + abs(_f(line.get('net_amount'))))
        for return_line_id, amount in credited.items():
            row = self._one(
                'SELECT amount_open FROM v_vendor_return_open_amount '
                'WHERE return_line_id = ?', [return_line_id])
            if not row:
                raise VendorInvoiceError(
                    '退货行不存在或不是已过账的退货收货行: {0}'.format(return_line_id),
                    ERR_RETURN_LINE_INVALID, 'return_line_id')
            amount_open = _f(row.get('amount_open'))
            if amount > amount_open + EPS:
                raise VendorInvoiceError(
                    '退货行 {0} 贷项金额 {1:.4f} 超过未贷余量 {2:.4f}'.format(
                        return_line_id, amount, amount_open),
                    ERR_RETURN_EXCEEDED, 'net_amount')

    def _validate_supplier(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-13：供应商一致性（头快照 vs 来源 PO）。"""
        if not header.get('supplier_account_id'):
            raise VendorInvoiceError('供应商必填', 'VI_SUPPLIER_REQUIRED', 'supplier_account_id')
        for line in lines:
            schedule_id = line.get('schedule_id')
            if not schedule_id:
                continue
            schedule = self._schedule(schedule_id) or {}
            order = self._order(schedule.get('order_id')) if schedule.get('order_id') else None
            if not order:
                continue
            order_account = order.get('supplier_account_id')
            order_party = order.get('supplier_party_id')
            if order_account and _int(order_account) != _int(header.get('supplier_account_id')):
                raise VendorInvoiceError(
                    '供应商与采购订单不一致', 'VI_SUPPLIER_MISMATCH', 'supplier_account_id')
            if order_party and _int(order_party) != _int(header.get('supplier_party_id')):
                raise VendorInvoiceError(
                    '供应商主体与采购订单不一致', 'VI_SUPPLIER_MISMATCH', 'supplier_party_id')

    def _validate_amounts(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        """R-VI-7：头金额 = Σ 行金额；行 gross = net + tax。"""
        rounding_tolerance = self.resolve_param('vi_rounding_tolerance_abs', default=0.01)
        amount_tolerance = self.resolve_param(
            'vi_amount_tolerance_abs',
            org_id=header.get('org_id'), document_type_id=header.get('document_type_id'),
            supplier_account_id=header.get('supplier_account_id'),
            default=0.0)

        net_sum = tax_sum = gross_sum = 0.0
        for line in lines:
            net = _f(line.get('net_amount'))
            tax = _f(line.get('tax_amount'))
            gross = _f(line.get('gross_amount'))
            if abs(gross - (net + tax)) > max(rounding_tolerance, EPS):
                raise VendorInvoiceError(
                    '行 {0} 金额不自洽: gross != net + tax'.format(line.get('line_no')),
                    'VI_LINE_AMOUNT_MISMATCH', 'gross_amount')
            net_sum += net
            tax_sum += tax
            gross_sum += gross

        if abs(_f(header.get('net_amount')) - net_sum) > max(amount_tolerance, EPS):
            raise VendorInvoiceError('头净额 != 行净额合计', 'VI_AMOUNT_MISMATCH', 'net_amount')
        if abs(_f(header.get('tax_amount')) - tax_sum) > max(amount_tolerance, EPS):
            raise VendorInvoiceError('头税额 != 行税额合计', 'VI_AMOUNT_MISMATCH', 'tax_amount')
        if abs(_f(header.get('gross_amount')) - gross_sum) > max(amount_tolerance, EPS):
            raise VendorInvoiceError('头价税合计 != 行价税合计合计', 'VI_AMOUNT_MISMATCH', 'gross_amount')

    # ------------------------------------------------------------------ 行匹配
    def _assert_uom_consistent(self, line: Dict[str, Any], source_uom: Any) -> None:
        """R-VI-43：行单位必须等于源单单位（禁止静默覆盖 / 自动换算）。

        源单 uom 为空时以发票行值为准（历史数据兜底）。
        """
        line_uom = line.get('uom_id')
        if _blank(line_uom) or _blank(source_uom):
            return
        if _int(line_uom) != _int(source_uom):
            raise VendorInvoiceError(
                '行 {0} 单位 {1} 与源单单位 {2} 不一致，请按源单单位开票'.format(
                    line.get('line_no'), line_uom, source_uom),
                ERR_UOM, 'uom_id')

    def _normalize_line_anchors(self, header: Dict[str, Any], line: Dict[str, Any]) -> Dict[str, Any]:
        """R-VI-3：按锚点回填 order_line_id / item / uom / po_unit_price 快照。"""
        result = dict(line)
        schedule_id = result.get('schedule_id')
        if schedule_id:
            schedule = self._schedule(schedule_id) or {}
            order_line_id = result.get('order_line_id') or schedule.get('line_id')
            if order_line_id:
                result['order_line_id'] = order_line_id
                po_line = self._order_line(order_line_id) or {}
                # R-VI-3 / §22.8.3：快照一律以源单为准，禁止信任行入参
                result['item_id'] = po_line.get('item_id') or result.get('item_id')
                self._assert_uom_consistent(result, po_line.get('uom_id'))
                result['uom_id'] = po_line.get('uom_id') or result.get('uom_id')
                if po_line.get('unit_price') is not None:
                    result['po_unit_price'] = po_line.get('unit_price')
                if not result.get('line_type_id'):
                    result['line_type_id'] = po_line.get('line_type_id')
        receipt_line_id = result.get('receipt_line_id')
        if receipt_line_id:
            # 委外收货行不在 receipt_lines，回退按 delivery_lines 解析（GAP-02）
            receipt = self._receipt_line(receipt_line_id)
            if not receipt:
                receipt = self._subcontract_delivery_line(receipt_line_id)
            receipt = receipt or {}
            if not result.get('schedule_id') and receipt.get('schedule_id'):
                result['schedule_id'] = receipt.get('schedule_id')
            if not result.get('order_line_id') and receipt.get('order_line_id'):
                result['order_line_id'] = receipt.get('order_line_id')
            result['item_id'] = receipt.get('item_id') or result.get('item_id')
            self._assert_uom_consistent(result, receipt.get('uom_id'))
            result['uom_id'] = receipt.get('uom_id') or result.get('uom_id')
            # gr_based 快照：收货行回填 order_line_id 后仍需取 PO 单价做价格容差比对
            order_line_id = result.get('order_line_id')
            if order_line_id:
                po_line = self._order_line(order_line_id) or {}
                if po_line.get('unit_price') is not None:
                    result['po_unit_price'] = po_line.get('unit_price')
                if not result.get('line_type_id'):
                    result['line_type_id'] = po_line.get('line_type_id')
        settlement_line_id = result.get('consignment_settlement_line_id')
        if settlement_line_id:
            consumption = self._consignment_consumption_line(settlement_line_id) or {}
            if result.get('item_id') in (None, ''):
                result['item_id'] = consumption.get('item_id')
            if result.get('uom_id') in (None, ''):
                result['uom_id'] = consumption.get('uom_id')
            if consumption.get('unit_price') is not None:
                result['po_unit_price'] = consumption.get('unit_price')
        if result.get('item_group_id') in (None, ''):
            result['item_group_id'] = self._item_group_id(result.get('item_id'))
        return self._price_snapshot(header, result)

    def _price_snapshot(self, header: Dict[str, Any],
                        line: Dict[str, Any]) -> Dict[str, Any]:
        """R-VI-27：按锚点快照行价格来源（po / manual / adjustment）。

        · 有 PO 锚（order_line_id + PO 单价）→ po，并记录 po_id / 计划行 / PO 单价；
        · 无 PO 锚 → manual；
        · 调整行（已落库 price_source=adjustment）不覆盖，保留原快照；
        · 历史行（price_source 为空）按锚点近似回填（与 v262 口径一致）。
        空值写 None，不写空串。
        """
        existing = _s(line.get('price_source')).lower()
        if existing == PRICE_SOURCE_ADJUSTMENT:
            return line
        order_line_id = line.get('order_line_id')
        po_price = line.get('po_unit_price')
        trace: Dict[str, Any] = {}
        if order_line_id not in (None, '') and po_price not in (None, ''):
            source = PRICE_SOURCE_PO
            po_line = self._order_line(order_line_id) or {}
            trace = {
                'po_id': _int(po_line.get('order_id')) if po_line.get('order_id') else None,
                'order_line_id': _int(order_line_id),
                'schedule_id': _int(line.get('schedule_id')) if line.get('schedule_id') else None,
                'po_unit_price': float(_f(po_price)),
                'price_source': source,
                'snapshot_at': _now(),
            }
        else:
            source = PRICE_SOURCE_MANUAL
            trace = {'price_source': source, 'snapshot_at': _now()}
        line['price_source'] = source
        line['price_trace'] = json.dumps(trace, ensure_ascii=False, sort_keys=True)
        return line

    def _item_group_id(self, item_id: Any) -> Optional[int]:
        """§22.8.3：item_group_id 由物料反查（四维容差维度，不允许为空锚）。"""
        if item_id in (None, ''):
            return None
        try:
            rows = self.ds.query(
                'SELECT item_group_id FROM items WHERE id = ?', [_int(item_id)])
        except Exception as exc:
            logger.debug('[vendor_invoice] 反查 item_group_id 失败: %s', exc)
            return None
        return rows[0].get('item_group_id') if rows else None

    @staticmethod
    def _line_result(line: Dict[str, Any], *, open_qty: float = 0.0,
                     qty_over: Optional[float] = None,
                     price_diff_amount: Optional[float] = None,
                     price_diff_percent: Optional[float] = None,
                     status: str = MATCH_MATCHED,
                     reasons: Optional[List[str]] = None) -> Dict[str, Any]:
        """匹配结果统一构造（字段契约唯一实现，避免多处同构返回漂移）。"""
        overridden = status == MATCH_OVERRIDDEN
        return {
            'id': line.get('id'),
            'line_no': line.get('line_no'),
            'schedule_id': line.get('schedule_id'),
            'order_line_id': line.get('order_line_id'),
            'receipt_line_id': line.get('receipt_line_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'po_unit_price': line.get('po_unit_price'),
            'price_source': line.get('price_source'),
            'price_trace': line.get('price_trace'),
            'qty': _f(line.get('qty')),
            'open_qty': open_qty,
            'qty_over_receipt': qty_over,
            'price_diff_amount': price_diff_amount,
            'price_diff_percent': price_diff_percent,
            'match_status': status,
            'match_exception_reason':
                None if overridden else format_reasons(reasons or []),
            'override_reason': line.get('override_reason') if overridden else None,
            'overridden_by': line.get('overridden_by') if overridden else None,
            'overridden_at': line.get('overridden_at') if overridden else None,
        }

    def _check_open_qty(self, line: Dict[str, Any], spec: AnchorSpec,
                        anchor_id: Any, qty: float, overridden_now: bool,
                        reasons: List[str], dims: Dict[str, Any]) -> float:
        """数量容差统一校验（R-VI-47）：返回可开票余量。

        超容差硬拦 `VI_QTY_EXCEEDED`（override 后放行）；仅超余量记
        `spec.over_reason`，由状态裁决决定 exception。
        """
        open_qty = self._open_qty_for(spec, anchor_id)
        _, allowed = self._allowed_bounds(open_qty, spec.tolerance_code, **dims)
        # R-VI-47：数量容差只校验上界（不支持 lower/both，避免少开票被误拦）
        allowed = open_qty if allowed is None else allowed
        if not overridden_now:
            reason = first(evaluate([quantity_check(
                'VI_QTY_EXCEEDED',
                '行 {0} 开票数量 {1} 超过可开票余量 {2} + 容差'.format(
                    line.get('line_no'), qty, open_qty),
                qty, allowed, tolerance=EPS, field='qty')]))
            if reason:
                raise VendorInvoiceError(reason['message'], reason['code'],
                                         reason['field'])
        if qty > open_qty + EPS:
            reasons.append(spec.over_reason)
        return open_qty

    def _match_line(self, header: Dict[str, Any], line: Dict[str, Any]) -> Dict[str, Any]:
        mode = self._resolve_match_mode(header)
        # 服务行且不要求服务验收 → 2-way：以订单计划行余量为锚，不等验收单
        if mode == MODE_GR_BASED and self._service_two_way(line):
            mode = MODE_PO_BASED
        pricing = self._resolve_match_pricing_mode(header)
        dims = {
            'org_id': header.get('org_id'),
            'document_type_id': header.get('document_type_id'),
            'line_type_id': line.get('line_type_id'),
            'item_group_id': line.get('item_group_id'),
            # §13.4 M3：供应商级容差覆盖（resolve_param 内前置命中）
            'supplier_account_id': header.get('supplier_account_id'),
        }
        qty = _f(line.get('qty'))
        reasons: List[str] = []
        open_qty = 0.0
        override_reason = line.get('override_reason')
        overridden_by = line.get('overridden_by')
        overridden_at = line.get('overridden_at')
        overridden_now = line.get('match_status') == MATCH_OVERRIDDEN and bool(override_reason)

        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        if self._is_charge_line(line):
            # Spec §22.6：费用行不参与数量 / 价格匹配，只参与头金额与税额校验；
            # 无数量锚点 → qty_over_receipt 恒为 0（豁免收货量核对）。
            return self._line_result(
                line, open_qty=qty, qty_over=0.0,
                status=MATCH_OVERRIDDEN if overridden_now else MATCH_MATCHED)
        if category in (CATEGORY_CREDIT_MEMO, CATEGORY_DEBIT_MEMO,
                        CATEGORY_CANCELLATION, CATEGORY_ADJUSTMENT):
            # 冲销 / 补收类单据按原发票行核销，不做量价匹配；
            # 红字可用量在写边时由 _red_available 兜底，避免超冲。
            return self._line_result(line, open_qty=qty, status=MATCH_MATCHED)

        # 工序委外（GAP-02 / R-OS-09）：按委外结算口径核量核价，
        # 不进入标准 PO/GR 三单匹配分支（委外收货不在 receipt_lines）。
        subcontract_line = self._subcontract_po_line(line.get('order_line_id'))
        if subcontract_line:
            return self._match_subcontract_line(
                header, line, subcontract_line, pricing, dims, qty,
                overridden_now, override_reason, overridden_by, overridden_at)

        no_receipt = False
        if mode == MODE_CONSIGNMENT_BASED:
            settlement_line_id = line.get('consignment_settlement_line_id')
            if not settlement_line_id:
                raise VendorInvoiceError(
                    '按寄售结算匹配需要结算行锚点（行 {0}）'.format(line.get('line_no')),
                    CONSIGN_ANCHOR_INVALID, 'consignment_settlement_line_id')
            settlement_line = self._consignment_settlement_line(settlement_line_id)
            if not settlement_line:
                raise VendorInvoiceError(
                    '寄售结算行不存在: {0}'.format(settlement_line_id),
                    CONSIGN_SETTLEMENT_INVALID, 'consignment_settlement_line_id')
            settlement = self._consignment_settlement(
                settlement_line.get('settlement_id')) or {}
            if _s(settlement.get('status')) != 'issued':
                raise VendorInvoiceError(
                    '寄售结算单未发布（status={0}），不能开票'.format(
                        _s(settlement.get('status')) or '-'),
                    CONSIGN_SETTLEMENT_INVALID, 'consignment_settlement_line_id')
            if _int(settlement.get('supplier_party_id')) != \
                    _int(header.get('supplier_party_id')):
                raise VendorInvoiceError(
                    '寄售结算单供应商与发票供应商不一致',
                    CONSIGN_OWNER_MISMATCH, 'supplier_party_id')
            consumption = self._consignment_consumption_line(settlement_line_id) or {}
            if line.get('item_id') and _int(consumption.get('item_id')) != \
                    _int(line.get('item_id')):
                raise VendorInvoiceError(
                    '结算行物料与发票行不一致（行 {0}）'.format(line.get('line_no')),
                    'VI_ITEM_MISMATCH', 'item_id')
            if line.get('uom_id') and _int(consumption.get('uom_id')) != \
                    _int(line.get('uom_id')):
                raise VendorInvoiceError(
                    '结算行单位与发票行不一致（行 {0}）'.format(line.get('line_no')),
                    ERR_UOM, 'uom_id')
            open_qty = self._check_open_qty(
                line, MODE_ANCHOR_SPECS[MODE_CONSIGNMENT_BASED],
                settlement_line_id, qty, overridden_now, reasons, dims)
            # 价格基线 = 消耗时点快照的协议价（D4：结算不重新取价）
            line = dict(line)
            line['po_unit_price'] = consumption.get('unit_price')
        elif mode == MODE_SHIPMENT_BASED:
            shipment_line_id = line.get('shipment_line_id')
            if not shipment_line_id:
                # 与 gr_based 同构：无发运锚点 → 行例外 no_receipt（可 override）
                no_receipt = True
                reasons.append(REASON_NO_RECEIPT)
            else:
                open_qty = self._check_open_qty(
                    line, MODE_ANCHOR_SPECS[MODE_SHIPMENT_BASED],
                    shipment_line_id, qty, overridden_now, reasons, dims)
        elif mode == MODE_PO_BASED:
            schedule_id = line.get('schedule_id')
            if not schedule_id:
                raise VendorInvoiceError(
                    '按订单匹配需要订单计划行锚点（行 {0}）'.format(line.get('line_no')),
                    'VI_ANCHOR_REQUIRED', 'schedule_id')
            open_qty = self._check_open_qty(
                line, MODE_ANCHOR_SPECS[MODE_PO_BASED], schedule_id,
                qty, overridden_now, reasons, dims)
        else:
            receipt_line_id = line.get('receipt_line_id')
            if not receipt_line_id:
                # R-VI-45：gr_based 无收货锚点 → 行例外 no_receipt（可 override），
                # 兼容「先开票后收货」；不做 VI_ANCHOR_REQUIRED 硬拦。
                no_receipt = True
                reasons.append(REASON_NO_RECEIPT)
            else:
                receipt = self._receipt_line(receipt_line_id) or {}
                receipt_schedule = receipt.get('schedule_id')
                if line.get('schedule_id') and receipt_schedule and \
                        _int(line.get('schedule_id')) != _int(receipt_schedule):
                    raise VendorInvoiceError(
                        '收货行与发票行计划行不一致', 'VI_RECEIPT_SCHEDULE_MISMATCH', 'schedule_id')
                open_qty = self._check_open_qty(
                    line, MODE_ANCHOR_SPECS[MODE_GR_BASED], receipt_line_id,
                    qty, overridden_now, reasons, dims)

        qty_over = max(qty - open_qty, 0.0)

        # 价格比较一律用 22.2 归一后的不含税单价（含税价倒算走金额内核）
        unit_price = self._net_unit_price(header, line)
        po_price = line.get('po_unit_price')
        price_diff_amount = None
        price_diff_percent = None
        if po_price is not None:
            po_price = _f(po_price)
            decimals = self._amount_decimals(header)
            price_diff_amount = float(round_amount(
                (unit_price - po_price) * qty, decimals))
            if po_price > 0:
                price_diff_percent = float(round_amount(
                    (unit_price - po_price) / po_price * 100.0, 4))
                if pricing == PRICING_PO_PRICE:
                    # R-VI-47：方向由 tolerance_direction 决定（默认 upper，仅拦高于 PO 价）
                    lower, upper = self._allowed_bounds(
                        po_price, 'vi_price_tolerance', **dims)
                    if upper is not None and unit_price > upper + EPS:
                        reasons.append(REASON_PRICE)
                    if lower is not None and unit_price < lower - EPS:
                        reasons.append(REASON_PRICE_UNDER)

        if pricing == PRICING_RECEIPT_PRICE:
            raise VendorInvoiceError(
                '暂不支持按收货价定价（receipt_price），请使用 po_price 或 manual',
                'VI_PRICING_MODE_UNSUPPORTED', 'match_pricing_mode')
        if pricing == PRICING_MANUAL:
            # 手工定价：不自动校验，必须 override 才能过账
            if overridden_now:
                status = MATCH_OVERRIDDEN
            elif no_receipt:
                status = MATCH_NO_RECEIPT
            else:
                status = MATCH_UNMATCHED
                reasons = reasons or [REASON_MANUAL_PRICING]
        elif overridden_now:
            # 保留历史放行结论（post 内重算不覆盖人工 override）
            status = MATCH_OVERRIDDEN
        elif no_receipt:
            status = MATCH_NO_RECEIPT
        else:
            status = MATCH_EXCEPTION if reasons else MATCH_MATCHED

        return self._line_result(
            line, open_qty=open_qty,
            qty_over=qty_over if mode in (MODE_GR_BASED, MODE_SHIPMENT_BASED) else None,
            price_diff_amount=price_diff_amount,
            price_diff_percent=price_diff_percent,
            status=status, reasons=reasons)

    def _match_subcontract_line(self, header: Dict[str, Any],
                                line: Dict[str, Any],
                                po_line: Dict[str, Any],
                                pricing: str, dims: Dict[str, Any],
                                qty: float, overridden_now: bool,
                                override_reason: Any, overridden_by: Any,
                                overridden_at: Any) -> Dict[str, Any]:
        """工序委外行匹配（GAP-02 / R-OS-09）。

        · 数量：≤ 该收货行可结算量（`resolve_settlement`，含 R-OS-18 检验终态
          门禁与 R-OS-26 拒收倒冲门禁），超出抛 `OS_SETTLE_QTY_EXCEEDED`；
        · 价格：缺陷档（`settle_defect != good`）单价必须等于档位价，否则抛
          `OS_PRICE_MISMATCH`；good 档沿用 PO 价格容差。
        """
        from meta.services.subcontract_service import (
            SubcontractError,
            SubcontractService,
        )
        receipt_line_id = line.get('receipt_line_id')
        if not receipt_line_id:
            raise VendorInvoiceError(
                '委外结算行缺少收货行锚点（行 {0}）'.format(line.get('line_no')),
                'OS_SETTLE_ANCHOR_INVALID', 'receipt_line_id')
        service = SubcontractService(self.ds)
        try:
            settlement = service.resolve_settlement(receipt_line_id)
        except SubcontractError as exc:
            raise VendorInvoiceError(exc.message, exc.rule, 'receipt_line_id')
        if not settlement.get('settleable'):
            raise VendorInvoiceError(
                '收货行当前处置不可结算（行 {0}）'.format(line.get('line_no')),
                'OS_SETTLE_NOT_ALLOWED', 'qty')
        defect = _s(settlement.get('defect_type')) or 'good'
        tier_price = settlement.get('unit_price')
        available = _f(settlement.get('qty')) - \
            self._subcontract_invoiced_qty(receipt_line_id, line.get('id'))
        if qty > available + EPS:
            raise VendorInvoiceError(
                '结算量超过该缺陷档可结算收货量: 开票 {0} / 可结算 {1}'
                .format(qty, available), 'OS_SETTLE_QTY_EXCEEDED', 'qty')

        unit_price = self._net_unit_price(header, line)
        po_price = line.get('po_unit_price')
        price_diff_amount = None
        price_diff_percent = None
        if po_price is not None:
            po_price = _f(po_price)
            decimals = self._amount_decimals(header)
            price_diff_amount = float(round_amount(
                (unit_price - po_price) * qty, decimals))
            if po_price > 0:
                price_diff_percent = float(round_amount(
                    (unit_price - po_price) / po_price * 100.0, 4))

        reasons: List[str] = []
        if defect != 'good':
            # R-OS-09：非合格档必须取档位价，不允许容差
            if tier_price is None or abs(unit_price - _f(tier_price)) > EPS:
                raise VendorInvoiceError(
                    '缺陷档 {0} 单价必须等于委外价目档位价 {1}（行 {2} 单价 {3}）'
                    .format(defect, tier_price, line.get('line_no'), unit_price),
                    'OS_PRICE_MISMATCH', 'unit_price')
            status = MATCH_OVERRIDDEN if overridden_now else MATCH_MATCHED
        elif pricing == PRICING_MANUAL:
            if overridden_now:
                status = MATCH_OVERRIDDEN
            else:
                status = MATCH_UNMATCHED
                reasons = [REASON_MANUAL_PRICING]
        elif pricing == PRICING_PO_PRICE and po_price is not None and po_price > 0:
            lower, upper = self._allowed_bounds(
                po_price, 'vi_price_tolerance', **dims)
            if upper is not None and unit_price > upper + EPS:
                reasons.append(REASON_PRICE)
            if lower is not None and unit_price < lower - EPS:
                reasons.append(REASON_PRICE_UNDER)
            if overridden_now:
                status = MATCH_OVERRIDDEN
            else:
                status = MATCH_EXCEPTION if reasons else MATCH_MATCHED
        else:
            status = MATCH_OVERRIDDEN if overridden_now else MATCH_MATCHED

        return self._line_result(
            line, open_qty=available, qty_over=0.0,
            price_diff_amount=price_diff_amount,
            price_diff_percent=price_diff_percent,
            status=status, reasons=reasons)

    def _subcontract_invoiced_qty(self, receipt_line_id: Any,
                                  exclude_line_id: Any = None) -> float:
        """同一委外收货行已开票量（仅 submitted / posted，排除红字）。"""
        sql = (
            'SELECT COALESCE(SUM(vil.qty), 0) AS qty '
            'FROM {line} vil JOIN {header} vi ON vi.id = vil.invoice_id '
            'WHERE vil.receipt_line_id = ? '
            "AND vi.status IN ('submitted', 'posted') "
            'AND COALESCE(vi.reversal_of_invoice_id, 0) = 0'
        ).format(line=_line_table(), header=_header_table())
        params: List[Any] = [_int(receipt_line_id)]
        if exclude_line_id not in (None, ''):
            sql += ' AND vil.id <> ?'
            params.append(_int(exclude_line_id))
        rows = self._rows(sql, params)
        return _f(rows[0].get('qty')) if rows else 0.0

    @staticmethod
    def _aggregate(results: List[Dict[str, Any]]) -> tuple:
        """头级聚合（Spec §5.5 / R-VI-44）：异常优先，原因取全部行并集。"""
        statuses = [r.get('match_status') for r in results]
        if MATCH_EXCEPTION in statuses:
            reasons: List[str] = []
            for r in results:
                if r.get('match_status') == MATCH_EXCEPTION:
                    reasons.extend(parse_reasons(r.get('match_exception_reason')))
            return MATCH_EXCEPTION, format_reasons(reasons)
        if statuses and all(s in (MATCH_MATCHED, MATCH_OVERRIDDEN) for s in statuses):
            if MATCH_OVERRIDDEN in statuses:
                reason = next((r.get('override_reason') for r in results
                               if r.get('match_status') == MATCH_OVERRIDDEN), None)
                return MATCH_OVERRIDDEN, reason
            return MATCH_MATCHED, None
        reasons = []
        for r in results:
            if r.get('match_status') in (MATCH_UNMATCHED, MATCH_NO_RECEIPT):
                reasons.extend(parse_reasons(r.get('match_exception_reason')))
        return MATCH_UNMATCHED, format_reasons(reasons)

    def _persist_line_result(self, result: Dict[str, Any]) -> None:
        self.ds.execute(
            'UPDATE {0} SET schedule_id = ?, order_line_id = ?, po_unit_price = ?, '
            'price_source = ?, price_trace = ?, '
            'qty_over_receipt = ?, price_diff_amount = ?, price_diff_percent = ?, '
            'match_status = ?, match_exception_reason = ?, override_reason = ?, '
            'overridden_by = ?, overridden_at = ?, updated_at = ? WHERE id = ?'.format(_line_table()),
            [result.get('schedule_id'), result.get('order_line_id'), result.get('po_unit_price'),
             result.get('price_source'), result.get('price_trace'),
             result.get('qty_over_receipt'), result.get('price_diff_amount'),
             result.get('price_diff_percent'), result.get('match_status'),
             result.get('match_exception_reason'), result.get('override_reason'),
             result.get('overridden_by'), result.get('overridden_at'), _now(), _int(result.get('id'))],
        )

    # ------------------------------------------------------------------ 边写入
    def _write_edges(self, header: Dict[str, Any], lines: List[Dict[str, Any]]) -> None:
        category = _s(header.get('document_category')) or CATEGORY_INVOICE
        if category in (CATEGORY_CREDIT_MEMO, CATEGORY_CANCELLATION):
            for line in lines:
                if self._is_charge_line(line):
                    continue  # R-VI-29：费用行不写 doc_flow 边
                self._write_credit_red_edges(header, line)
            return

        if category == CATEGORY_DEBIT_MEMO:
            # R-VI-52 / §25.2.3：借项单不写 billing / ap_match 消耗边，
            # 其逆向只影响金额台账与期次（不影响可开票余量）
            return

        if category == CATEGORY_ADJUSTMENT:
            direction = _s(header.get('adjustment_direction'))
            if direction not in ADJUSTMENT_DIRECTIONS:
                raise VendorInvoiceError(
                    '调整方向必须为 increase / decrease', 'VI_ADJUSTMENT_DIRECTION_INVALID',
                    'adjustment_direction')
            original_category = self._adjustment_source_category(header)
            if direction == ADJUSTMENT_INCREASE and original_category != CATEGORY_INVOICE:
                raise VendorInvoiceError(
                    '仅发票原单支持上调调整，当前原单: {0}'.format(original_category or '未知'),
                    'VI_ADJUSTMENT_INCREASE_UNSUPPORTED', 'adjustment_direction')
            for line in lines:
                if self._is_charge_line(line):
                    continue  # R-VI-29：费用行不写 doc_flow 边
                if direction == ADJUSTMENT_INCREASE:
                    self._write_adjustment_increase_edges(header, line)
                elif original_category in (CATEGORY_INVOICE, CATEGORY_ADJUSTMENT):
                    self._write_adjustment_decrease_edges(header, line)
                # 贷项 / 借项原单无正向消耗边：调整只落金额台账与期次
            return

        for line in lines:
            if self._is_charge_line(line):
                continue  # R-VI-29：费用行不写 doc_flow 边
            if self._subcontract_po_line(line.get('order_line_id')):
                # 委外结算行：收货锚点为 delivery_lines，不写标准 receipt_line 消耗边，
                # 可结算量已在 _match_subcontract_line 内校验（GAP-02）。
                continue
            line_id = line.get('id')
            qty = _f(line.get('qty'))
            if qty <= 0 or not line_id:
                continue
            net_amount = _f(line.get('net_amount'))
            unit = _s(line.get('uom_id'))
            overridden = (line.get('match_status') == MATCH_OVERRIDDEN
                          and bool(line.get('override_reason')))

            for spec, anchor_id, open_qty in self._anchor_targets(line):
                self._attach_consumption_edge(
                    line, source_id=anchor_id, rule_id=spec.rule_id,
                    open_qty=open_qty, net_amount=net_amount, unit=unit,
                    overridden=overridden)

    def _adjustment_source_category(self, header: Dict[str, Any]) -> str:
        """R-VI-52：调整单原单类别（increase 仅发票原单可用）。"""
        original_id = header.get('adjustment_of_invoice_id')
        if _blank(original_id):
            return ''
        row = self._one(
            'SELECT document_category FROM {0} WHERE id = ?'.format(_header_table()),
            [_int(original_id)], _header_table())
        return _s(row.get('document_category')) if row else ''

    def _attach_consumption_edge(self, line: Dict[str, Any], *, source_id: Any,
                                 rule_id: str, open_qty: float, net_amount: float,
                                 unit: str, overridden: bool,
                                 qty: Optional[float] = None,
                                 error_code: str = 'VI_QTY_EXCEEDED',
                                 error_message: Optional[str] = None) -> None:
        """写 normal 消耗边（Spec §22.8.2）：超量显式拒绝，禁止 `min(qty, open)` 静默截断。

        容差内超量在匹配阶段已置 exception，post 不会到达这里；人工 override 显式放行，
        按全额写边（边是事实投影，不是判定输入的唯一副本）。
        """
        qty = _f(line.get('qty')) if qty is None else _f(qty)
        if qty > open_qty + EPS and not overridden:
            raise VendorInvoiceError(
                error_message or '行 {0} 开票数量 {1} 超过可开票余量 {2}'.format(
                    line.get('line_no'), qty, open_qty),
                error_code, 'qty')
        attach_edge(
            self.ds, self.platform_ds, rule_id, source_id, line.get('id'), qty,
            target_item=str(line.get('id')), unit=unit,
            amount=net_amount,
            derived_by='vendor_invoice_match_service',
        )

    def _red_ink_against_original(self, line: Dict[str, Any], *, qty: float,
                                  error_code: str, label: str,
                                  error_prefix: str = '红字冲减失败') -> bool:
        """对原发票行的 active normal 边按 rule 顺序写红字冲减（FIFO 分摊）。

        返回是否写过边；严格校验可冲减总量（Spec §22.8.2 / R-VI-28），
        超出即显式拒绝，不再 `min(qty, available)` 静默少冲。
        """
        original_line_id = line.get('invoice_line_id')
        wrote = False
        for rule_id in EDGE_RULE_IDS:
            edges = self._find_active_edges(rule_id, original_line_id)
            if not edges:
                continue
            limits = [(edge, self._red_available(edge)) for edge in edges]
            total_available = sum(limit for _edge, limit in limits)
            if qty > total_available + EPS:
                raise VendorInvoiceError(
                    '{0}数量 {1} 超过可冲减余量 {2}'.format(
                        label, qty, total_available),
                    error_code, 'qty')
            takes, _shortage = distribute(qty, limits, epsilon=EPS)
            for edge, red_qty in takes:
                try:
                    red_ink_edge(
                        self.ds, edge.get('id'), quantity=float(red_qty),
                        ref_id=str(line.get('id')),
                        derived_by='vendor_invoice_match_service')
                except Exception as exc:  # noqa: BLE001 - 统一转业务异常
                    raise VendorInvoiceError(
                        '{0}: {1}'.format(error_prefix, exc), 'VI_RED_INK_FAILED',
                        'invoice_line_id')
            wrote = True
        return wrote

    def _write_credit_red_edges(self, header: Dict[str, Any], line: Dict[str, Any]) -> None:
        """贷项 / 取消单：对原发票行的 billing / ap_match 边写红字冲减（净额归零）。"""
        qty = abs(_f(line.get('qty')))
        if not line.get('invoice_line_id') or qty <= 0:
            return
        self._red_ink_against_original(
            line, qty=qty, error_code='VI_RED_QTY_EXCEEDED', label='红冲')

    def _write_adjustment_increase_edges(self, header: Dict[str, Any],
                                        line: Dict[str, Any]) -> None:
        """increase：对原行锚点写 normal 边追加消耗（严格校验 open，不截断）。"""
        original_line_id = line.get('invoice_line_id')
        if not original_line_id:
            raise VendorInvoiceError(
                '调整行必须回指原发票行', 'VI_ADJUSTMENT_ANCHOR_REQUIRED', 'invoice_line_id')
        qty = abs(_f(line.get('qty')))
        if qty <= 0:
            return  # 纯金额调整不写边
        original = self._load_line(original_line_id) or {}
        resolved = self._normalize_line_anchors(header, original)
        unit = _s(line.get('uom_id') or resolved.get('uom_id'))
        net_amount = _f(line.get('net_amount'))
        targets = self._anchor_targets(resolved)
        if not targets:
            raise VendorInvoiceError(
                '原发票行没有可追加的订单 / 收货锚点', 'VI_ADJUSTMENT_ANCHOR_MISSING',
                'invoice_line_id')
        for spec, anchor_id, open_qty in targets:
            self._attach_consumption_edge(
                line, source_id=anchor_id, rule_id=spec.rule_id,
                open_qty=open_qty, net_amount=net_amount, unit=unit,
                overridden=False, qty=qty,
                error_code='VI_ADJUSTMENT_EXCEEDED',
                error_message='调整数量 {0} 超过可开票余量 {1}'.format(qty, open_qty))

    def _write_adjustment_decrease_edges(self, header: Dict[str, Any],
                                        line: Dict[str, Any]) -> None:
        """decrease：对原行 active 边写红字冲减（严格校验可用量，不截断）。"""
        original_line_id = line.get('invoice_line_id')
        if not original_line_id:
            raise VendorInvoiceError(
                '调整行必须回指原发票行', 'VI_ADJUSTMENT_ANCHOR_REQUIRED', 'invoice_line_id')
        qty = abs(_f(line.get('qty')))
        if qty <= 0:
            return  # 纯金额调整不写边
        wrote = self._red_ink_against_original(
            line, qty=qty, error_code='VI_ADJUSTMENT_EXCEEDED', label='冲减',
            error_prefix='调整红字冲减失败')
        if not wrote:
            raise VendorInvoiceError(
                '原发票行没有可冲减的过账边', 'VI_ADJUSTMENT_ANCHOR_MISSING', 'invoice_line_id')

    def _find_active_edges(self, rule_id: str, target_line_id: Any) -> List[Dict[str, Any]]:
        """按 id 升序返回该原行的全部 active normal 边（increase 可能追加多条）。

        规则 ID 已唯一确定 source_bo，不再维护第二份来源白名单（曾漏寄售结算行）。
        """
        return self._rows(
            'SELECT id, quantity, rule_id FROM doc_flow_edges '
            'WHERE rule_id = ? '
            "AND target_bo = 'vendor_invoice_line' AND target_id = ? "
            "AND status = 'active' AND quantity_sign = 'normal' AND edge_kind = 'normal' "
            'ORDER BY rowid',
            [rule_id, str(target_line_id)], 'doc_flow_edges',
        )

    def _red_available(self, edge: Dict[str, Any]) -> float:
        rows = self._rows(
            'SELECT COALESCE(SUM(quantity), 0) AS q FROM doc_flow_edges '
            "WHERE status = 'active' AND quantity_sign = 'red' AND derive_key LIKE ?",
            ['red:{0}:%'.format(edge.get('id'))], 'doc_flow_edges',
        )
        red_sum = _f(rows[0].get('q')) if rows else 0.0
        return max(_f(edge.get('quantity')) - red_sum, 0.0)

    # ------------------------------------------------------------------ 红冲
    def reverse(self, invoice_id: Any, *, reason: str, invoice_date: Optional[str] = None,
                user_name: str = 'system') -> Dict[str, Any]:
        """红冲已过账采购发票：生成红字采购贷项凭证并冲减原票消耗量。

        事务边界：先事务外预取红字单号（单号服务自持事务），随后交由
        reversal_orchestrator 按 doc_effect.reversal 自持事务执行为固定 7 步。
        """
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError('红冲必须填写原因', 'VI_REVERSAL_REASON_REQUIRED', 'reason')
        header = self._require_header(invoice_id)
        self._assert_reversible(header)

        source_meta = self._resolve_document_meta(header.get('document_type_id'))
        red_type_id = _int(source_meta.get('reversal_type_id'))
        if not red_type_id:
            raise VendorInvoiceError(
                '采购发票类型未声明红字类型', 'VI_REVERSAL_NOT_DECLARED', 'document_type_id')
        red_meta = self._resolve_document_meta(red_type_id)
        # R-VI-52：红字方向必须与原单相反（发票→贷项 -1；贷项→借项 +1）
        if _int(red_meta.get('direction')) * _int(header.get('direction')) != -1:
            raise VendorInvoiceError(
                '红字类型方向必须与原单相反', 'VI_TYPE_INVALID', 'document_type_id')

        posting_date = _s(header.get('posting_date') or header.get('invoice_date'))[:10]
        red_date = _s(invoice_date)[:10] or _today()
        if posting_date and red_date < posting_date:
            raise VendorInvoiceError(
                '红字日期不能早于原发票过账日期', 'VI_REVERSAL_DATE_INVALID', 'invoice_date')

        red_no = self._allocate_number(red_date, red_type_id)

        from meta.core.reversal_orchestrator import ReversalError, execute
        try:
            outcome = execute(
                self.ds, schema_id=SCOPE_BO, doc_id=_int(invoice_id),
                reason=reason, user_info={'name': user_name or 'system'},
                params={'invoice_no': red_no, 'invoice_date': red_date,
                        'direction': _int(red_meta.get('direction'))})
        except ReversalError as exc:
            raise VendorInvoiceError(exc.message, exc.code, exc.field_name) from exc

        document = outcome.document or {}
        red_id = _int(document.get('id'))
        self._audit(invoice_id, 'reverse', user_name=user_name,
                    extra={'reason': reason, 'red_invoice_id': red_id,
                           'red_invoice_no': document.get('invoice_no') or red_no})
        return {
            'invoice_id': _int(invoice_id),
            'status': STATUS_REVERSED,
            'reversal_reason': reason,
            'red_invoice_id': red_id,
            'red_invoice_no': document.get('invoice_no') or red_no,
            'red_line_ids': document.get('line_ids') or [],
        }

    def create_red_document(self, invoice_id: Any, *, invoice_no: Optional[str],
                            invoice_date: Optional[str],
                            reason: str) -> Dict[str, Any]:
        """由 reversal_orchestrator 调用：复制原票生成红字贷项凭证（status=posted）。"""
        invoice_no = _s(invoice_no)
        if not invoice_no:
            raise VendorInvoiceError('红字单号未预分配', 'VI_NUMBER_UNAVAILABLE', 'invoice_no')
        original = self._require_header(invoice_id)
        self._assert_reversible(original)
        lines = self._load_lines(invoice_id)
        if not lines:
            raise VendorInvoiceError('原发票无明细行，无法红冲', 'VI_LINES_EMPTY', 'lines')

        source_meta = self._resolve_document_meta(original.get('document_type_id'))
        red_meta = self._resolve_document_meta(source_meta.get('reversal_type_id'))
        red_direction = _int(red_meta.get('direction'))
        # R-VI-52：红字方向必须与原单相反（贷项红冲生成借项 +1）
        if red_direction * _int(original.get('direction')) != -1:
            raise VendorInvoiceError(
                '红字类型方向必须与原单相反', 'VI_TYPE_INVALID', 'document_type_id')
        # R-VI-52：document_category 必须由类型严格派生，不得硬写兜底
        red_category = _s(red_meta.get('document_category'))
        if red_category not in (CATEGORY_CREDIT_MEMO, CATEGORY_DEBIT_MEMO):
            raise VendorInvoiceError(
                '红字类型未声明可用的 document_category', 'VI_TYPE_INVALID',
                'document_type_id')

        now = _now()
        red_date = _s(invoice_date)[:10] or _today()
        data: Dict[str, Any] = {
            key: value for key, value in original.items()
            if key not in _RED_HEADER_DROP
        }
        data.update({
            'invoice_no': invoice_no,
            'document_type_id': _int(red_meta.get('id')),
            'document_category': red_category,
            'direction': red_direction,
            'invoice_date': red_date,
            'posting_date': red_date,
            'status': STATUS_POSTED,
            'match_status': MATCH_MATCHED,
            'match_matched_at': now,
            'match_matched_by': 'system',
            'supplier_invoice_no': '',
            'reversal_of_invoice_id': _int(invoice_id),
            'reversal_reason': _s(reason),
            # R-VI-52：金额镜像取反（发票→贷项为负；贷项→借项为正）
            'net_amount': -_f(original.get('net_amount')),
            'tax_amount': -_f(original.get('tax_amount')),
            'gross_amount': -_f(original.get('gross_amount')),
            'rounding_diff': -_f(original.get('rounding_diff')),
            'created_at': now,
            'created_by': 'system',
            'updated_at': now,
            'updated_by': 'system',
        })
        red_id = self._insert_header(data)
        if not red_id:
            raise VendorInvoiceError('红字贷项凭证创建失败', 'VI_REVERSAL_FAILED', 'invoice_no')
        red_line_ids = self._insert_lines(red_id, lines, now)
        # R-VI-49：红字单绕过 post()，直接插入 posted，期次在此镜像生成
        self._generate_schedules(dict(data, id=red_id))
        return {
            'id': red_id,
            'invoice_id': red_id,
            'invoice_no': invoice_no,
            'line_ids': red_line_ids,
            'red_line_ids': red_line_ids,
            'reversal_of_invoice_id': _int(invoice_id),
            'net_amount': data['net_amount'],
            'tax_amount': data['tax_amount'],
            'gross_amount': data['gross_amount'],
        }

    # -------------------------------------------------------- 正向调整单（Phase 2）
    def create_adjustment(self, invoice_id: Any, *, direction: str, reason: str,
                          invoice_date: Optional[str] = None,
                          lines: Optional[List[Dict[str, Any]]] = None,
                          user_name: str = 'system') -> Dict[str, Any]:
        """创建正向调整单（draft）：原票保持 posted，调整单走正常单据链。

        increase：行金额为正，过账写 normal 边追加消耗；
        decrease：行金额为负（数量仍存正数幅值），过账写红字边冲减。
        事务边界：先事务外取号（编号服务自持事务），再单事务插入头 + 行。
        """
        direction = _s(direction)
        if direction not in ADJUSTMENT_DIRECTIONS:
            raise VendorInvoiceError(
                '调整方向必须为 increase / decrease', 'VI_ADJUSTMENT_DIRECTION_INVALID',
                'direction')
        reason = _s(reason)
        if not reason:
            raise VendorInvoiceError(
                '调整单必须填写调整原因', 'VI_ADJUSTMENT_REASON_REQUIRED', 'adjustment_reason')

        original = self._require_header(invoice_id)
        original_category = _s(original.get('document_category'))
        # R-VI-52：发票 / 贷项 / 借项 / 调整单均可作为调整原单
        if original_category not in (CATEGORY_INVOICE, CATEGORY_CREDIT_MEMO,
                                     CATEGORY_DEBIT_MEMO, CATEGORY_ADJUSTMENT):
            raise VendorInvoiceError(
                '只有发票 / 贷项 / 借项 / 调整单可创建调整单', 'VI_ADJUSTMENT_SOURCE_INVALID',
                'adjustment_of_invoice_id')
        if _s(original.get('status')) != STATUS_POSTED:
            raise VendorInvoiceError(
                '原单未过账，不可调整', 'VI_ADJUSTMENT_SOURCE_NOT_POSTED',
                'adjustment_of_invoice_id')
        if direction == ADJUSTMENT_INCREASE and original_category != CATEGORY_INVOICE:
            # 贷项 / 借项 / 调整单无正向消耗边，上调只能对原发票行做 increase
            raise VendorInvoiceError(
                '仅发票原单支持上调调整，请对原发票行做 increase 调整',
                'VI_ADJUSTMENT_INCREASE_UNSUPPORTED', 'direction')

        adjustment_meta = self._adjustment_type_meta()
        originals = self._load_lines(invoice_id)
        if not originals:
            raise VendorInvoiceError('原单无明细行，无法调整', 'VI_LINES_EMPTY', 'lines')
        adjustment_date = _s(invoice_date)[:10] or _today()
        # 税率按调整日期回退取值；其余解析维度（org / 单据类型）沿用原票
        calc_header = dict(original)
        calc_header['invoice_date'] = adjustment_date
        built = self._build_adjustment_lines(originals, direction, lines, calc_header)
        if not built:
            raise VendorInvoiceError('调整行不能为空', 'VI_LINES_EMPTY', 'lines')

        invoice_no = self._allocate_number(adjustment_date, adjustment_meta.get('id'))

        now = _now()
        data = {key: value for key, value in original.items()
                if key not in _ADJUSTMENT_HEADER_DROP}
        data.update({
            'invoice_no': invoice_no,
            'document_type_id': _int(adjustment_meta.get('id')),
            'document_category': CATEGORY_ADJUSTMENT,
            'direction': _int(adjustment_meta.get('direction')) or 1,
            'invoice_date': adjustment_date,
            'posting_date': None,
            'status': STATUS_DRAFT,
            'match_status': MATCH_UNMATCHED,
            'match_matched_at': None,
            'match_matched_by': None,
            'supplier_invoice_no': '',
            'adjustment_of_invoice_id': _int(invoice_id),
            'adjustment_direction': direction,
            'adjustment_reason': reason,
            'reversal_of_invoice_id': None,
            'reversal_reason': None,
            'net_amount': sum(_f(row.get('net_amount')) for row in built),
            'tax_amount': sum(_f(row.get('tax_amount')) for row in built),
            'gross_amount': sum(_f(row.get('gross_amount')) for row in built),
            'rounding_diff': 0.0,
            'created_at': now,
            'created_by': 'system',
            'updated_at': now,
            'updated_by': 'system',
        })
        with self.ds.transaction():
            adjustment_id = self._insert_header(data)
            if not adjustment_id:
                raise VendorInvoiceError(
                    '调整单创建失败', 'VI_ADJUSTMENT_FAILED', 'invoice_no')
            line_ids = self._insert_adjustment_lines(adjustment_id, built, now)
            # 头金额统一由金额内核按已落库行汇总（含 rounding_diff），
            # 不再在此手工求和 / 硬编码 rounding_diff=0（Spec §22.3）。
            from meta.services.vendor_invoice_amount_service import (
                VendorInvoiceAmountService,
            )
            header_values = VendorInvoiceAmountService(self.ds).recompute_order(
                adjustment_id)
        if header_values:
            for key in ('net_amount', 'tax_amount', 'gross_amount', 'rounding_diff'):
                if key in header_values:
                    data[key] = _f(header_values[key])

        self._audit(adjustment_id, 'create_adjustment', user_name=user_name,
                    extra={'adjustment_of_invoice_id': _int(invoice_id),
                           'adjustment_direction': direction, 'reason': reason})
        return {
            'invoice_id': adjustment_id,
            'id': adjustment_id,
            'invoice_no': invoice_no,
            'status': STATUS_DRAFT,
            'document_category': CATEGORY_ADJUSTMENT,
            'adjustment_of_invoice_id': _int(invoice_id),
            'adjustment_direction': direction,
            'adjustment_reason': reason,
            'line_ids': line_ids,
            'net_amount': data['net_amount'],
            'tax_amount': data['tax_amount'],
            'gross_amount': data['gross_amount'],
        }

    def _adjustment_type_meta(self) -> Dict[str, Any]:
        rows = self._rows(
            'SELECT id, code, document_role, document_category, direction, '
            'reversal_type_id FROM type_definitions '
            "WHERE scope_bo = ? AND level = 'header' AND document_role = 'adjustment' "
            "AND status = 'active' ORDER BY id LIMIT 1",
            [SCOPE_BO], 'type_definitions',
        )
        if not rows:
            raise VendorInvoiceError(
                '缺少采购发票调整单类型', 'VI_TYPE_UNKNOWN', 'document_type_id')
        return rows[0]

    def _build_adjustment_lines(self, originals: List[Dict[str, Any]], direction: str,
                                requested: Optional[List[Dict[str, Any]]],
                                header: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """按原行生成调整行；requested 为空表示整单全额调整。

        金额一律由金额内核 `compute_adjustment_line` 计算（Spec §22.5 T1/T2/T3），
        本层只负责选行、回填锚点与价格轨迹：不做算术、不做 `round(x, 2)`、
        不再按数量比例缩放金额（G-4 / R-VI-31）。
        """
        from meta.services.vendor_invoice_amount_service import (
            VendorInvoiceAmountService,
        )

        by_id = {_int(row.get('id')): row for row in originals}
        explicit = bool(requested)
        picks: List[Any] = []
        if explicit:
            seen = set()
            for item in requested:
                line_id = _int(item.get('invoice_line_id') or item.get('id'))
                if not line_id or line_id not in by_id:
                    raise VendorInvoiceError(
                        '调整行必须回指原单明细行', 'VI_ADJUSTMENT_ANCHOR_REQUIRED',
                        'invoice_line_id')
                if line_id in seen:
                    raise VendorInvoiceError(
                        '同一原行不能重复调整', 'VI_ADJUSTMENT_LINE_DUPLICATE', 'invoice_line_id')
                seen.add(line_id)
                picks.append((line_id, item))
        else:
            picks = [(lid, {}) for lid in by_id]

        kernel = VendorInvoiceAmountService(self.ds)
        built: List[Dict[str, Any]] = []
        for line_id, override in picks:
            source = by_id[line_id]
            # 整单模式跳过零数量零金额行；显式指定则由内核报 VI_ADJUSTMENT_EMPTY_LINE
            if (not explicit and abs(_f(source.get('qty'))) <= EPS
                    and abs(_f(source.get('net_amount'))) <= EPS):
                continue
            try:
                computed = kernel.compute_adjustment_line(
                    header or {}, source,
                    qty=override.get('qty'),
                    unit_price=override.get('unit_price'),
                    net_amount=override.get('net_amount'),
                    tax_amount=override.get('tax_amount'),
                    direction=direction)
            except SalesOrderAmountError as exc:
                raise VendorInvoiceError(
                    str(exc), getattr(exc, 'rule', '') or 'VI_AMOUNT_ERROR',
                    getattr(exc, 'field_name', '')) from exc
            # §22.5 规则 2：qty=0 且 net_amount=0 的调整行禁止占位
            if (abs(_f(computed['qty'])) <= EPS
                    and abs(_f(computed['net_amount'])) <= EPS):
                raise VendorInvoiceError(
                    '调整行不能为空', 'VI_ADJUSTMENT_EMPTY_LINE', 'net_amount')
            row = {
                key: value for key, value in source.items()
                if key not in _ADJUSTMENT_LINE_DROP
            }
            row.update({
                'original_line_id': line_id,
                'qty': _f(computed['qty']),
                'unit_price': _f(computed['unit_price']),
                'price_includes_tax': computed['price_includes_tax'],
                'net_amount': _f(computed['net_amount']),
                'tax_amount': _f(computed['tax_amount']),
                'gross_amount': _f(computed['gross_amount']),
                'tax_base_amount': _f(computed['net_amount']),
                'tax_rate_percent': (None if computed.get('tax_rate_percent') is None
                                     else _f(computed['tax_rate_percent'])),
                'price_source': PRICE_SOURCE_ADJUSTMENT,
                'price_trace': self._adjustment_price_trace(source, line_id),
            })
            built.append(row)
        return built

    @staticmethod
    def _adjustment_price_trace(source: Dict[str, Any], line_id: Any) -> str:
        """调整单价格轨迹：保留原行 PO 键整段，再标记 adjustment + 原行回指。"""
        trace: Dict[str, Any] = {}
        raw = source.get('price_trace')
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    trace = parsed
            except (TypeError, ValueError):
                trace = {}
        trace['original_line_id'] = _int(line_id)
        trace['price_source'] = PRICE_SOURCE_ADJUSTMENT
        trace['snapshot_at'] = _now()
        return json.dumps(trace, ensure_ascii=False, sort_keys=True)

    def _insert_adjustment_lines(self, invoice_id: int,
                                 lines: List[Dict[str, Any]], now: str) -> List[int]:
        """调整行保持正数数量与带符号金额，不做红字取负。"""
        return self._insert_lines(invoice_id, lines, now, negate=False)

    def write_red_edges_for_red_doc(self, red_invoice_id: Any) -> Dict[str, Any]:
        """face 原语：为红字凭证写消耗边（幂等）。

        credit_memo / cancellation：逐行写红字冲减边（C 档 red_ink_edge）；
        debit_memo（R-VI-52，贷项的红字）：逐行撤销贷项留下的 active 红字边
        （A 档 reverse_edge，恢复原边可用量）。
        """
        header = self._require_header(red_invoice_id)
        category = _s(header.get('document_category'))
        written = 0
        if category in (CATEGORY_CREDIT_MEMO, CATEGORY_CANCELLATION):
            for line in self._load_lines(red_invoice_id):
                if _s(line.get('invoice_line_id')) == '':
                    continue
                self._write_credit_red_edges(header, line)
                written += 1
        elif category == CATEGORY_DEBIT_MEMO:
            for line in self._load_lines(red_invoice_id):
                credit_line_id = _int(line.get('invoice_line_id'))
                if credit_line_id <= 0:
                    continue
                written += self._revoke_credit_red_edges(credit_line_id)
        else:
            raise VendorInvoiceError(
                '仅贷项 / 借项 / 取消凭证可写红字消耗边', 'VI_RED_INK_INVALID',
                'document_category')
        return {'invoice_id': _int(red_invoice_id), 'red_edges': written}

    def _revoke_credit_red_edges(self, credit_line_id: int) -> int:
        """R-VI-52：借项单撤销贷项行留下的 active 红字边（A 档 reverse_edge）。"""
        edges = self._rows(
            "SELECT id FROM doc_flow_edges WHERE status = 'active' "
            "AND quantity_sign = 'red' AND derive_key LIKE ? ORDER BY rowid",
            ['red:%:{0}'.format(credit_line_id)], 'doc_flow_edges',
        )
        revoked = 0
        for edge in edges:
            try:
                reverse_edge(self.ds, edge.get('id'),
                             reversed_by='vendor_invoice_match_service')
            except Exception as exc:
                raise VendorInvoiceError(
                    '借项撤销贷项红字边失败: {0}'.format(exc), 'VI_RED_INK_FAILED',
                    'invoice_line_id')
            revoked += 1
        return revoked

    def _assert_reversible(self, header: Dict[str, Any]) -> None:
        meta = self._resolve_document_meta(header.get('document_type_id'))
        # R-VI-52：发票 / 贷项 / 借项均可红冲（红字类型由 reversal_type_id 派生）
        if _s(meta.get('document_role')) not in REVERSIBLE_ROLES:
            raise VendorInvoiceError(
                '只有发票 / 贷项 / 借项可红冲', 'VI_NOT_REVERSIBLE', 'document_type_id')
        if not _int(meta.get('reversal_type_id')):
            raise VendorInvoiceError(
                '采购发票类型未声明红字类型', 'VI_REVERSAL_NOT_DECLARED', 'document_type_id')
        if _s(header.get('status')) != STATUS_POSTED:
            raise VendorInvoiceError(
                '仅已过账采购发票可红冲', 'VI_STATE_INVALID', 'status')
        if self._find_red_document(header.get('id')):
            raise VendorInvoiceError(
                '该采购发票已红冲', 'VI_REVERSAL_EXISTS', 'id')

    def _resolve_document_meta(self, document_type_id: Any) -> Dict[str, Any]:
        rows = self._rows(
            'SELECT id, code, document_role, document_category, direction, '
            'reversal_type_id FROM type_definitions '
            'WHERE id = ? AND scope_bo = ?',
            [_int(document_type_id), SCOPE_BO], 'type_definitions',
        )
        if not rows:
            raise VendorInvoiceError(
                '采购发票单据类型不存在', 'VI_TYPE_UNKNOWN', 'document_type_id')
        return rows[0]

    def _find_red_document(self, invoice_id: Any) -> Optional[Dict[str, Any]]:
        # R-VI-52：红字单方向随原单而变（贷项的红字为 +1 借项），不按 direction 过滤
        return self._one(
            'SELECT id, invoice_no, status FROM {0} '
            'WHERE reversal_of_invoice_id = ? '
            "AND status != 'cancelled'".format(_header_table()),
            [_int(invoice_id)], _header_table(),
        )

    def _allocate_number(self, invoice_date: str, document_type_id: Any) -> str:
        try:
            from meta.services.document_number_service import DocumentNumberService
            return DocumentNumberService(self.ds).allocate_for(
                SCOPE_BO,
                {'invoice_date': _s(invoice_date)[:10],
                 'document_type_id': _int(document_type_id)},
                required=True,
            )
        except Exception as exc:
            raise VendorInvoiceError(
                '采购发票单号分配失败: {0}'.format(exc),
                'VI_NUMBER_UNAVAILABLE', 'invoice_no') from exc

    def _insert_header(self, data: Dict[str, Any]) -> int:
        columns = self._columns(_header_table())
        payload = {key: _db_value(value) for key, value in data.items()
                   if key in columns}
        if not payload:
            return 0
        names = ', '.join(payload)
        marks = ', '.join('?' for _ in payload)
        cursor = self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(_header_table(), names, marks),
            list(payload.values()),
        )
        new_id = _int(getattr(cursor, 'lastrowid', 0))
        if not new_id:
            row = self._one(
                'SELECT id FROM {0} WHERE invoice_no = ? ORDER BY id DESC LIMIT 1'
                .format(_header_table()), [payload.get('invoice_no')], _header_table())
            new_id = _int(row.get('id')) if row else 0
        return new_id

    def _insert_lines(self, invoice_id: int, lines: List[Dict[str, Any]],
                      now: str, negate: bool = True,
                      match_status: str = MATCH_MATCHED,
                      link_original: bool = True) -> List[int]:
        """插入发票行。

        `match_status` / `link_original` 供「合同期次生成发票」等
        非匹配场景使用（默认值保持贷项镜像行的既有行为）。
        """
        columns = self._columns(_line_table())
        new_ids: List[int] = []
        for index, line in enumerate(lines, start=1):
            payload = {key: _db_value(value) for key, value in line.items()
                       if key in columns}
            payload.pop('id', None)
            if negate:
                # R-VI-52：镜像取反（发票正行→贷项负行；贷项负行→借项正行）
                for field in _RED_LINE_NEGATE_FIELDS:
                    if field in payload:
                        payload[field] = -_f(payload[field])
            payload.update({
                'invoice_id': int(invoice_id),
                'line_no': index,
                'invoice_line_id': (_int(line.get('original_line_id')
                                        or line.get('id'))
                                    if link_original else None),
                'match_status': match_status,
                'match_exception_reason': None,
                'override_reason': None,
                'overridden_by': None,
                'overridden_at': None,
                'created_at': now,
                'created_by': 'system',
                'updated_at': now,
                'updated_by': 'system',
            })
            payload = {key: value for key, value in payload.items() if key in columns}
            names = ', '.join(payload)
            marks = ', '.join('?' for _ in payload)
            cursor = self.ds.execute(
                'INSERT INTO {0} ({1}) VALUES ({2})'.format(_line_table(), names, marks),
                list(payload.values()),
            )
            new_ids.append(_int(getattr(cursor, 'lastrowid', 0)))
        return new_ids

    # ------------------------------------------------------------------ 审计
    def _audit(self, invoice_id: Any, action: str, *, user_name: str = 'system',
               extra: Optional[Dict[str, Any]] = None, outcome: str = 'success') -> bool:
        try:
            if not self.ds.table_exists('audit_logs'):
                return False
            from meta.services.audit_service import AuditService
            AuditService(self.ds).log(
                'vendor_invoice', _int(invoice_id), action,
                user_name=user_name or 'system',
                outcome=outcome,
                extra_data=extra or {},
            )
            return True
        except Exception as exc:
            logger.warning('[vendor_invoice] audit failed: %s', exc)
            return False


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0