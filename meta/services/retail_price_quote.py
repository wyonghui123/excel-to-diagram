# -*- coding: utf-8 -*-
"""零售门店行级取价编排（唯一编排入口）。

口径（D-R37 / SSOT）:
  · 算法真源不变：基础价走 ``PricingDeterminationService.resolve`` +
    ``PricingService.price_line``（门店价查找序列 ``LK_STORE_ITEM``：门店价优先、
    缺失回落基础价）；促销只在基础价上叠加，由 ``PromotionService.evaluate_line``
    单一入口求值；本模块只做入参归一与编排，不写价格算法、不落库；
  · ``GET /prices`` 与离线价差评估共用本编排，禁止两份。
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.core.calc_procedure_executor import CalculationError
from meta.core.coercion import as_float, as_int
from meta.core.lookup_resolver import ResolutionError
from meta.core.lookup_sequence_validator import normalize_steps
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.pricing_determination_service import (
    PricingDeterminationService,
)
from meta.services.pricing_service import PricingError, PricingService
from meta.services.promotion_service import PromotionService
from meta.services.retail_availability_service import RetailAvailabilityService

#: 门店价查找序列（pricing 种子：门店 × 物料 → 物料）
STORE_LOOKUP_SEQUENCE = 'LK_STORE_ITEM'

_CENT = Decimal('0.01')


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


def _base_price(pricing, resolved, store_id, item_id, at):
    """基础价：门店价优先、缺失回落基础价（门店价真源 = rate_record，D-R36）。

    直接复用 ``PricingService.price_line``（取价唯一链路），只把查找序列换成
    ``LK_STORE_ITEM`` 并在槽位里带上门店；不新写取价算法、不落库。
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
    return {
        'unit_price': round(float(result.get('net_amount') or 0.0), 2),
        'reason': None,
        'price_source': source,
    }


def _line_net(base_price: float, quantity: float, discount_amount: float) -> float:
    gross = Decimal(str(base_price)) * Decimal(str(quantity))
    discount = Decimal(str(discount_amount or 0))
    net = gross - discount
    if net < 0:
        net = Decimal('0')
    return float(net.quantize(_CENT, rounding=ROUND_HALF_UP))


def quote_lines(ds, *, store_id: Any,
                lines: Sequence[Dict[str, Any]],
                at: Any = None) -> Dict[str, Any]:
    """行级参考取价（唯一编排）：返回逐行参考价与参考净额合计。

    Args:
        ds: 数据源（平台 DataSource）。
        store_id: 门店 id。
        lines: ``[{item_id, quantity=1, at=...}]``；行级 ``at`` 缺省用总 ``at``。
        at: 求值 / 取价日期时刻（缺省当天）。
    Returns:
        ``{store_id, at, items: [...], reference_net, pricing_failed}``；
        任一行 ``pricing_status != 'determined'`` → ``reference_net=None``、
        ``pricing_failed=True``。
    """
    store = RetailAvailabilityService(ds).require_store(as_int(store_id))
    sales_org_id = as_int(store.get('org_id'))
    pricing = PricingDeterminationService(ds)
    promotions = PromotionService(ds)

    resolved_cache: Dict[Optional[str], Dict[str, Any]] = {}
    items: List[Dict[str, Any]] = []
    reference_net = Decimal('0')
    pricing_failed = False

    for raw in lines or ():
        raw = dict(raw or {})
        item_id = as_int(raw.get('item_id'))
        if not item_id:
            continue
        quantity = as_float(raw.get('quantity'), 1.0)
        if not quantity or quantity <= 0:
            quantity = 1.0
        line_at = raw.get('at') or at
        cache_key = str(line_at or '')
        if cache_key not in resolved_cache:
            resolved_cache[cache_key] = pricing.resolve(
                sales_org_id=sales_org_id, price_date=line_at)
        resolved = resolved_cache[cache_key]
        base = _base_price(pricing, resolved, as_int(store_id), item_id, line_at)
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
            })
            continue
        priced = promotions.evaluate_line(
            base_price=base_price, qty=quantity, at=line_at,
            store_id=store_id, item_id=item_id)
        line_net = _line_net(base_price, quantity,
                             priced.get('discount_amount') or 0.0)
        reference_net += Decimal(str(line_net))
        items.append({
            'item_id': item_id,
            'quantity': quantity,
            'base_price': base_price,
            'base_price_source': base.get('price_source'),
            'pricing_status': 'determined',
            'reason': None,
            'unit_price': priced.get('unit_price'),
            'price_source': priced.get('price_source'),
            'discount_amount': priced.get('discount_amount'),
            'promotion_hits': priced.get('promotion_hits') or [],
            'line_net': line_net,
        })

    return {
        'store_id': as_int(store_id),
        'at': at,
        'items': items,
        'reference_net': (None if pricing_failed
                          else float(reference_net.quantize(_CENT))),
        'pricing_failed': pricing_failed,
    }


__all__ = ('STORE_LOOKUP_SEQUENCE', 'quote_lines')
