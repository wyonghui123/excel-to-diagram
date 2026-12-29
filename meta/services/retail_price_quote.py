# -*- coding: utf-8 -*-
"""零售门店行级取价编排（唯一编排入口）。

口径（D-R37 / SSOT）:
  · 算法真源不变：基础价走 ``PricingDeterminationService.resolve`` +
    ``PricingService.price_line``（门店价查找序列 ``LK_STORE_ITEM``：门店价优先、
    缺失回落基础价）；促销只在基础价上叠加，由 ``PromotionService.evaluate_line``
    单一入口求值；本模块只做入参归一与编排，不写价格算法、不落库；
  · ``GET /prices`` 与离线价差评估共用本编排，禁止两份。
  · **金额口径（WP5 / FR-018）**：全部金额 / 价格 / 折扣用 Decimal；行净额由
    ``promotion_evaluator.compute_line_net`` 共享计算；精度默认 2 位（可显式给
    ``decimals`` 或按 ``currency`` 解析币种小数位），舍入默认 ``half_up``；
    负净额政策显式并逐行标记 ``negative_net_clamped``，顶层输出 ``amount_context``。
    对外输出仍在边界经 ``to_api_number`` 转回 JSON 数值，保持键名兼容。
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.amount_types import to_api_number, to_trace_string
from meta.core.calc_procedure_executor import CalculationError
from meta.core.coercion import as_decimal, as_int
from meta.core.currency_convert import resolve_currency_meta
from meta.core.lookup_resolver import ResolutionError
from meta.core.lookup_sequence_validator import normalize_steps
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    canonical_mode,
    normalize_decimals,
    round_amount,
)
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.pricing_determination_service import (
    PricingDeterminationService,
)
from meta.services.pricing_service import PricingError, PricingService
from meta.services.promotion_evaluator import (
    NEGATIVE_NET_CLAMP,
    NEGATIVE_NET_POLICIES,
    compute_line_net,
)
from meta.services.promotion_service import PromotionService
from meta.services.retail_availability_service import RetailAvailabilityService

#: 门店价查找序列（pricing 种子：门店 × 物料 → 物料）
STORE_LOOKUP_SEQUENCE = 'LK_STORE_ITEM'

_CENT = Decimal('0.01')
_ZERO = Decimal('0')


def _date_text(at: Any) -> Optional[str]:
    text = str(at or '').strip()[:10]
    return text or None


def _slot_keys(pricing, sequence_code, values):
    """按序列槽位与 ``key_schemas.key_fields`` 组键（缺因子即该槽跳过）。"""
    if not sequence_code:
        return [{'item_id': values.get('item_id')}]
    rows = tenant_scoped_query(
        pricing.ds,
        'SELECT steps FROM lookup_sequences WHERE code = ?', [sequence_code])
    row = rows[0] if rows else None
    steps, _errors, _warnings = normalize_steps(
        (row or {}).get('steps'), source='lookup_sequence:%s' % sequence_code)
    slots = []
    for step in steps:
        schema = pricing._one('SELECT key_fields FROM key_schemas WHERE id = ?',
                              [step.get('key_schema_id')])
        try:
            fields = json.loads((schema or {}).get('key_fields') or '[]')
        except (TypeError, ValueError):
            fields = []
        keys = {}
        for field in fields:
            value = values.get(field)
            if value in (None, ''):
                keys = None
                break
            keys[field] = value
        slots.append(keys)
    return slots


def _base_price(pricing, resolved, store_id, item_id, at, *,
                decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                rounding: Any = 'half_up'):
    """基础价：门店价优先、缺失回落基础价（门店价真源 = rate_record，D-R36）。

    直接复用 ``PricingService.price_line``（取价唯一链路），只把查找序列换成
    ``LK_STORE_ITEM`` 并在槽位里带上门店；不新写取价算法、不落库。
    金额为 Decimal，按显式精度 / 模式舍入（不再用 Python ``round``）。
    """
    if not resolved.get('matched'):
        return {'unit_price': None, 'reason': resolved.get('reason')}
    table = resolved.get('rate_table') or {}
    sequence_code = (STORE_LOOKUP_SEQUENCE
                     if pricing.pricing.get_sequence(STORE_LOOKUP_SEQUENCE)
                     else resolved.get('sequence_code'))
    slots = _slot_keys(pricing, sequence_code,
                       {'location_id': store_id, 'item_id': item_id})
    try:
        result = PricingService(pricing.ds).price_line(
            process_code=resolved['procedure_code'],
            rate_table_id=table['id'],
            slot_keys=slots,
            base=1,
            sequence_code=sequence_code,
            valid_on=_date_text(at),
            persist=False,
        )
    except (PricingError, ResolutionError, CalculationError):
        return {'unit_price': None, 'reason': 'NO_CANDIDATE'}
    if not result.get('hit_ids'):
        return {'unit_price': None, 'reason': 'NO_CANDIDATE'}
    traces = result.get('traces') or []
    source = 'store' if traces and traces[0].get('hit_ids') else 'base'
    raw_price = as_decimal(result.get('net_amount'), _ZERO)
    if raw_price is None or not raw_price.is_finite():
        raw_price = _ZERO
    decimals_value = normalize_decimals(decimals, DEFAULT_AMOUNT_DECIMALS)
    rounding_value = (canonical_mode(rounding, strict=False, default='half_up')
                      or 'half_up')
    return {
        'unit_price': round_amount(raw_price, decimals_value, rounding_value),
        'reason': None,
        'price_source': source,
    }


def _line_net(base_price: Any, quantity: Any, discount_amount: Any, *,
              decimals: Any = DEFAULT_AMOUNT_DECIMALS,
              rounding: Any = 'half_up',
              negative_net_policy: Any = NEGATIVE_NET_CLAMP) -> Decimal:
    """兼容包装：行净额委托 ``promotion_evaluator.compute_line_net``。"""
    net, _clamped = compute_line_net(
        base_price, quantity, discount_amount,
        decimals=decimals, rounding=rounding,
        negative_net_policy=negative_net_policy)
    return net


def _resolve_amount_context(ds, currency: Any, decimals: Any,
                            rounding: Any,
                            negative_net_policy: Any
                            ) -> Tuple[int, str, str, str, Optional[str]]:
    """解析报价金额上下文：精度 / 舍入 / 负净额政策 / 精度来源 / 币种码。"""
    policy = str(negative_net_policy or '').strip() or NEGATIVE_NET_CLAMP
    if policy not in NEGATIVE_NET_POLICIES:
        raise ValueError('未知负净额政策: %r（允许 %s）'
                         % (policy, '/'.join(sorted(NEGATIVE_NET_POLICIES))))
    rounding_value = (canonical_mode(rounding, strict=False, default='half_up')
                      or 'half_up')
    currency_code: Optional[str] = None
    source = 'default'
    decimals_value = DEFAULT_AMOUNT_DECIMALS
    if decimals not in (None, ''):
        decimals_value = normalize_decimals(decimals, DEFAULT_AMOUNT_DECIMALS)
        source = 'argument'
    elif currency not in (None, ''):
        try:
            meta = resolve_currency_meta(ds, currency)
        except Exception:  # noqa: BLE001 - 币种表缺失/租户异常按默认精度降级
            meta = None
        if meta:
            decimals_value = normalize_decimals(
                meta.get('decimal_places'), DEFAULT_AMOUNT_DECIMALS)
            currency_code = meta.get('code')
            source = 'currency'
    return decimals_value, rounding_value, policy, source, currency_code


def quote_lines(ds, *, store_id: Any,
                lines: Sequence[Dict[str, Any]],
                at: Any = None,
                currency: Any = None,
                decimals: Any = None,
                rounding: Any = 'half_up',
                negative_net_policy: Any = NEGATIVE_NET_CLAMP) -> Dict[str, Any]:
    """行级参考取价（唯一编排）：返回逐行参考价与参考净额合计。

    Args:
        ds: 数据源（平台 DataSource）。
        store_id: 门店 id。
        lines: ``[{item_id, quantity=1, at=...}]``；行级 ``at`` 缺省用总 ``at``。
        at: 求值 / 取价日期时刻（缺省当天）。
        currency: 可选币种 id / code；用于解析 ``decimal_places``（未显式给
            ``decimals`` 时生效）。
        decimals: 可选的金额精度覆盖（0~8；缺省按币种或 2）。
        rounding: 舍入模式（缺省 ``half_up``；兼容旧别名映射规范模式）。
        negative_net_policy: 负净额政策（默认夹零并标记）。
    Returns:
        ``{store_id, at, items: [...], reference_net, pricing_failed,
        amount_context}``；任一行 ``pricing_status != 'determined'`` →
        ``reference_net=None``、``pricing_failed=True``。
    """
    decimals_value, rounding_value, policy, decimals_source, currency_code = (
        _resolve_amount_context(
            ds, currency, decimals, rounding, negative_net_policy))
    amount_context = {
        'decimals': decimals_value,
        'rounding': rounding_value,
        'negative_net_policy': policy,
        'source': decimals_source,
    }
    if currency_code:
        amount_context['currency'] = currency_code

    store = RetailAvailabilityService(ds).require_store(as_int(store_id))
    sales_org_id = as_int(store.get('org_id'))
    pricing = PricingDeterminationService(ds)
    promotions = PromotionService(ds)

    resolved_cache: Dict[Optional[str], Dict[str, Any]] = {}
    items: List[Dict[str, Any]] = []
    reference_net = _ZERO
    pricing_failed = False

    for raw in lines or ():
        raw = dict(raw or {})
        item_id = as_int(raw.get('item_id'))
        if not item_id:
            continue
        quantity_dec = as_decimal(raw.get('quantity'), Decimal('1'))
        if (quantity_dec is None or not quantity_dec.is_finite()
                or quantity_dec <= _ZERO):
            quantity_dec = Decimal('1')
        quantity = to_api_number(quantity_dec)
        line_at = raw.get('at') or at
        cache_key = str(line_at or '')
        if cache_key not in resolved_cache:
            resolved_cache[cache_key] = pricing.resolve(
                sales_org_id=sales_org_id, price_date=line_at)
        resolved = resolved_cache[cache_key]
        base = _base_price(
            pricing, resolved, as_int(store_id), item_id, line_at,
            decimals=decimals_value, rounding=rounding_value)
        base_price = base.get('unit_price')
        if base_price is None:
            pricing_failed = True
            items.append({
                'item_id': item_id,
                'quantity': quantity,
                'base_price': None,
                'base_price_source': None,
                'pricing_status': 'failed',
                'reason': base.get('reason'),
                'unit_price': None,
                'price_source': None,
                'discount_amount': 0.0,
                'promotion_hits': [],
                'line_net': None,
                'negative_net_clamped': False,
            })
            continue
        priced = promotions.evaluate_line(
            base_price=base_price, qty=quantity_dec, at=line_at,
            store_id=store_id, item_id=item_id,
            decimals=decimals_value, rounding=rounding_value,
            negative_net_policy=policy)
        discount_dec = as_decimal(priced.get('discount_amount_trace'), None)
        if discount_dec is None:
            discount_dec = as_decimal(priced.get('discount_amount'), _ZERO)
            if discount_dec is None or not discount_dec.is_finite():
                discount_dec = _ZERO
        line_net, clamped = compute_line_net(
            base_price, quantity_dec, discount_dec,
            decimals=decimals_value, rounding=rounding_value,
            negative_net_policy=policy)
        reference_net += line_net
        items.append({
            'item_id': item_id,
            'quantity': quantity,
            'base_price': to_api_number(base_price),
            'base_price_source': base.get('price_source'),
            'pricing_status': 'determined',
            'reason': None,
            'unit_price': priced.get('unit_price'),
            'price_source': priced.get('price_source'),
            'discount_amount': priced.get('discount_amount'),
            'promotion_hits': priced.get('promotion_hits') or [],
            'line_net': to_api_number(line_net),
            'line_net_trace': to_trace_string(line_net),
            'negative_net_clamped': clamped,
        })

    reference_net_out = None
    if not pricing_failed:
        reference_net_out = to_api_number(round_amount(
            reference_net, decimals_value, rounding_value))
    return {
        'store_id': as_int(store_id),
        'at': at,
        'items': items,
        'reference_net': reference_net_out,
        'pricing_failed': pricing_failed,
        'amount_context': amount_context,
    }


__all__ = ('STORE_LOOKUP_SEQUENCE', 'quote_lines')
