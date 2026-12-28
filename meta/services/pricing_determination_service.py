# -*- coding: utf-8 -*-
"""定价确定服务 —— 规则解析 + 行级取价编排

依据: docs/superpowers/specs/2026-10-25-sales-order-wave1-detailed-plan.md
      §3.6 解析算法、§3.6 失败原因码、§3.7 写回规则、§3.8 不变量

职责边界:
  本服务只回答两个问题，不做业务写入（不碰 sales_order / sales_order_line）：
    1) `resolve`   —— 哪个「定价确定规则」命中，用哪张价目表 / 哪个过程 / 哪个序列
    2) `determine_line` —— 对一行（物料 + 数量）取价，产出 `unit_price` 与回放留痕

  订单侧的字段写回与变更触发（W1-R1~R9）由接线层承担（见 sales_order 定价接线），
  本服务不依赖订单对象，便于单测直接注入内存 SQLite。

失败一律不抛异常（W1-R3）：返回 `pricing_status='failed'` + `reason`，
由调用方决定是否降级保存。
"""
import json
import logging
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from meta.core.amount_kernel import AmountError
from meta.core.amount_types import (
    parse_decimal,
    resolve_amount_flags,
    to_api_number,
    to_trace_string,
)
from meta.core.calc_procedure_executor import CalculationError
from meta.core.currency_convert import (
    INVERSE_RATE_SCALE,
    resolve_currency_meta,
    resolve_rate_detail,
)
from meta.core.lookup_sequence_validator import normalize_steps
from meta.core.lookup_resolver import (
    RESOLUTION_PRECEDENCE,
    ResolutionError,
)
from meta.core.rounding import (
    canonical_mode,
    normalize_decimals,
    round_by_mode,
)
from meta.core.tax_rate_resolver import resolve_tax_context
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.pricing_service import PricingError, PricingService

logger = logging.getLogger(__name__)

#: trace 结构版本（FR-014；additive 字段，旧消费方忽略未知键）
TRACE_SCHEMA_VERSION = 'amount-trace.v1'
FORMULA_VERSION_BASE = 'v1'
FORMULA_VERSION_INCLUSIVE_TAX = 'v2'

# 失败原因码（§3.6）。一律写入 price_trace.reason，不抛异常。
REASON_NO_DETERMINATION = 'NO_DETERMINATION'
REASON_NO_RATE_TABLE = 'NO_RATE_TABLE'
REASON_CURRENCY_MISMATCH = 'CURRENCY_MISMATCH'
REASON_NO_CANDIDATE = 'NO_CANDIDATE'
REASON_ZERO_QTY = 'ZERO_QTY'
#: 折扣后金额为负（W2-C · R-DSC-1）；为负即失败并降级保存
REASON_NEGATIVE_AMOUNT = 'NEGATIVE_AMOUNT'

#: 折扣 / 附加费的费率类型编码（W2-C），用于在回放里汇总调整金额
RATE_TYPE_DISCOUNT = 'RT_DISC_LINE'
RATE_TYPE_SURCHARGE = 'RT_SURCHARGE_LINE'




def _date_key(value: Any) -> Optional[str]:
    """date / datetime / 字符串统一成 'YYYY-MM-DD'，与库内 date 存储口径一致。"""
    if value is None or value == '':
        return None
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    text = str(value).strip()
    return text[:10] if text else None


class PricingDeterminationService:
    """按「销售组织 + 单据类型 + 基准日 + 币种」解析价目表与过程，并对行取价。"""

    def __init__(self, data_source, pricing_service: Optional[PricingService] = None):
        self.ds = data_source
        self.pricing = pricing_service or PricingService(data_source)

    # ------------------------------------------------------------------
    # 1) 规则解析
    # ------------------------------------------------------------------
    def resolve(
        self,
        *,
        sales_org_id: Optional[int] = None,
        order_type_id: Optional[int] = None,
        price_date: Any = None,
        currency: Optional[str] = None,
        preferred_rate_table_id: Optional[int] = None,
        allow_currency_conversion: bool = False,
    ) -> Dict[str, Any]:
        """返回命中规则与价目表/过程/序列；未命中时给 `reason`。

        `preferred_rate_table_id` 为客户档案/销售组织指定的价目表：仅当
        approved、币种相符且在组织作用域内时优先采用；否则静默回退既有定表
        规则（客户配置错误不阻断取价，零回归）。

        `allow_currency_conversion=True` 时，规则币种 / 价目表币种与订单币种
        不符不再返回 CURRENCY_MISMATCH，照常返回价目表，由上层按汇率折算（C2）。

        Returns:
            {"matched": bool, "reason": str|None, "rule": dict|None,
             "rate_table": dict|None, "procedure_code": str|None,
             "sequence_code": str|None}
        """
        on_date = _date_key(price_date) or date.today().isoformat()

        rows = self._scoped_query(
            'pricing_determinations',
            "SELECT * FROM pricing_determinations"
            " WHERE status = 'active'"
            "   AND (valid_from IS NULL OR valid_from = '' OR valid_from <= ?)"
            "   AND (valid_to   IS NULL OR valid_to   = '' OR valid_to   >  ?)"
            "   AND (sales_org_id  IS NULL OR sales_org_id  = ?)"
            "   AND (order_type_id IS NULL OR order_type_id = ?)",
            [on_date, on_date, sales_org_id, order_type_id],
        )
        if not rows:
            return self._miss(REASON_NO_DETERMINATION)

        # 打分：组织精确 / 类型精确优于通配；同分按 seq、id 升序（§3.6 第 2 步）
        def _score(rule: Dict[str, Any]):
            return (
                (1 if rule.get('sales_org_id') is None else 0)
                + (1 if rule.get('order_type_id') is None else 0),
                self._int(rule.get('seq'), 10 ** 9),
                self._int(rule.get('id'), 10 ** 9),
            )

        rule = sorted(rows, key=_score)[0]

        # 规则级币种为空 = 跟随订单币种
        rule_currency = (rule.get('currency') or '').strip().upper()
        order_currency = (currency or '').strip().upper()
        if (not allow_currency_conversion
                and rule_currency and order_currency
                and rule_currency != order_currency):
            return self._miss(REASON_CURRENCY_MISMATCH, rule=rule)

        procedure = self._scoped_one(
            'calc_procedures',
            'SELECT code FROM calc_procedures WHERE id = ?',
            [rule.get('calc_procedure_id')])
        if not procedure:
            return self._miss(REASON_NO_DETERMINATION, rule=rule)

        sequence_code = None
        if rule.get('lookup_sequence_id') is not None:
            sequence = self._scoped_one(
                'lookup_sequences',
                'SELECT code FROM lookup_sequences WHERE id = ?',
                [rule.get('lookup_sequence_id')])
            sequence_code = sequence.get('code') if sequence else None

        table, reason = self._resolve_rate_table(
            rule, sales_org_id, order_currency, preferred_rate_table_id,
            allow_currency_conversion)
        if table is None:
            return self._miss(reason, rule=rule)

        return {
            'matched': True,
            'reason': None,
            'rule': rule,
            'rate_table': table,
            'procedure_code': procedure['code'],
            'sequence_code': sequence_code,
        }

    def _resolve_rate_table(
        self,
        rule: Dict[str, Any],
        sales_org_id: Optional[int],
        order_currency: str,
        preferred_rate_table_id: Optional[int] = None,
        allow_currency_conversion: bool = False,
    ):
        """定表（§3.6 第 3 步）。返回 (rate_table|None, reason|None)。

        客户价目表只作「优选」：approved / 币种相符 / 组织作用域内三者
        全部满足才采用，任一不满足即静默回退既有规则（零回归）。
        `allow_currency_conversion=True` 时跳过币种相符校验（C2 折算场景）。
        """
        preferred = self._load_preferred_table(
            preferred_rate_table_id, sales_org_id, order_currency,
            allow_currency_conversion)
        if preferred is not None:
            return preferred, None

        pinned_id = rule.get('rate_table_id')
        if pinned_id is not None:
            table = self._scoped_one(
                'rate_tables',
                'SELECT * FROM rate_tables WHERE id = ?', [pinned_id])
            if not table or table.get('status') != 'approved':
                return None, REASON_NO_RATE_TABLE
            table_currency = (table.get('currency') or '').strip().upper()
            if (not allow_currency_conversion
                    and order_currency and table_currency
                    and table_currency != order_currency):
                return None, REASON_CURRENCY_MISMATCH
            if not self._table_in_scope(table, sales_org_id):
                return None, REASON_NO_RATE_TABLE
            return table, None

        if not order_currency:
            return None, REASON_NO_RATE_TABLE

        rows = self._scoped_query(
            'rate_tables',
            "SELECT * FROM rate_tables"
            " WHERE status = 'approved' AND currency = ?"
            "   AND (owner_org_id IS NULL OR owner_org_id = ?)"
            " ORDER BY (owner_org_id IS NULL) ASC, id DESC LIMIT 1",
            [order_currency, sales_org_id],
        )
        if not rows:
            return None, REASON_NO_RATE_TABLE
        return rows[0], None

    def _load_preferred_table(
        self,
        table_id: Optional[int],
        sales_org_id: Optional[int],
        order_currency: str,
        allow_currency_conversion: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """客户指定价目表：仅返回合法表，非法一律视为未指定（回退既有规则）。"""
        if table_id in (None, ''):
            return None
        table = self._scoped_one(
            'rate_tables', 'SELECT * FROM rate_tables WHERE id = ?', [table_id])
        if not table or table.get('status') != 'approved':
            return None
        table_currency = (table.get('currency') or '').strip().upper()
        if (not allow_currency_conversion
                and order_currency and table_currency
                and table_currency != order_currency):
            return None
        if not self._table_in_scope(table, sales_org_id):
            return None
        return table

    @staticmethod
    def _table_in_scope(table: Dict[str, Any], sales_org_id: Optional[int]) -> bool:
        owner = table.get('owner_org_id')
        if owner is None:
            return True
        if sales_org_id is None:
            return False
        return str(owner) == str(sales_org_id)

    # ------------------------------------------------------------------
    # 2) 行级取价
    # ------------------------------------------------------------------
    def determine_line(
        self,
        *,
        item_id: Any,
        qty: Any,
        customer_account_id: Any = None,
        price_date: Any = None,
        currency: Optional[str] = None,
        preferred_rate_table_id: Optional[int] = None,
        sales_org_id: Optional[int] = None,
        order_type_id: Optional[int] = None,
        document_id: Optional[int] = None,
        document_line_id: Optional[int] = None,
        document_type: str = 'sales_order',
        persist: bool = False,
        exchange_rate: Optional[float] = None,
        exchange_rate_type: Optional[str] = None,
        exchange_rate_date: Any = None,
        tax_code_id: Any = None,
    ) -> Dict[str, Any]:
        """对一行取价，返回单价与回放留痕（不抛异常）。

        槽位键值按命中的查找序列逐槽构造（W2-F）：序列若含「客户 × 物料」
        首槽、本行又带客户时，先按客户价查，未命中自然落「物料」次槽；
        客户为空时**跳过**首槽（不构造 `None` 键值），不影响物料兜底。

        【C2 多币种 / WP3】优先 `exchange_rate`（1 订单币种 = exchange_rate
        价目表币种，调用方覆盖，workflow 显式标记）；否则按「表→单」方向调用
        `currency_convert.resolve_rate_detail`（支持 direct / inverse，inverse
        为 1/rate 量化 10 位 HALF_UP）。折算 = 价目表金额 × 换算系数，按订单
        币种精度（`currencies.decimal_places`，缺表回落 2）HALF_UP。汇率缺失
        返回 CURRENCY_MISMATCH，绝不按 1:1 静默折算。

        【WP3/FR-011】`persist=True` 只计算一次并落库一次（分离纯计算与持久化）；
        `persist=False` 不写 `calc_results`/`calc_details`。无候选 / 负净额 /
        零数量等失败路径不落计算行。

        Returns:
            {"pricing_status": "determined"|"failed",
             "reason": str|None,
             "unit_price": float|None,
             "amount": float|None,
             "trace": {...}}
        """
        flags = self._amount_flags()
        raw_date = _date_key(price_date)
        date_fallback = raw_date is None
        on_date = raw_date or date.today().isoformat()
        if date_fallback:
            logger.warning(
                '[pricing_determination] 缺少业务日期，回落今日: %s', on_date)
        envelope = self._base_envelope(
            flags, raw_date, date_fallback,
            document_type=document_type, document_id=document_id,
            document_line_id=document_line_id)
        resolved_rule: Optional[Dict[str, Any]] = None

        def _fail(reason: str, *, trace: Optional[Dict[str, Any]] = None,
                  error_code: Optional[str] = None,
                  message: str = '') -> Dict[str, Any]:
            body = dict(envelope)
            if trace:
                body.update(trace)
            body['error'] = {
                'code': reason,
                'error_code': error_code,
                'message': message or reason,
            }
            if error_code:
                body['error_code'] = error_code
            return self._failed(reason, rule=resolved_rule, trace=body)

        try:
            qty_dec = parse_decimal(qty, field='pricing.qty', allow_none=True)
        except AmountError as exc:
            return _fail(REASON_ZERO_QTY, error_code=exc.__class__.__name__,
                         message=str(exc))
        if qty_dec is None or qty_dec <= 0:
            return _fail(REASON_ZERO_QTY)
        if item_id is None:
            return _fail(REASON_NO_CANDIDATE)

        resolved = self.resolve(
            sales_org_id=sales_org_id,
            order_type_id=order_type_id,
            price_date=price_date,
            currency=currency,
            preferred_rate_table_id=preferred_rate_table_id,
        )
        if (not resolved['matched']
                and resolved['reason'] == REASON_CURRENCY_MISMATCH):
            # 币种不符：按「允许折算」重解析，照常拿到价目表；
            # 汇率缺失在下方 FX 解析阶段显式失败（不按 1:1 静默折算）。
            resolved = self.resolve(
                sales_org_id=sales_org_id,
                order_type_id=order_type_id,
                price_date=price_date,
                currency=currency,
                preferred_rate_table_id=preferred_rate_table_id,
                allow_currency_conversion=True,
            )
        resolved_rule = resolved.get('rule')
        if not resolved['matched']:
            return _fail(resolved['reason'],
                         error_code=resolved.get('reason'))

        table = resolved['rate_table']
        table_currency = (table.get('currency') or '').strip().upper()
        order_code_raw = (str(currency).strip()
                          if currency is not None else '')
        order_currency = order_code_raw.upper()
        order_meta = self._currency_meta(
            currency if currency is not None else order_currency)
        table_meta = self._currency_meta(table_currency)
        if order_meta and order_meta.get('code'):
            order_currency = str(order_meta['code']).strip().upper()
        if table_meta and table_meta.get('code'):
            table_currency = str(table_meta['code']).strip().upper()

        amount_scale = normalize_decimals(
            (order_meta or {}).get('decimal_places'))
        price_scale = (
            flags.price_scale_default
            if flags.price_scale_default is not None else amount_scale)

        cross_currency = bool(
            table_currency and order_currency
            and table_currency != order_currency)
        fx_trace = None
        fx_legacy = None
        conv_rate: Optional[Decimal] = None
        fx_error_code = None
        fx_message = ''
        if cross_currency:
            (fx_trace, conv_rate, fx_legacy, fx_error_code,
             fx_message) = self._resolve_fx(
                table=table, table_currency=table_currency,
                table_meta=table_meta, order_currency=order_currency,
                order_meta=order_meta, on_date=on_date,
                exchange_rate=exchange_rate,
                exchange_rate_type=exchange_rate_type,
                exchange_rate_date=exchange_rate_date,
                flags=flags, amount_scale=amount_scale)

        lookup_trace: Dict[str, Any] = {
            'rule_code': (resolved_rule or {}).get('code'),
            'rate_table_code': table.get('code'),
            'procedure_code': resolved['procedure_code'],
            'sequence_code': resolved.get('sequence_code'),
            'candidates': 0,
            'resolution': RESOLUTION_PRECEDENCE,
            'group_decisions': [],
            'hit_ids': [],
            'weighted': False,
            'scales': [],
        }
        currency_trace: Dict[str, Any] = {
            'id': (order_meta or {}).get('id'),
            'code': order_currency or (order_meta or {}).get('code') or None,
            'decimals': amount_scale,
            'rounding': 'half_up',
            'role': 'document',
            'price_currency': table_currency or None,
        }
        envelope['lookup'] = lookup_trace
        envelope['currency'] = currency_trace
        envelope['fx'] = fx_trace

        trace: Dict[str, Any] = {
            'matched_rule_code': (resolved_rule or {}).get('code'),
            'rate_table_code': table.get('code'),
            'procedure_code': resolved['procedure_code'],
            'candidates': 0,
            'hit_ids': [],
            'result_id': None,
            'reason': None,
        }

        if cross_currency and conv_rate is None:
            trace['price_currency'] = table_currency
            currency_trace['error_code'] = fx_error_code
            return _fail(REASON_CURRENCY_MISMATCH, trace=trace,
                         error_code=fx_error_code, message=fx_message)

        tax_trace = self._resolve_tax_for_line(
            tax_code_id, raw_date, date_fallback)
        envelope['tax'] = tax_trace

        candidates = self.pricing.load_candidates(table['id'], valid_on=on_date)
        trace['candidates'] = len(candidates)
        lookup_trace['candidates'] = len(candidates)
        if not candidates:
            return _fail(REASON_NO_CANDIDATE, trace=trace,
                         error_code=REASON_NO_CANDIDATE)

        slot_keys = self._slot_keys(
            resolved['sequence_code'], item_id, customer_account_id,
            sales_org_id)
        use_split = (
            callable(getattr(self.pricing, 'calculate_line', None))
            and callable(getattr(self.pricing, 'persist_calculation', None)))
        hit_ids: List[Any] = []
        net_dec: Optional[Decimal] = None
        step_results: List[Dict[str, Any]] = []
        traces: List[Dict[str, Any]] = []
        subtotals: Dict[str, Any] = {}
        calc_trace: List[Dict[str, Any]] = []
        result_id: Optional[int] = None
        try:
            if use_split:
                calculation = self.pricing.calculate_line(
                    process_code=resolved['procedure_code'],
                    rate_table_id=table['id'],
                    slot_keys=slot_keys,
                    base=qty_dec,
                    sequence_code=resolved['sequence_code'],
                    valid_on=on_date,
                )
                hit_ids = list(calculation.hit_ids or [])
                net_dec = parse_decimal(calculation.net, field='pricing.net')
                step_results = list(
                    (calculation.calc or {}).get('step_results') or [])
                traces = list(calculation.lk_traces or [])
                subtotals = dict(
                    (calculation.calc or {}).get('subtotals') or {})
                calc_trace = list(
                    (calculation.calc or {}).get('trace') or [])
                if not hit_ids:
                    trace['reason'] = REASON_NO_CANDIDATE
                    trace['hit_ids'] = hit_ids
                    lookup_trace['hit_ids'] = hit_ids
                    return _fail(REASON_NO_CANDIDATE, trace=trace,
                                 error_code=REASON_NO_CANDIDATE)
                if net_dec < 0:
                    trace['reason'] = REASON_NEGATIVE_AMOUNT
                    trace['hit_ids'] = hit_ids
                    lookup_trace['hit_ids'] = hit_ids
                    return _fail(REASON_NEGATIVE_AMOUNT, trace=trace,
                                 error_code=REASON_NEGATIVE_AMOUNT)
                if persist and document_id is not None:
                    result_id = self.pricing.persist_calculation(
                        calculation,
                        document_type=document_type,
                        document_id=document_id,
                        document_line_id=document_line_id,
                    )
            else:
                common = dict(
                    process_code=resolved['procedure_code'],
                    rate_table_id=table['id'],
                    slot_keys=slot_keys,
                    base=float(qty_dec),
                    sequence_code=resolved['sequence_code'],
                    document_type=document_type,
                    document_id=document_id,
                    document_line_id=document_line_id,
                    valid_on=on_date,
                )
                # 兼容旧桩：先干跑，命中后再按需持久化（一次真实持久化）
                dry = self.pricing.price_line(persist=False, **common)
                hit_ids = list(dry.get('hit_ids') or [])
                net_dec = parse_decimal(
                    dry.get('net_amount', 0), field='pricing.net')
                if not hit_ids:
                    trace['reason'] = REASON_NO_CANDIDATE
                    return _fail(REASON_NO_CANDIDATE, trace=trace,
                                 error_code=REASON_NO_CANDIDATE)
                if net_dec < 0:
                    trace['reason'] = REASON_NEGATIVE_AMOUNT
                    return _fail(REASON_NEGATIVE_AMOUNT, trace=trace,
                                 error_code=REASON_NEGATIVE_AMOUNT)
                result = dry
                if persist and document_id is not None:
                    result = self.pricing.price_line(persist=True, **common)
                hit_ids = list(result.get('hit_ids') or hit_ids)
                net_dec = parse_decimal(
                    result.get('net_amount', net_dec), field='pricing.net')
                result_id = result.get('result_id')
                step_results = list(result.get('step_results') or [])
                traces = list(result.get('traces') or [])
                subtotals = dict(result.get('subtotals') or {})
                calc_trace = list(result.get('trace') or [])
        except (PricingError, ResolutionError, CalculationError,
                AmountError) as exc:
            logger.info('[pricing_determination] 取价不可完成：%s', exc)
            trace['reason'] = REASON_NO_CANDIDATE
            return _fail(REASON_NO_CANDIDATE, trace=trace,
                         error_code=exc.__class__.__name__,
                         message=str(exc))

        table_amount_dec = net_dec
        if cross_currency:
            amount_dec = round_by_mode(
                table_amount_dec * conv_rate, amount_scale, 'half_up')
            trace.update(fx_legacy or {})
            trace['table_amount'] = to_api_number(table_amount_dec)
        else:
            amount_dec = net_dec
            trace['exchange_rate'] = None

        unit_price_dec = round_by_mode(
            amount_dec / qty_dec, price_scale, 'half_up')
        adjustment_dec = (
            round_by_mode(qty_dec * unit_price_dec, amount_scale, 'half_up')
            - amount_dec)

        discount_dec, surcharge_dec = self._adjustment_decimals(step_results)
        discount_trace = round_by_mode(discount_dec, amount_scale, 'half_up')
        surcharge_trace = round_by_mode(surcharge_dec, amount_scale, 'half_up')
        adjustment_amounts = self._adjustment_amounts(
            step_results, amount_scale)

        tax_amount_dec = None
        gross_amount_dec = None
        tax_mode = 'half_up'
        if (tax_trace and not tax_trace.get('error_code')
                and tax_trace.get('rate_percent') is not None):
            tax_mode = canonical_mode(
                tax_trace.get('rounding'), strict=False,
                default='half_up') or 'half_up'
            tax_rate_dec = parse_decimal(
                tax_trace.get('rate_percent'),
                field='pricing.tax.rate_percent')
            tax_amount_dec = round_by_mode(
                amount_dec * tax_rate_dec / Decimal('100'),
                amount_scale, tax_mode)
            gross_amount_dec = amount_dec + tax_amount_dec

        scales = [s for t in traces for s in (t.get('scales') or [])]
        trace['hit_ids'] = hit_ids
        trace['result_id'] = result_id
        trace['reason'] = None
        trace['scales'] = scales
        trace.update(adjustment_amounts)
        lookup_trace['hit_ids'] = hit_ids
        lookup_trace['scales'] = scales

        calc_steps = [self._step_trace(sr) for sr in step_results]
        subtotals_trace: Dict[str, Any] = {}
        for key, value in (subtotals or {}).items():
            try:
                subtotals_trace[str(key)] = to_trace_string(
                    parse_decimal(value, field='pricing.subtotal'))
            except AmountError:
                subtotals_trace[str(key)] = str(value)

        envelope['calc'] = {
            'base': to_trace_string(qty_dec),
            'steps': calc_steps,
            'subtotals': subtotals_trace,
            'trace': calc_trace,
        }
        envelope['amounts'] = {
            'unit_price': to_trace_string(unit_price_dec),
            'price_scale': price_scale,
            'price_rounding_adjustment': to_trace_string(adjustment_dec),
            'line_amount': to_trace_string(amount_dec),
            'discount_amount': to_trace_string(discount_trace),
            'surcharge_amount': to_trace_string(surcharge_trace),
            'net_amount': to_trace_string(amount_dec),
            'tax_amount': (
                to_trace_string(tax_amount_dec)
                if tax_amount_dec is not None else None),
            'gross_amount': (
                to_trace_string(gross_amount_dec)
                if gross_amount_dec is not None else None),
            'scale': amount_scale,
            'rounding': 'half_up',
            'tax_rounding': tax_mode,
        }
        final_trace = dict(envelope)
        final_trace.update(trace)
        return {
            'pricing_status': 'determined',
            'reason': None,
            'unit_price': to_api_number(unit_price_dec),
            'amount': to_api_number(amount_dec),
            'trace': final_trace,
        }

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _slot_keys(self, sequence_code: Optional[str], item_id: Any,
                   customer_account_id: Any,
                   sales_org_id: Any = None) -> List[Optional[Dict[str, Any]]]:
        """按查找序列逐槽构造键值（W2-F · R-KEY-1~3；v152 增组织维度）。

        每槽按其 `key_schema.key_fields` 填因子值；任一因子在本行无值时该槽位置
        `None`（查找引擎跳过该槽，顺序不变）。无法解析序列/键表时退回单槽物料键，
        与波次 1 的既有权口径一致（R-KEY-3）。

        【v152】`sales_org_id` 以因子名 `org_id` 注入 —— 序列首槽若声明了
        `org_id`（KS_ORG_ITEM / KS_ORG_CUST_ITEM），按组织精确匹配；本行无
        销售组织时该槽为 `None` 被跳过，落回物料/客户槽（零回归）。

        【v153 / B4】`customer_group_id` 以同名字段注入 —— 组槽（KS_GROUP_ITEM）
        声明了 `customer_group_id`；客户不属于任何组时该槽为 `None` 被跳过，
        落回客户 / 物料槽（零回归）。
        """
        fallback: List[Optional[Dict[str, Any]]] = [{'item_id': item_id}]
        if not sequence_code:
            return fallback
        row = self._scoped_one(
            'lookup_sequences',
            'SELECT steps FROM lookup_sequences WHERE code = ?', [sequence_code])
        # [CPQ T4] steps 结构校验：坏步骤丢弃并告警，正常数据行为不变
        steps, step_errors, step_warnings = normalize_steps(
            (row or {}).get('steps'), source='lookup_sequence:%s' % sequence_code)
        for message in step_warnings + step_errors:
            logger.warning('[pricing_determination] %s', message)
        if not steps:
            return fallback

        values = {'item_id': item_id, 'customer_account_id': customer_account_id,
                  'org_id': sales_org_id,
                  'customer_group_id': self._customer_group_id(
                      customer_account_id)}
        slots: List[Optional[Dict[str, Any]]] = []
        for step in sorted(steps, key=lambda s: self._int(
                (s or {}).get('seq'), 10 ** 9)):
            schema = self._one(
                'SELECT key_fields FROM key_schemas WHERE id = ?',
                [(step or {}).get('key_schema_id')])
            fields = self._json_list((schema or {}).get('key_fields'))
            keys: Optional[Dict[str, Any]] = {}
            for field in fields:
                value = values.get(field)
                if value is None or value == '':
                    keys = None
                    break
                keys[field] = value
            # 空键表或未知因子 → 该槽无从比对，与"无值"同处理
            slots.append(keys or None)
        return slots or fallback

    def _customer_group_id(self, customer_account_id: Any) -> Optional[int]:
        """客户账户 → 业务伙伴组（T2.3 / B4）。

        组的唯一挂载点是关系层（`party_relations.group_id`），账户经
        `relation_id` 指向关系行。无账户 / 无关系 / 无组 / 查询失败
        （如表未建）一律返回 `None` —— 该槽位被跳过，不阻断取价。
        """
        if customer_account_id is None or customer_account_id == '':
            return None
        try:
            ca_clause, ca_params = tenant_condition(
                'customer_accounts', self.ds, column_prefix='ca.')
            pr_clause, pr_params = tenant_condition(
                'party_relations', self.ds, column_prefix='pr.')
            ca_extra = (' AND ' + ca_clause) if ca_clause else ''
            pr_extra = (' AND ' + pr_clause) if pr_clause else ''
            row = self._one(
                'SELECT pr.group_id FROM customer_accounts ca'
                ' JOIN party_relations pr ON pr.id = ca.relation_id'
                ' WHERE ca.id = ?' + ca_extra + pr_extra,
                [customer_account_id] + ca_params + pr_params)
        except Exception:       # 表未建 / 查询失败 → 该槽跳过（不阻断取价）
            return None
        group_id = (row or {}).get('group_id')
        if group_id is None or group_id == '':
            return None
        return group_id

    def _base_envelope(self, flags, raw_date: Optional[str],
                       date_fallback: bool, *, document_type: str,
                       document_id: Any,
                       document_line_id: Any) -> Dict[str, Any]:
        """构造 `amount-trace.v1` 统一 envelope（§4.3 / FR-014）。"""
        return {
            'schema_version': TRACE_SCHEMA_VERSION,
            'formula_version': (
                FORMULA_VERSION_INCLUSIVE_TAX
                if flags.inclusive_tax_first else FORMULA_VERSION_BASE),
            'flags': flags.as_dict(),
            'document': {
                'type': document_type,
                'id': document_id,
                'line_id': document_line_id,
                'business_date': raw_date,
                'date_fallback': bool(date_fallback),
            },
            'currency': None,
            'fx': None,
            'tax': None,
            'lookup': None,
            'calc': None,
            'amounts': None,
            'allocation': None,
            'promotion': None,
            'uom': None,
            'rounding_adjustments': [],
            'snapshot': None,
            'diagnostics': {'warnings': []},
            'error': None,
        }

    def _amount_flags(self):
        """解析金额开关；控制参数表缺失等异常时回落 env/默认（不阻断取价）。"""
        try:
            return resolve_amount_flags(self.ds, strict=False)
        except Exception as exc:  # noqa: BLE001 - 配置不可用不得阻断取价
            logger.warning(
                '[pricing_determination] 金额开关解析失败，回落默认: %s', exc)
            return resolve_amount_flags(None, strict=False)

    def _currency_meta(self, code_or_id: Any) -> Optional[Dict[str, Any]]:
        if code_or_id is None or str(code_or_id).strip() == '':
            return None
        try:
            return resolve_currency_meta(self.ds, code_or_id)
        except Exception as exc:  # noqa: BLE001 - 旧库缺表不阻断取价
            logger.warning(
                '[pricing_determination] 币种元数据查询失败(%s): %s',
                code_or_id, exc)
            return None

    def _resolve_fx(self, *, table: Dict[str, Any],
                    table_currency: str, table_meta: Optional[Dict[str, Any]],
                    order_currency: str,
                    order_meta: Optional[Dict[str, Any]], on_date: str,
                    exchange_rate: Any, exchange_rate_type: Optional[str],
                    exchange_rate_date: Any, flags,
                    amount_scale: int):
        """解析跨币种汇率（FR-012）：caller override 优先，否则 resolver。

        Returns:
            (fx_trace, conv_rate, legacy_trace, error_code, message)
            `conv_rate` 为「价目表币种 → 订单币种」换算系数（amount × rate）。
        """
        legacy_date = _date_key(exchange_rate_date) or on_date
        base_trace: Dict[str, Any] = {
            'from_currency': table_currency,
            'to_currency': order_currency,
            'rate': None,
            'direction': None,
            'rate_type': exchange_rate_type,
            'rate_date': on_date,
            'rate_date_policy': flags.rate_date_policy,
            'valid_from': None,
            'row_id': None,
            'target_scale': amount_scale,
            'rounding': 'half_up',
            'source': 'resolver',
            'triangulated': False,
            'legs': [],
        }

        # 1) 兼容参数：调用方显式 override（1 订单币种 = exchange_rate 表币种）
        override_dec: Optional[Decimal] = None
        if exchange_rate is not None and str(exchange_rate).strip() != '':
            try:
                override_dec = parse_decimal(
                    exchange_rate, field='pricing.exchange_rate',
                    allow_none=True)
            except AmountError:
                override_dec = None
        if override_dec is not None and override_dec > 0:
            conv_rate = (Decimal(1) / override_dec).quantize(
                Decimal(1).scaleb(-INVERSE_RATE_SCALE),
                rounding=ROUND_HALF_UP)
            fx_trace = dict(base_trace)
            fx_trace.update({
                'rate': to_trace_string(override_dec),
                'direction': 'caller_override',
                'rate_type': exchange_rate_type,
                'rate_date': on_date,
                'valid_from': None,
                'row_id': None,
                'source': 'caller_override',
                'raw_rate': to_trace_string(override_dec),
            })
            fx_legacy = {
                'exchange_rate': to_api_number(override_dec),
                'exchange_rate_type': exchange_rate_type,
                'exchange_rate_date': legacy_date,
                'currency_converted': True,
                'price_currency': table_currency,
            }
            return fx_trace, conv_rate, fx_legacy, None, ''

        # 2) 统一走 currency_convert（表 → 单，支持 direct / inverse）
        from_key = (table_meta or {}).get('id') or table_currency or (
            table or {}).get('currency')
        to_key = (order_meta or {}).get('id') or order_currency
        error_code: Optional[str] = None
        message = ''
        detail = None
        try:
            detail = resolve_rate_detail(
                self.ds, from_key, to_key, rate_date=on_date)
        except Exception as exc:  # noqa: BLE001 - 缺表/异常按无汇率降级
            error_code = exc.__class__.__name__
            message = str(exc)
            logger.warning('[pricing_determination] 汇率解析失败: %s', exc)
        if detail is None and error_code is None:
            error_code = 'CurrencyRateMissing'
            message = '缺少汇率: %s -> %s @ %s' % (
                table_currency, order_currency, on_date)
        conv_rate: Optional[Decimal] = None
        if detail is not None:
            try:
                conv_rate = parse_decimal(
                    detail.get('rate'), field='pricing.fx.rate')
            except AmountError as exc:
                error_code = exc.__class__.__name__
                message = str(exc)
                detail = None
            if detail is not None and (conv_rate is None or conv_rate <= 0):
                error_code = 'CurrencyRateMissing'
                message = '汇率非法: %r' % (detail.get('rate'),)
                detail = None
                conv_rate = None
        if detail is None:
            fx_trace = dict(base_trace)
            fx_trace['error_code'] = error_code
            return fx_trace, None, None, error_code, message

        direction = detail.get('direction')
        fx_trace = dict(base_trace)
        fx_trace.update({
            'rate': to_trace_string(conv_rate),
            'direction': direction,
            'rate_type': detail.get('rate_type'),
            'valid_from': detail.get('valid_from') or None,
            'row_id': detail.get('row_id'),
            'source': 'resolver',
        })
        if direction == 'inverse':
            fx_trace['raw_rate'] = to_trace_string(detail.get('raw_rate'))
            fx_trace['quantized_scale'] = detail.get(
                'quantized_scale', INVERSE_RATE_SCALE)
            legacy_rate = detail.get('raw_rate')
        elif direction == 'same':
            legacy_rate = Decimal(1)
        else:
            legacy_rate = (Decimal(1) / conv_rate).quantize(
                Decimal(1).scaleb(-INVERSE_RATE_SCALE),
                rounding=ROUND_HALF_UP)
        fx_legacy = {
            'exchange_rate': to_api_number(legacy_rate),
            'exchange_rate_type': detail.get('rate_type'),
            'exchange_rate_date': legacy_date,
            'currency_converted': True,
            'price_currency': table_currency,
        }
        return fx_trace, conv_rate, fx_legacy, None, ''

    def _resolve_tax_for_line(self, tax_code_id: Any, raw_date: Optional[str],
                              date_fallback: bool) -> Optional[Dict[str, Any]]:
        """行级税率上下文（FR-013）：无税码返回 None；解析失败降级留痕。"""
        if tax_code_id in (None, ''):
            return None
        try:
            ctx = resolve_tax_context(self.ds, tax_code_id, raw_date)
        except Exception as exc:  # noqa: BLE001 - 缺表/异常不阻断取价
            logger.warning('[pricing_determination] 税率解析失败: %s', exc)
            return {
                'tax_code_id': tax_code_id,
                'tax_rate_id': None,
                'rate_row_id': None,
                'rate_percent': None,
                'effective_from': None,
                'effective_to': None,
                'rounding': None,
                'rounding_level': 'line',
                'mode': 'exclusive',
                'on_date': raw_date,
                'date_fallback': bool(date_fallback),
                'groups': [],
                'error_code': exc.__class__.__name__,
            }
        if ctx is None:
            return {
                'tax_code_id': tax_code_id,
                'tax_rate_id': None,
                'rate_row_id': None,
                'rate_percent': None,
                'effective_from': None,
                'effective_to': None,
                'rounding': None,
                'rounding_level': 'line',
                'mode': 'exclusive',
                'on_date': raw_date,
                'date_fallback': bool(date_fallback),
                'groups': [],
                'error_code': 'TAX_RATE_MISSING',
            }
        return {
            'tax_code_id': tax_code_id,
            'tax_rate_id': ctx.get('tax_rate_id'),
            'rate_row_id': ctx.get('tax_rate_id'),
            'rate_percent': to_trace_string(ctx.get('rate_percent')),
            'effective_from': ctx.get('effective_from'),
            'effective_to': ctx.get('effective_to'),
            'rounding': (
                canonical_mode(ctx.get('rounding'), strict=False,
                               default=None) or 'half_up'),
            'rounding_level': ctx.get('tax_rounding_level') or 'line',
            'mode': 'exclusive',
            'on_date': ctx.get('on_date'),
            'date_fallback': bool(ctx.get('date_fallback')),
            'groups': [],
            'error_code': None,
        }

    @staticmethod
    def _step_trace(step_result: Dict[str, Any]) -> Dict[str, Any]:
        """单个计算步骤的 trace 输出（金额统一十进制字符串，FR-014）。"""
        def _amount(sr: Dict[str, Any], key: str) -> Optional[str]:
            raw = sr.get(key + '_trace')
            if raw is None:
                raw = sr.get(key)
            if raw is None:
                return None
            try:
                return to_trace_string(parse_decimal(raw, field='pricing.step'))
            except AmountError:
                return raw
        return {
            'seq': step_result.get('seq'),
            'element_type': step_result.get('element_type'),
            'rate_type': step_result.get('rate_type'),
            'amount': _amount(step_result, 'amount'),
            'running_net_amount': _amount(
                step_result, 'running_net_amount'),
            'subtotal_key': step_result.get('subtotal_key'),
            'skip_running_price': step_result.get('skip_running_price'),
            'skipped': bool(step_result.get('skipped')),
            'skip_reason': step_result.get('skip_reason'),
        }

    @staticmethod
    def _adjustment_decimals(
            step_results: List[Dict[str, Any]]) -> Tuple[Decimal, Decimal]:
        """按步骤的净额变化计算折扣 / 附加费（Decimal 口径，W2-C）。"""
        discount = Decimal('0')
        surcharge = Decimal('0')
        prev = Decimal('0')
        for sr in step_results:
            if sr.get('skipped'):
                continue
            raw = sr.get('running_net_amount_trace')
            if raw is None:
                raw = sr.get('running_net_amount')
            try:
                net = parse_decimal(
                    raw, field='pricing.running_net_amount')
            except AmountError:
                net = Decimal('0')
            rate_type = sr.get('rate_type')
            if rate_type == RATE_TYPE_DISCOUNT:
                discount += prev - net
            elif rate_type == RATE_TYPE_SURCHARGE:
                surcharge += net - prev
            prev = net
        return discount, surcharge

    @classmethod
    def _adjustment_amounts(
            cls, step_results: List[Dict[str, Any]],
            decimals: Any = 2) -> Dict[str, float]:
        """按步骤净额变化汇总折扣 / 附加费金额（W2-C，Decimal 统一舍入）。"""
        discount, surcharge = cls._adjustment_decimals(step_results)
        scale = normalize_decimals(decimals)
        return {
            'discount_amount': to_api_number(
                round_by_mode(discount, scale, 'half_up')),
            'surcharge_amount': to_api_number(
                round_by_mode(surcharge, scale, 'half_up')),
        }

    @staticmethod
    def _json_list(raw: Any) -> List[Any]:
        if isinstance(raw, list):
            return raw
        if not raw:
            return []
        try:
            loaded = json.loads(raw)
        except (TypeError, ValueError):
            return []
        return loaded if isinstance(loaded, list) else []

    @staticmethod
    def _int(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _miss(reason: str, rule: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            'matched': False,
            'reason': reason,
            'rule': rule,
            'rate_table': None,
            'procedure_code': None,
            'sequence_code': None,
        }

    @staticmethod
    def _failed(reason: str, rule: Optional[Dict[str, Any]] = None,
                trace: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        out_trace = trace or {}
        out_trace.setdefault('matched_rule_code', (rule or {}).get('code'))
        out_trace.setdefault('rate_table_code', None)
        out_trace.setdefault('procedure_code', None)
        out_trace.setdefault('candidates', 0)
        out_trace.setdefault('hit_ids', [])
        out_trace.setdefault('result_id', None)
        out_trace.setdefault('scales', [])
        out_trace['reason'] = reason
        return {
            'pricing_status': 'failed',
            'reason': reason,
            'unit_price': None,
            'amount': None,
            'trace': out_trace,
        }

    def _query(self, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
        return self.ds.query(sql, params)

    def _one(self, sql: str, params: List[Any]) -> Optional[Dict[str, Any]]:
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def _scoped_query(self, table: str, sql: str,
                      params: List[Any]) -> List[Dict[str, Any]]:
        scoped_sql, scoped_params = apply_tenant_scope(
            sql, params, table, data_source=self.ds)
        return self.ds.query(scoped_sql, scoped_params)

    def _scoped_one(self, table: str, sql: str,
                    params: List[Any]) -> Optional[Dict[str, Any]]:
        rows = self._scoped_query(table, sql, params)
        return rows[0] if rows else None
