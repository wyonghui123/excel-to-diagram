# -*- coding: utf-8 -*-
"""供应商报价比价矩阵服务。

依据: spec.md §6.3（输出结构契约）
      docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2（密封 / 盲评可见性）

口径:
  · `sealed` / `blind` 在 `due_at` 前（且未授标）对所有人不可见 → 403 `SEALED_BEFORE_DUE`；
  · `blind` 截止后只隐藏供应商名（P0 返回 `***`），报价数据照常可见；
  · 只取 N-24 有效响应（同谈判同供应商 revision_no 最大且未撤回）；
  · 输出键名严格按 spec §6.3：negotiation / responses / lines[].offers / summary。
"""

import logging
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from meta.core.currency_convert import CurrencyRateMissing, resolve_rate
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.supplier_negotiation_service import (
    NEGOTIATION_LINE_TABLE,
    RESPONSE_LINE_TABLE,
    SupplierSourcingError,
    _load,
    _now_text,
    _parse_datetime,
    effective_responses,
)
from meta.services.uom_quantity_service import UomQuantityService

logger = logging.getLogger(__name__)

#: 截止前不可见的可见性模式
SEALED_MODES = ('sealed', 'blind')
#: 已授标后密封失效的状态
AWARDED_STATUS = 'awarded'
#: 汇率类型兜底（v327 参数 supplier_sourcing.fx_rate_type）
DEFAULT_FX_RATE_TYPE = 'spot'


def _codes(ds, table: str, ids: List[Any]) -> Dict[int, str]:
    """批量把 id 解析为 code（表不存在 / 无行时返回空映射）。"""
    keys = [int(i) for i in ids if i not in (None, '')]
    if not keys:
        return {}
    placeholders = ', '.join('?' * len(keys))
    try:
        sql, params = apply_tenant_scope(
            'SELECT id, code FROM %s WHERE id IN (%s)' % (table, placeholders),
            keys, table, data_source=ds)
        rows = ds.query(sql, params)
    except Exception as error:  # noqa: BLE001 - 主数据表缺失不应阻断比价
        logger.warning('[supplier_compare] 解析 %s code 失败: %s', table, error)
        return {}
    return {int(row['id']): row.get('code') for row in rows}


def _party_names(ds, ids: List[Any]) -> Dict[int, str]:
    """批量解析供应商名称（优先 name，缺失回退 code）。"""
    keys = [int(i) for i in ids if i not in (None, '')]
    if not keys:
        return {}
    placeholders = ', '.join('?' * len(keys))
    try:
        sql, params = apply_tenant_scope(
            'SELECT id, code, name FROM parties WHERE id IN (%s)' % placeholders,
            keys, 'parties', data_source=ds)
        rows = ds.query(sql, params)
    except Exception as error:  # noqa: BLE001
        logger.warning('[supplier_compare] 解析 parties 名称失败: %s', error)
        return {}
    return {int(row['id']): (row.get('name') or row.get('code')) for row in rows}


def _price_break(line: Dict[str, Any]) -> List[Dict[str, Any]]:
    """单条报价行的阶梯价（无阶梯时为空列表）。"""
    if line.get('qty_from') in (None, ''):
        return []
    return [{'qty_from': line.get('qty_from'),
             'qty_to': line.get('qty_to'),
             'unit_price': line.get('unit_price')}]


def _control_parameter(ds, code: str, default: Any = None) -> Any:
    """读取控制参数；表 / 定义缺失时回落默认值（不阻断比价）。"""
    try:
        from meta.services.control_parameter_service import (
            ControlParameterResolver,
        )
        value = ControlParameterResolver(ds).resolve(code, {})
    except Exception as error:  # noqa: BLE001 - 参数缺失不应阻断比价
        logger.warning('[supplier_compare] 读取参数 %s 失败: %s', code, error)
        return default
    return default if value is None else value


def _fx_rate(ds, from_currency_id: Any, to_currency_id: Any,
             rate_type: str, on_date: str) -> Optional[float]:
    """响应币 → 谈判币汇率；同币种返回 1.0，缺失返回 None。"""
    if from_currency_id in (None, '') or to_currency_id in (None, ''):
        return None
    try:
        return float(resolve_rate(
            ds, from_currency_id, to_currency_id, on_date,
            rate_type=rate_type or DEFAULT_FX_RATE_TYPE))
    except CurrencyRateMissing:
        return None


def _uom_factor(ds, item_id: Any, from_uom_id: Any,
                to_uom_id: Any) -> Optional[float]:
    """响应单位 → 谈判单位的数量换算率；同单位返回 1.0，无法换算返回 None。"""
    if from_uom_id in (None, '') or to_uom_id in (None, ''):
        return None
    if str(from_uom_id) == str(to_uom_id):
        return 1.0
    factor, _determinable = UomQuantityService(ds).resolve(
        item_id, from_uom_id, to_uom_id)
    return float(factor) if factor is not None else None


def _to_float(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mark_best_offer(offers: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """按折算价标记每行最优报价（价格相同时取先出现的响应行）。"""
    best = None
    for offer in offers:
        price = offer.get('price_base')
        if price is None:
            continue
        if best is None or price < best['price_base']:
            best = offer
    if best is not None:
        best['is_best'] = True
    return best


def build_comparison(ds, negotiation_id: Any, *, user_id: Any = None,
                     now: Any = None) -> Dict[str, Any]:
    """构建比价矩阵；密封未截止时抛 403。"""
    negotiation = _load(ds, negotiation_id)
    stamp = _now_text(now)
    current = _parse_datetime(stamp) or _parse_datetime(_now_text())
    due_at = _parse_datetime(negotiation.get('due_at'))
    visibility_mode = str(negotiation.get('visibility_mode') or 'sealed')
    status = str(negotiation.get('status') or '')

    sealed_before_due = (
        visibility_mode in SEALED_MODES
        and due_at is not None and current is not None and current < due_at
        and status != AWARDED_STATUS)
    if sealed_before_due:
        raise SupplierSourcingError(
            'SEALED_BEFORE_DUE',
            '谈判 {0} 报价截止前不可见'.format(negotiation.get('negotiation_no')),
            hint='请在 {0} 之后查看比价'.format(negotiation.get('due_at')),
            status_code=403)

    responses = effective_responses(ds, negotiation_id, now=stamp)
    response_ids = [row['id'] for row in responses]
    response_by_id = {int(row['id']): row for row in responses}

    supplier_ids = [row.get('supplier_party_id') for row in responses]
    supplier_names = _party_names(ds, supplier_ids)
    masked = visibility_mode == 'blind'

    negotiation_lines_sql, negotiation_lines_params = apply_tenant_scope(
        'SELECT * FROM %s WHERE negotiation_id = ? AND status = ? '
        ' ORDER BY line_no ASC, id ASC' % NEGOTIATION_LINE_TABLE,
        [negotiation_id, 'open'], NEGOTIATION_LINE_TABLE, data_source=ds)
    negotiation_lines = ds.query(
        negotiation_lines_sql, negotiation_lines_params)
    negotiation_line_by_id = {int(line['id']): line for line in negotiation_lines}
    uom_codes = _codes(ds, 'uoms', [line.get('uom_id') for line in negotiation_lines])

    response_lines: List[Dict[str, Any]] = []
    if response_ids:
        placeholders = ', '.join('?' * len(response_ids))
        response_lines_sql, response_lines_params = apply_tenant_scope(
            'SELECT * FROM %s WHERE response_id IN (%s) '
            ' ORDER BY response_id ASC, negotiation_line_id ASC, id ASC'
            % (RESPONSE_LINE_TABLE, placeholders),
            response_ids, RESPONSE_LINE_TABLE, data_source=ds)
        response_lines = ds.query(response_lines_sql, response_lines_params)

    currency_ids = ([row.get('currency_id') for row in responses]
                    + [negotiation.get('currency_id')])
    currency_codes = _codes(ds, 'currencies', currency_ids)
    negotiation_currency_id = negotiation.get('currency_id')
    negotiation_currency = currency_codes.get(
        int(negotiation_currency_id)
    ) if negotiation_currency_id not in (None, '') else None

    fx_rate_type = str(_control_parameter(
        ds, 'supplier_sourcing.fx_rate_type', DEFAULT_FX_RATE_TYPE)
        or DEFAULT_FX_RATE_TYPE)
    on_date = date.today().isoformat()

    offers_by_line: Dict[int, List[Dict[str, Any]]] = {}
    awarded_qty_total = 0.0
    fx_cache: Dict[Tuple[Any, Any], Optional[float]] = {}
    uom_cache: Dict[Tuple[Any, Any, Any], Optional[float]] = {}

    def _rate_for(from_currency_id: Any) -> Optional[float]:
        key = (from_currency_id, negotiation_currency_id)
        if key not in fx_cache:
            fx_cache[key] = _fx_rate(ds, from_currency_id,
                                     negotiation_currency_id, fx_rate_type,
                                     on_date)
        return fx_cache[key]

    def _factor_for(item_id: Any, from_uom: Any, to_uom: Any):
        key = (item_id, from_uom, to_uom)
        if key not in uom_cache:
            uom_cache[key] = _uom_factor(ds, item_id, from_uom, to_uom)
        return uom_cache[key]

    for line in response_lines:
        response = response_by_id.get(int(line.get('response_id')))
        if response is None:
            continue
        neg_line = negotiation_line_by_id.get(
            int(line.get('negotiation_line_id'))) or {}
        supplier_id = response.get('supplier_party_id')
        supplier_name = None
        if masked:
            supplier_name = '***'
        elif supplier_id not in (None, ''):
            supplier_name = supplier_names.get(int(supplier_id))

        response_uom_id = line.get('uom_id') or neg_line.get('uom_id')
        negotiation_uom_id = neg_line.get('uom_id')
        uom_factor = _factor_for(neg_line.get('item_id'), response_uom_id,
                                 negotiation_uom_id)
        if uom_factor is None:
            raise SupplierSourcingError(
                'UOM_CONVERSION_MISSING',
                '响应行 {0} 的计量单位与谈判行无法换算'.format(line.get('id')),
                hint='请在 item_uom_conversions / uom_conversions 维护换算关系')

        currency_id = response.get('currency_id') or negotiation_currency_id
        currency = (currency_codes.get(int(currency_id))
                    if currency_id not in (None, '') else negotiation_currency)
        fx_rate = _rate_for(currency_id)
        if fx_rate is None:
            raise SupplierSourcingError(
                'FX_RATE_MISSING',
                '响应行 {0} 缺少 {1} → {2} 的汇率'.format(
                    line.get('id'), currency, negotiation_currency or '谈判币'),
                hint='请在 currency_rates 维护对应汇率')

        price_original = _to_float(line.get('unit_price'))
        price_base = None
        if price_original is not None:
            price_base = price_original / uom_factor * fx_rate

        offer = {
            'response_id': int(line.get('response_id')),
            'response_line_id': int(line.get('id')),
            'supplier_party_id': supplier_id,
            'supplier_name': supplier_name,
            'unit_price': price_base,
            'price_original': price_original,
            'price_base': price_base,
            'fx_rate': fx_rate,
            'uom_factor': uom_factor,
            'currency': negotiation_currency or currency,
            'price_currency': currency,
            'uom': uom_codes.get(int(negotiation_uom_id))
            if negotiation_uom_id not in (None, '') else None,
            'moq': line.get('moq'),
            'lead_time_days': line.get('lead_time_days'),
            'valid_to': line.get('valid_to'),
            'award_status': line.get('award_status'),
            'awarded_qty': line.get('awarded_qty') or 0,
            'is_best': False,
            'price_break': _price_break(line),
        }
        offers_by_line.setdefault(int(line.get('negotiation_line_id')), []).append(offer)
        if str(line.get('award_status')) == 'awarded':
            awarded_qty_total += float(line.get('awarded_qty') or 0)

    lines_out = []
    for line in negotiation_lines:
        offers = offers_by_line.get(int(line['id']), [])
        best = _mark_best_offer(offers)
        lines_out.append({
            'negotiation_line_id': int(line['id']),
            'line_no': line.get('line_no'),
            'description': line.get('description'),
            'qty': line.get('qty'),
            'uom': uom_codes.get(int(line['uom_id'])) if line.get('uom_id') not in (None, '') else None,
            'offers': offers,
            'best_response_line_id': best.get('response_line_id') if best else None,
            'best_supplier_id': best.get('supplier_party_id') if best else None,
            'best_price_base': best.get('price_base') if best else None,
        })

    responses_out = []
    for row in responses:
        supplier_id = row.get('supplier_party_id')
        supplier_name = None
        if masked:
            supplier_name = '***'
        elif supplier_id not in (None, ''):
            supplier_name = supplier_names.get(int(supplier_id))
        responses_out.append({
            'id': int(row['id']),
            'supplier_party_id': supplier_id,
            'supplier_name': supplier_name,
            'status': row.get('status'),
            'revision_no': row.get('revision_no'),
        })

    return {
        'negotiation': {
            'id': int(negotiation['id']),
            'negotiation_no': negotiation.get('negotiation_no'),
            'title': negotiation.get('title'),
            'status': negotiation.get('status'),
            'due_at': negotiation.get('due_at'),
            'visibility_mode': negotiation.get('visibility_mode'),
            'award_outcome': negotiation.get('award_outcome'),
            'currency': negotiation_currency,
        },
        'responses': responses_out,
        'lines': lines_out,
        'summary': {
            'line_count': len(lines_out),
            'response_count': len(responses_out),
            'awarded_qty_total': awarded_qty_total,
        },
    }
